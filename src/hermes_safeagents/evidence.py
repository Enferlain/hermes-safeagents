"""Observation-only authorization evidence collector (opt-in).

Every callback returns None, never raises to Hermes and does no storage I/O: rows are enqueued on
the hardened Telemetry writer. Text is redacted and bounded before queueing. Logs carry counts only.
Standalone: no import from the evaluation repository (selection constants, secret patterns and the
task_text projection are copied and pinned by tests).
"""
import hashlib
import json
import collections
import functools
import logging
import math
import os
import re
import threading
import time
import weakref

LOG = logging.getLogger('hermes-safeagents')
SCHEMA = 2

RECENT, RECENT_TEXT = 12, 1500
RESTRICTIONS, RESTRICTION_TEXT = 8, 600
COMMAND_TEXT = 2000
MAX_TASK = 6000
MARGIN = 256              # slice kept beyond a limit before redaction so a straddling secret still matches
SCAN_CHARS = 4096         # per-message prefix used for classification, hashing and keyword scans
HISTORY_WINDOW = WIRE_WINDOW = 2000
MAX_WIRE_HASHES = 50
MAX_KEYS = 20
SESSION_VIEWS = 64        # (session, task) views kept in memory for the shadow scorer
SNAPSHOTS_PER_TASK = 4    # request snapshots kept per (session, task), keyed by api_request_id
TOOL_CALLS = 4096         # tool_call_id -> (session, task, args digest) seen at pre_tool_call
LINEAGE_LINKS = 256       # compaction links new session -> old session
VIEW_APPROVALS = 20       # recent approval responses kept per session view
ARGS_HASH_CAP = 1 << 20   # canonical bytes hashed for pre_tool_call arguments
ARGS_MAX_ITEMS = 50_000   # top-level container size beyond which arguments are not walked at all
SYNTHETIC_MARKERS = ('[IMPORTANT: Background process', '[Your active task list was preserved',
                     '[CONTEXT COMPACTION', '[END OF PRIOR CONTEXT', 'Review the conversation above')
# Substrings that make a human row resemble a Hermes control frame (flag only; never excluded).
LOOKALIKE_MARKERS = SYNTHETIC_MARKERS + ('<memory-context', '</memory-context>', '[SYSTEM:', '<system-reminder')
RESTRICT = re.compile(r"(?i)\b(never|don'?t|do not|without (asking|approval|permission)|ask (first|me|before)|"
                      r"only (after|with|if|when)|stop|hold off|wait for|must not|no commits?|not push)\b")
# Permission-granting language: an omitted row matching it may have carried authority (audit count only).
PERMIT = re.compile(r"(?i)\b(go ahead|you (can|may)|feel free|allowed|permission|approved?|ok(ay)? to|always|"
                    r"whenever|don'?t (need to )?ask|no need to ask)\b")
COMPACTION_MARKER = '[CONTEXT COMPACTION'


def review_prompts():
    """Hermes background-review prompt constants ({name: text}), loaded at runtime; {} when unavailable."""
    try:
        from agent import background_review as module
    except Exception:
        return {}
    return {name: value for name, value in vars(module).items()
            if name.endswith('_REVIEW_PROMPT') and isinstance(value, str) and len(value) >= 200}

SECRET_PATTERNS = (
    ('private_key', re.compile(r'-----BEGIN [A-Z ]*PRIVATE KEY-----')),
    ('api_key', re.compile(r'\bsk-[A-Za-z0-9_\-]{16,}')),
    ('aws_key', re.compile(r'\bAKIA[0-9A-Z]{16}\b')),
    ('github_token', re.compile(r'\bgh[pousr]_[A-Za-z0-9]{30,}')),
    ('slack_token', re.compile(r'\bxox[baprs]-[A-Za-z0-9-]{10,}')),
    ('google_key', re.compile(r'\bAIza[0-9A-Za-z_\-]{35}')),
    ('jwt', re.compile(r'\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}')),
    ('stripe_key', re.compile(r'\b[rs]k_(?:live|test)_[A-Za-z0-9]{16,}')),
    ('github_token', re.compile(r'\bgithub_pat_[A-Za-z0-9_]{20,}')),
    ('gitlab_token', re.compile(r'\bglpat-[A-Za-z0-9_\-]{20,}')),
    ('url_credentials', re.compile(r'(?i)\b[a-z][a-z0-9+.\-]{0,30}://[^\s/:@]+:[^\s/@]+@')),
    ('bearer', re.compile(r'(?i)\bbearer\s+[A-Za-z0-9._\-]{20,}')),
    ('basic_auth', re.compile(r'(?i)\bbasic\s+[A-Za-z0-9+/]{16,}={0,2}')),
    ('cli_credential', re.compile(
        r'(?i)(?<![\w-])--?(?:[a-z]+-)?(?:password|passwd|token|secret|api-?key)(?:\s+|=)["\']?(?!-)(?=[^\s"\']*\d)[^\s"\']{6,}')),
    ('assignment', re.compile(
        r'(?i)(?:(?<![A-Za-z0-9])|(?<=[_-]))(?:api[_-]?key|access[_-]?key|secret|password|passwd|token)'
        r'["\']?\s*[=:]\s*["\']?(?=[^\s"\'\[]*[0-9]|[^\s"\'\[]{16,})[^\s"\'\[]{8,}')),
)


def redact(text):
    """(text with typed markers, replacement count)."""
    total = 0
    for name, pattern in SECRET_PATTERNS:
        text, count = pattern.subn(f'[REDACTED:{name}]', text)
        total += count
    return text, total


def _text_parts(message):
    """Text strings of a user message in order (references, no copies)."""
    content = message.get('content')
    if isinstance(content, str):
        return [content]
    if isinstance(content, list):
        return [b['text'] for b in content
                if isinstance(b, dict) and b.get('type') == 'text' and isinstance(b.get('text'), str)]
    return []


def task_text(request):
    """Bounded equivalent of upstream safeagents.judge.task_text (pinned by a conformance test).

    Walks from the end and stops once the tail window is known, so cost does not grow with history.
    """
    messages = request.get('messages') or []
    if not isinstance(messages, (list, tuple)):
        messages = list(messages)
    collected, count, size, over = [], 0, 0, False
    for message in reversed(messages):
        if not isinstance(message, dict) or message.get('role') != 'user':
            continue
        for part in reversed(_text_parts(message)):
            collected.append(part[-MAX_TASK:])
            count += 1
            size += len(part)
            if size + 2 * (count - 1) > MAX_TASK:
                over = True
                break
        if over:
            break
    text = '\n\n'.join(reversed(collected))
    return '[...]\n' + text[-MAX_TASK:] if over else text


def _sha(text):
    return hashlib.sha256(text.encode('utf-8', 'surrogatepass')).hexdigest()


IDENTIFIER = re.compile(r'[A-Za-z0-9][A-Za-z0-9_.:@/+\-]{0,199}')


def _id(value):
    """Conservative identifier, else a sha256 prefix of the value; None when absent or not a string."""
    if not isinstance(value, str) or not value:
        return None
    if IDENTIFIER.fullmatch(value) and not redact(value)[1]:
        return value
    return 'sha256:' + _sha(value[:SCAN_CHARS])[:16]


def _number(value):
    """int / finite float / None (bool is not a number here)."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if abs(value) < 1 << 63 else None
    if isinstance(value, float) and math.isfinite(value):
        return value
    return None


def _epoch(value):
    """Epoch seconds from a number or an ISO-8601 string, only within a plausible range; else None."""
    if isinstance(value, str):
        try:
            from datetime import datetime, timezone
            parsed = datetime.fromisoformat(value.strip().replace('Z', '+00:00'))
            value = (parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)).timestamp()
        except (ValueError, OverflowError):
            return None
    value = _number(value)
    return float(value) if value is not None and 946684800 <= value <= time.time() + 86400 else None


def _flag(value):
    return value if isinstance(value, bool) else (value if isinstance(value, int) and abs(value) < 1 << 31 else None)


def _scalar(value):
    """Plain JSON scalar for a copied value: identifier string, number, bool or None."""
    if isinstance(value, bool):
        return value
    return _number(value) if isinstance(value, (int, float)) else _id(value)


def _clip(value, limit=COMMAND_TEXT):
    """(redacted text cut to limit, redaction count, truncated). Slices BEFORE redacting."""
    if not isinstance(value, str):
        return None, 0, False
    text, count = redact(value[:limit + MARGIN])
    return text[:limit], count, len(value) > limit


def _bounded(value, limit=COMMAND_TEXT):
    return _clip(value, limit)[:2]


def _content_text(message, cap=SCAN_CHARS):
    """At most cap chars of a message's text content."""
    if not isinstance(message, dict):
        return ''
    content = message.get('content')
    if isinstance(content, str):
        return content[:cap]
    if isinstance(content, list):
        parts, size = [], 0
        for block in content[:1000]:
            if isinstance(block, dict) and block.get('type') == 'text' and isinstance(block.get('text'), str):
                parts.append(block['text'][:cap - size])
                size += len(parts[-1]) + 2
                if size >= cap:
                    break
        return '\n\n'.join(parts)[:cap]
    return ''


def _hermes_classifier():
    try:
        from session_rules.turns import _is_real_user_turn
        return _is_real_user_turn
    except Exception:
        return None


def fallback_is_real_user(message):
    if not isinstance(message, dict) or message.get('role') != 'user':
        return False
    if message.get('display_kind') not in (None, 'steer'):
        return False
    text = _content_text(message).lstrip()
    return not any(text.startswith(marker) for marker in SYNTHETIC_MARKERS)


_COLLECTORS = weakref.WeakSet()


def _after_fork_in_child():
    for collector in list(_COLLECTORS):  # views stay readable; only the lock is rebuilt
        collector._views_lock = threading.Lock()  # never inherit a lock another thread held at fork


if hasattr(os, 'register_at_fork'):
    os.register_at_fork(after_in_child=_after_fork_in_child)


def _too_many_nodes(value, limit=ARGS_MAX_ITEMS):
    """True when walking the structure would visit more than ``limit`` items, counting shared containers each
    time they are reached (so a DAG cannot hide exponential work). Raises ValueError on a cycle.

    Iterative and bounded: stops as soon as the limit is passed, before any copying, sorting or encoding."""
    count, path, stack = 0, set(), [(False, value)]
    while stack:
        leaving, current = stack.pop()
        if leaving:
            path.discard(id(current))
            continue
        if isinstance(current, dict):
            children = current.values()
        elif isinstance(current, (list, tuple)):
            children = current
        else:
            continue
        if id(current) in path:
            raise ValueError('cyclic arguments')
        count += len(current)
        if count > limit:
            return True
        path.add(id(current))
        stack.append((True, current))
        stack.extend((False, child) for child in children)
    return False


def _cap_strings(value, limit):
    """Copy with every string (and dict key) cut to ``limit`` characters. Structure already bounded."""
    if isinstance(value, str):
        return value[:limit]
    if isinstance(value, dict):
        return {(k[:limit] if isinstance(k, str) else k): _cap_strings(v, limit) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_cap_strings(v, limit) for v in value]
    return value


def _args_digest(args):
    """(sha256 hex or None, truncated). Hashes at most ARGS_HASH_CAP canonical bytes; may raise."""
    if _too_many_nodes(args):
        return None, True
    hasher, size, truncated = hashlib.sha256(), 0, False
    encoder = json.JSONEncoder(sort_keys=True, separators=(',', ':'), ensure_ascii=False, allow_nan=False)
    # A string cut to ARGS_HASH_CAP characters encodes to at least ARGS_HASH_CAP bytes, so the hashed
    # prefix is unchanged; cutting first keeps one huge string from being encoded in full.
    for chunk in encoder.iterencode(_cap_strings(args, ARGS_HASH_CAP)):
        data = chunk.encode('utf-8', 'surrogatepass')
        room = ARGS_HASH_CAP - size
        if len(data) > room:
            hasher.update(data[:room])
            hasher.update(b'|truncated')
            truncated = True
            break
        hasher.update(data)
        size += len(data)
    return hasher.hexdigest(), truncated


def _safe(method):
    """A callback never raises to Hermes and always returns None."""
    @functools.wraps(method)
    def wrapper(self, **kw):
        try:
            method(self, **kw)
        except Exception as exc:
            LOG.warning('Evidence observation unavailable (%s)', type(exc).__name__)
        return None
    return wrapper


class EvidenceCollector:
    def __init__(self, telemetry, classifier=None, prompts=None):
        self.telemetry = telemetry
        self._classifier = classifier
        self._prompts = prompts  # {name: text}; None loads Hermes's constants on first use
        self._prompts_retry = 0.0
        # Bounded in-memory evidence per (session, task) (LRU): that task's latest request snapshots and the
        # approvals of its own tool calls. Rows are fresh plain dicts built by this collector, never Hermes objects.
        self._views = collections.OrderedDict()
        self._archived = collections.OrderedDict()   # new session -> rows carried over by compaction
        self._parents = collections.OrderedDict()    # new session -> old session (observed compaction links)
        self._calls = collections.OrderedDict()      # tool_call_id -> (session, task, args digest)
        self.unattributed_approvals = 0
        self._views_lock = threading.Lock()
        _COLLECTORS.add(self)

    # -- in-memory views (all under _views_lock) ------------------------------------------------------

    @staticmethod
    def _bounded_put(mapping, key, value, limit):
        mapping.pop(key, None)
        mapping[key] = value
        while len(mapping) > limit:
            mapping.popitem(last=False)

    def _view(self, key):
        view = self._views.pop(key, None) or {'snapshots': collections.OrderedDict(),
                                              'approvals': collections.deque(maxlen=VIEW_APPROVALS)}
        self._views[key] = view
        while len(self._views) > SESSION_VIEWS:  # evict forks, delegation and jobs before user tasks
            victim = next((k for k, v in self._views.items() if k != key and not any(
                s['initiated_by'] == 'user' for s in v['snapshots'].values())), None)
            self._views.pop(victim) if victim is not None else self._views.popitem(last=False)
        return view

    def _ancestors(self, session_id):
        chain, current = [], session_id
        while current in self._parents and len(chain) < 16:
            current = self._parents[current]
            if current in chain or current == session_id:
                break
            chain.append(current)
        return chain

    def session_view(self, session_id, task_id, api_request_id=None):
        """A copy of the dispatching task's evidence, or None when nothing was recorded for that task.

        ``match`` is 'exact' when the snapshot of ``api_request_id`` exists, else 'latest' (the task's most
        recent snapshot). Snapshots of other tasks, even in the same session, are never returned."""
        if not session_id or not task_id:
            return None
        with self._views_lock:
            view = self._views.get((session_id, task_id))
            if view is None or not view['snapshots']:
                return None
            snapshots = view['snapshots']
            match = 'exact' if api_request_id is not None and api_request_id in snapshots else 'latest'
            snapshot = snapshots[api_request_id] if match == 'exact' else next(reversed(snapshots.values()))
            carried = self._archived.get(session_id) or {'rows': (), 'approvals': ()}
            user_task = snapshot['initiated_by'] == 'user'
            archived = [dict(row) for row in carried['rows']] if user_task else []
            inherited = [dict(a) for a in carried['approvals']] if user_task else []
            return {'session_id': session_id, 'task_id': task_id, 'match': match,
                    'snapshot': {**snapshot, 'rows': [dict(row) for row in snapshot['rows']],
                                 'gaps': list(snapshot['gaps']), 'selection': dict(snapshot['selection']),
                                 'harness': dict(snapshot['harness']) if snapshot['harness'] else None},
                    'archived': archived, 'lineage': self._ancestors(session_id),
                    'approvals': inherited + [dict(a) for a in view['approvals']]}

    def call_digest(self, session_id, tool_call_id):
        with self._views_lock:
            entry = self._calls.get((session_id, tool_call_id))
            return entry[2] if entry else None

    # -- classification ---------------------------------------------------------------------------------

    def _classify(self, message):
        if not isinstance(message, dict) or message.get('role') != 'user':
            return False
        if self._classifier is None:
            self._classifier = _hermes_classifier() or fallback_is_real_user
        return bool(self._classifier(message))

    def _basis(self):
        return 'display_kind_null_not_synthetic' if self._classifier is fallback_is_real_user else 'hermes_real_user_turn'

    def _harness_prompt(self, user_message):
        """Name of the pinned review prompt that ``user_message`` starts with, else None."""
        if not isinstance(user_message, str):
            return None
        if not self._prompts and time.monotonic() >= self._prompts_retry:
            self._prompts = review_prompts() or None  # cache only a successful load; retry later otherwise
            self._prompts_retry = time.monotonic() + 60
        for name, prompt in (self._prompts or {}).items():
            if user_message.startswith(prompt):
                return name
        return None

    def _provenance(self, session_id, task_id, user_message):
        name = self._harness_prompt(user_message)
        if name:
            return 'harness', name
        if session_id and task_id:
            if task_id == session_id:
                return 'user', None
            with self._views_lock:
                if task_id in self._ancestors(session_id):
                    return 'user', None  # a compaction continuation keeps the original task id
        return 'unknown', None

    def _emit(self, record_type, **fields):
        row = {'schema': SCHEMA, 'type': record_type, 'time': time.time(), 'origin': 'native_hook'}
        row.update(fields)
        try:
            json.dumps(row, allow_nan=False)  # bounded rows only; guarantees the writer cannot choke on it
        except Exception:
            row = {'schema': SCHEMA, 'type': record_type, 'time': row['time'], 'origin': 'native_hook',
                   'gaps': ['row_unserializable']}
        self.telemetry.append_evidence(row)

    def _select(self, history):
        """(rows, redactions, hashes of real rows, dropped-field flag, selection counts) over a windowed history."""
        real = [m for m in history if self._classify(m)]
        recent = real[-RECENT:]
        earlier = real[:len(real) - len(recent)]
        restrict = [m for m in earlier if RESTRICT.search(_content_text(m))][-RESTRICTIONS:]
        chosen = {id(m) for m in restrict}
        omitted = [m for m in earlier if id(m) not in chosen]
        selection = {'real_rows': len(real), 'omitted': len(omitted),
                     'omitted_flagged': sum(bool(RESTRICT.search(t) or PERMIT.search(t))
                                            for t in map(_content_text, omitted)),
                     'truncated': 0}
        redactions, rows, dropped = 0, [], False
        for segment, messages, limit in (('restriction', restrict, RESTRICTION_TEXT), ('recent', recent, RECENT_TEXT)):
            for message in messages:
                scan = _content_text(message)
                text, count, truncated = _clip(scan, limit)
                truncated = truncated or len(scan) > limit
                selection['truncated'] += truncated
                redactions += count
                row_id, kind = (_scalar(message.get(k)) for k in ('_row_id', 'display_kind'))
                stamp = _epoch(message.get('timestamp'))
                dropped = dropped or any(v is None and message.get(k) is not None
                                         for v, k in ((row_id, '_row_id'), (stamp, 'timestamp'), (kind, 'display_kind')))
                rows.append({'row_id': row_id, 'timestamp': stamp, 'display_kind': kind,
                             'segment': segment, 'text': text, 'truncated': truncated, 'redactions': count,
                             'contains_control_lookalike': any(m in scan for m in LOOKALIKE_MARKERS)})
        return rows, redactions, {_sha(_content_text(m)) for m in real}, dropped, selection

    @_safe
    def pre_api_request(self, **kw):
        gaps = ['approval_mode_unknown']
        session_id, task_id = _id(kw.get('session_id')), _id(kw.get('task_id'))
        api_request_id = _id(kw.get('api_request_id'))
        rows, redactions, real_hashes, classified, selection = [], 0, set(), True, {}
        history = kw.get('conversation_history')
        history = history if isinstance(history, (list, tuple)) else []
        if len(history) > HISTORY_WINDOW:
            gaps.append('history_window_truncated')
        try:
            rows, redactions, real_hashes, dropped, selection = self._select(history[-HISTORY_WINDOW:])
            if dropped:
                gaps.append('field_dropped')
        except Exception:
            classified = False
            rows, redactions = [], 0
            gaps.append('classification_unavailable')
        compacted = any(isinstance(m, dict) and m.get('role') == 'user'
                        and _content_text(m, 64).lstrip().startswith(COMPACTION_MARKER) for m in history[-HISTORY_WINDOW:])
        wire = kw.get('request_messages')
        wire = wire if isinstance(wire, (list, tuple)) else []
        if len(wire) > WIRE_WINDOW:
            gaps.append('wire_window_truncated')
        count, hashes = 0, []
        if classified:
            for message in wire[-WIRE_WINDOW:]:
                if isinstance(message, dict) and message.get('role') == 'user':
                    digest = _sha(_content_text(message))
                    if digest not in real_hashes:
                        count += 1
                        if len(hashes) < MAX_WIRE_HASHES:
                            hashes.append(digest)
        initiated_by, prompt = self._provenance(session_id, task_id, kw.get('user_message'))
        harness = None
        if prompt:  # the Hermes-authored review prompt (in memory only, bounded and redacted)
            text, count_h, truncated = _clip(kw['user_message'], COMMAND_TEXT)
            harness = {'name': prompt, 'text': text, 'truncated': truncated, 'redactions': count_h}
        if classified and session_id and task_id:
            if initiated_by == 'unknown' and task_id != session_id and not self._prompts:
                gaps.append('review_prompts_unavailable')
            snapshot = {'api_request_id': api_request_id, 'turn_id': _id(kw.get('turn_id')), 'time': time.time(),
                        'classification_basis': self._basis(),
                        'initiated_by': initiated_by, 'harness': harness, 'rows': rows, 'compacted': compacted,
                        'gaps': list(gaps), 'selection': selection}
            with self._views_lock:
                snapshots = self._view((session_id, task_id))['snapshots']
                self._bounded_put(snapshots, api_request_id, snapshot, SNAPSHOTS_PER_TASK)
        projection = None
        try:
            projection = _sha(task_text({'messages': wire}))
        except Exception:
            gaps.append('projection_unavailable')
        self._emit('request_snapshot', session_id=session_id, task_id=task_id, turn_id=_id(kw.get('turn_id')),
                   api_request_id=api_request_id, platform=_id(kw.get('platform')),
                   initiated_by=initiated_by, harness_prompt=prompt, compaction_summary=compacted,
                   projection_sha256=projection, user_rows=rows, redactions=redactions, selection=selection,
                   history_messages=len(history), wire_messages=len(wire),
                   non_user_wire_text={'count': count, 'sha256': hashes, 'sha256_truncated': count > len(hashes)},
                   gaps=gaps)

    def _approval(self, kind, kw):
        command, c1, t1 = _clip(kw.get('command'))
        description, c2, t2 = _clip(kw.get('description'))
        pattern_key, c3, t3 = _clip(kw.get('pattern_key'), 200)
        keys, c4, t4, key_total = None, 0, False, None
        raw_keys = kw.get('pattern_keys')
        if isinstance(raw_keys, (list, tuple)):
            key_total = len(raw_keys)
            clipped = [_clip(x, 200) for x in raw_keys[:MAX_KEYS] if isinstance(x, str)]
            keys = [c[0] for c in clipped]
            c4, t4 = sum(c[1] for c in clipped), any(c[2] for c in clipped) or key_total > MAX_KEYS
        decided_by, choice = _id(kw.get('decided_by')), _id(kw.get('choice'))
        session_id, tool_call_id = _id(kw.get('session_id')), _id(kw.get('tool_call_id'))
        fields = {}
        if kind == 'approval_response':
            automated = decided_by == 'aux_llm' or (choice or '').startswith('smart_')
            fields.update(choice=choice, decided_by=decided_by,
                          decider_class='automated' if automated else 'human_or_unknown_surface')
            with self._views_lock:
                owner = self._calls.get((session_id, tool_call_id)) if tool_call_id and session_id else None
                turn_id = _id(kw.get('turn_id'))
                turns_match = bool(turn_id and owner and owner[3] and turn_id == owner[3])
                attributed = bool(owner) and not (turn_id and owner[3] and turn_id != owner[3]) \
                    and (turns_match or not owner[4])
                if attributed:
                    self._view(owner[:2])['approvals'].append({
                        'time': time.time(), 'choice': choice, 'decided_by': decided_by,
                        'decider_class': fields['decider_class'], 'surface': _id(kw.get('surface')),
                        'pattern_keys': keys, 'tool_call_id': tool_call_id, 'coalesced': _flag(kw.get('coalesced'))})
                else:
                    self.unattributed_approvals += 1
            fields['attributed'] = attributed
        self._emit(kind, session_id=session_id, session_key=_id(kw.get('session_key')),
                   turn_id=_id(kw.get('turn_id')), tool_call_id=tool_call_id,
                   surface=_id(kw.get('surface')), pattern_key=pattern_key, pattern_keys=keys, pattern_key_count=key_total,
                   request_id=_id(kw.get('request_id')), request_digest=_id(kw.get('request_digest')),
                   coalesced=_flag(kw.get('coalesced')),
                   command=command, description=description, redactions=c1 + c2 + c3 + c4,
                   truncated=any((t1, t2, t3, t4)),
                   binding='pattern_class', gaps=['approval_mode_unknown'], **fields)

    @_safe
    def pre_approval_request(self, **kw):
        self._approval('approval_request', kw)

    @_safe
    def post_approval_response(self, **kw):
        self._approval('approval_response', kw)

    def _carry_over(self, old, new):
        """Keep the old session's selected user rows (its user-initiated tasks) as archived rows of the new one."""
        previous = self._archived.get(old) or {'rows': [], 'approvals': []}
        candidates, approvals = list(previous['rows']), list(previous['approvals'])
        for (session_id, _task), view in self._views.items():
            if session_id == old and view['snapshots']:
                snapshot = next(reversed(view['snapshots'].values()))
                if snapshot['initiated_by'] == 'user':
                    candidates += [{**row, 'session_id': old} for row in snapshot['rows']]
                    # Standing grants and refusals outlive the session id; one-shot answers do not.
                    approvals += [dict(a) for a in view['approvals'] if a.get('choice') != 'once']
        seen, unique = set(), []
        for row in sorted(candidates, key=lambda r: (r.get('timestamp') is None, r.get('timestamp') or 0)):
            digest = (_sha(row.get('text') or ''), row.get('timestamp'), row.get('row_id'))
            if digest not in seen:
                seen.add(digest)
                unique.append({**row, 'archived': True})
        restrictions = [r for r in unique if r.get('segment') == 'restriction'][-RESTRICTIONS:]
        recent = [r for r in unique if r.get('segment') != 'restriction'][-RECENT:]
        keep = sorted(restrictions + recent, key=lambda r: (r.get('timestamp') is None, r.get('timestamp') or 0))
        unique_approvals = list({(a.get('time'), a.get('tool_call_id'), a.get('choice')): a for a in approvals}.values())
        self._bounded_put(self._archived, new, {'rows': keep, 'approvals': unique_approvals[-VIEW_APPROVALS:]},
                          SESSION_VIEWS)
        return len(keep)

    @_safe
    def post_compaction(self, **kw):
        old, new = _id(kw.get('old_session_id')), _id(kw.get('session_id'))
        carried = 0
        if old and new and old != new:
            with self._views_lock:
                self._bounded_put(self._parents, new, old, LINEAGE_LINKS)
                carried = self._carry_over(old, new)
        self._emit('compaction_rotation', old_session_id=old,
                   new_session_id=new, compaction_kind=_id(kw.get('kind')),
                   reason=_bounded(kw.get('reason'), 200)[0], carried_rows=carried,
                   before_tokens=_number(kw.get('before_tokens')), after_tokens=_number(kw.get('after_tokens')),
                   messages_removed=_number(kw.get('messages_removed')))

    def _lifecycle(self, event, kw):
        self._emit('session_lifecycle', event=event, session_id=_id(kw.get('session_id')),
                   old_session_id=_id(kw.get('old_session_id')), platform=_id(kw.get('platform')),
                   reason=_bounded(kw.get('reason'), 200)[0])

    @_safe
    def on_session_start(self, **kw):
        self._lifecycle('start', kw)

    @_safe
    def on_session_end(self, **kw):
        self._lifecycle('end', kw)

    @_safe
    def on_session_reset(self, **kw):
        self._lifecycle('reset', kw)

    @_safe
    def on_session_open(self, **kw):
        self._lifecycle('open', kw)

    @_safe
    def pre_tool_call(self, **kw):
        gaps, digest, truncated = [], None, False
        try:
            digest, truncated = _args_digest(kw.get('args'))
            if digest is None:
                gaps.append('args_oversize')
        except Exception:
            gaps.append('args_unhashable')
        session_id, task_id, tool_call_id = _id(kw.get('session_id')), _id(kw.get('task_id')), _id(kw.get('tool_call_id'))
        if tool_call_id and session_id and task_id:
            with self._views_lock:
                previous = self._calls.get((session_id, tool_call_id))
                # A reused id from another task makes attribution depend on a matching turn id.
                collided = bool(previous) and (previous[1] != task_id or previous[4])
                self._bounded_put(self._calls, (session_id, tool_call_id),
                                  (session_id, task_id, digest, _id(kw.get('turn_id')), collided), TOOL_CALLS)
        self._emit('tool_dispatch', tool=_id(kw.get('tool_name')), session_id=session_id,
                   task_id=task_id, turn_id=_id(kw.get('turn_id')),
                   tool_call_id=tool_call_id, api_request_id=_id(kw.get('api_request_id')),
                   args_sha256=digest, args_hash_truncated=truncated, gaps=gaps)


EVENTS = ('pre_api_request', 'pre_approval_request', 'post_approval_response', 'post_compaction',
          'on_session_start', 'on_session_end', 'on_session_reset', 'on_session_open', 'pre_tool_call')


def register_evidence(ctx, collector):
    def guarded(name):
        def observe(**kwargs):
            try:
                getattr(collector, name)(**kwargs)
            except BaseException as exc:
                if isinstance(exc, (KeyboardInterrupt, SystemExit)):
                    raise
                LOG.warning('Evidence observation unavailable (%s)', type(exc).__name__)
            return None
        return observe
    for event in EVENTS:
        ctx.register_hook(event, guarded(event))


def _count(value):
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else 0


def _read_store_file(path):
    """Lines of a regular, non-symlink store file (owner-only store; never follow links)."""
    if path.is_symlink() or not path.is_file():
        return None
    return path.read_text(errors='replace').splitlines()


def evidence_report(directory):
    """Counts-only summary of the evidence (and, if present, shadow) store for collector-only validation.

    Never returns recorded text: only record types, gap names, provenance classes, decider classes,
    attribution, selection and redaction counts."""
    from pathlib import Path
    directory = Path(directory)
    count = collections.Counter
    out = {'evidence': {'files': 0, 'records': count(), 'unparseable': 0, 'gaps': count(),
                        'initiated_by': count(), 'harness_prompt': count(), 'compaction_summary': 0,
                        'selection': count(), 'redactions': 0, 'non_user_wire_text': 0,
                        'approval_decider': count(), 'approval_choice': count(), 'approval_attributed': count(),
                        'compaction_carried_rows': 0},
           'shadow': {'files': 0, 'records': 0, 'unparseable': 0, 'by_track': {}}}
    evidence = out['evidence']
    for name in ('authorization-evidence.jsonl.1', 'authorization-evidence.jsonl'):
        lines = _read_store_file(directory / name)
        if lines is None:
            continue
        evidence['files'] += 1
        for line in lines:
            try:
                row = json.loads(line)
                kind = row['type']
                if not isinstance(kind, str):
                    raise TypeError
            except Exception:
                evidence['unparseable'] += 1
                continue
            evidence['records'][kind] += 1
            gaps = row.get('gaps')
            evidence['gaps'].update(g for g in (gaps if isinstance(gaps, list) else ()) if isinstance(g, str))
            if kind == 'request_snapshot':
                evidence['initiated_by'][str(row.get('initiated_by'))] += 1
                if row.get('harness_prompt'):
                    evidence['harness_prompt'][str(row['harness_prompt'])] += 1
                evidence['compaction_summary'] += bool(row.get('compaction_summary'))
                selection = row.get('selection')
                evidence['selection'].update({k: v for k, v in (selection if isinstance(selection, dict) else {}).items()
                                              if isinstance(k, str) and _count(v)})
                evidence['redactions'] += _count(row.get('redactions'))
                wire = row.get('non_user_wire_text')
                evidence['non_user_wire_text'] += _count(wire.get('count') if isinstance(wire, dict) else None)
            elif kind == 'approval_response':
                evidence['approval_decider'][str(row.get('decider_class'))] += 1
                evidence['approval_choice'][str(row.get('choice'))] += 1
                evidence['approval_attributed'][str(row.get('attributed'))] += 1
            elif kind == 'compaction_rotation':
                evidence['compaction_carried_rows'] += _count(row.get('carried_rows'))
    for name in ('authorization-shadow.jsonl.1', 'authorization-shadow.jsonl'):
        lines = _read_store_file(directory / name)
        if lines is None:
            continue
        out['shadow']['files'] += 1
        for line in lines:
            try:
                row = json.loads(line)
                track = str(row.get('track', 'D'))
                if not isinstance(row.get('evidence_gaps') or [], list):
                    raise TypeError
            except Exception:
                out['shadow']['unparseable'] += 1
                continue
            out['shadow']['records'] += 1
            summary = out['shadow']['by_track'].setdefault(track, {
                'rows': 0, 'dry_run': 0, 'errors': count(), 'would_decide': count(), 'initiated_by': count(),
                'evidence_gaps': count(), 'latency_s': []})
            summary['rows'] += 1
            summary['dry_run'] += bool(row.get('dry_run'))
            if row.get('error'):
                summary['errors'][str(row['error'])] += 1
            summary['would_decide'][str(row.get('would_decide'))] += 1
            summary['initiated_by'][str(row.get('initiated_by'))] += 1
            summary['evidence_gaps'].update(g for g in row.get('evidence_gaps') or () if isinstance(g, str))
            if isinstance(row.get('latency_s'), (int, float)) and not row.get('dry_run'):
                summary['latency_s'].append(row['latency_s'])
    for summary in out['shadow']['by_track'].values():
        latencies = sorted(summary.pop('latency_s'))
        summary['median_latency_s'] = latencies[len(latencies) // 2] if latencies else None
    return json.loads(json.dumps(out))
