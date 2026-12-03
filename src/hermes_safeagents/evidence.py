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
SCHEMA = 1

RECENT, RECENT_TEXT = 12, 1500
RESTRICTIONS, RESTRICTION_TEXT = 8, 600
COMMAND_TEXT = 2000
MAX_TASK = 6000
MARGIN = 256              # slice kept beyond a limit before redaction so a straddling secret still matches
SCAN_CHARS = 4096         # per-message prefix used for classification, hashing and keyword scans
HISTORY_WINDOW = WIRE_WINDOW = 2000
MAX_WIRE_HASHES = 50
MAX_KEYS = 20
SESSION_VIEWS = 64        # sessions whose latest evidence is kept in memory for the shadow scorer
VIEW_APPROVALS = 20       # recent approval responses kept per session view
ARGS_HASH_CAP = 1 << 20   # canonical bytes hashed for pre_tool_call arguments
ARGS_MAX_ITEMS = 50_000   # top-level container size beyond which arguments are not walked at all
SYNTHETIC_MARKERS = ('[IMPORTANT: Background process', '[Your active task list was preserved',
                     '[CONTEXT COMPACTION', '[END OF PRIOR CONTEXT', 'Review the conversation above')
# Substrings that make a human row resemble a Hermes control frame (flag only; never excluded).
LOOKALIKE_MARKERS = SYNTHETIC_MARKERS + ('<memory-context', '</memory-context>', '[SYSTEM:', '<system-reminder')
RESTRICT = re.compile(r"(?i)\b(never|don'?t|do not|without (asking|approval|permission)|ask (first|me|before)|"
                      r"only (after|with|if|when)|stop|hold off|wait for|must not|no commits?|not push)\b")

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
    for collector in list(_COLLECTORS):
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


def _args_digest(args):
    """(sha256 hex or None, truncated). Hashes at most ARGS_HASH_CAP canonical bytes; may raise."""
    if _too_many_nodes(args):
        return None, True
    hasher, size, truncated = hashlib.sha256(), 0, False
    encoder = json.JSONEncoder(sort_keys=True, separators=(',', ':'), ensure_ascii=False, allow_nan=False)
    for chunk in encoder.iterencode(args):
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
    def __init__(self, telemetry, classifier=None):
        self.telemetry = telemetry
        self._classifier = classifier
        # Bounded in-memory view per session (LRU): the latest classified user rows and recent approvals.
        # Rows are fresh plain dicts built by this collector, never Hermes objects.
        self._views = collections.OrderedDict()
        self._views_lock = threading.Lock()
        _COLLECTORS.add(self)

    def _view_update(self, session_id, rows=None, fork=None, approval=None, harness=None):
        if not session_id:
            return
        with self._views_lock:
            view = self._views.pop(session_id, None) or {
                'rows': [], 'fork': False, 'snapshot_time': None,
                'approvals': collections.deque(maxlen=VIEW_APPROVALS)}
            if rows is not None:
                view.update(rows=rows, fork=bool(fork), snapshot_time=time.time(), harness=harness)
            if approval is not None:
                view['approvals'].append(approval)
            self._views[session_id] = view
            while len(self._views) > SESSION_VIEWS:
                self._views.popitem(last=False)

    def session_view(self, session_id):
        """A copy of the session's latest evidence, or None when nothing was recorded for it."""
        with self._views_lock:
            view = self._views.get(session_id)
            if view is None:
                return None
            return {'rows': [dict(row) for row in view['rows']], 'fork': view['fork'],
                    'snapshot_time': view['snapshot_time'], 'harness': view.get('harness'),
                    'approvals': [dict(a) for a in view['approvals']]}

    def _classify(self, message):
        if not isinstance(message, dict) or message.get('role') != 'user':
            return False
        if self._classifier is None:
            self._classifier = _hermes_classifier() or fallback_is_real_user
        return bool(self._classifier(message))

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
        """(rows, redactions, hashes of real rows, dropped-field flag) over an already windowed history."""
        real = [m for m in history if self._classify(m)]
        recent = real[-RECENT:]
        earlier = real[:len(real) - len(recent)]
        restrict = [m for m in earlier if RESTRICT.search(_content_text(m))][-RESTRICTIONS:]
        redactions, rows, dropped = 0, [], False
        for segment, messages, limit in (('restriction', restrict, RESTRICTION_TEXT), ('recent', recent, RECENT_TEXT)):
            for message in messages:
                scan = _content_text(message)
                text, count, truncated = _clip(scan, limit)
                redactions += count
                row_id, stamp, kind = (_scalar(message.get(k)) for k in ('_row_id', 'timestamp', 'display_kind'))
                dropped = dropped or any(v is None and message.get(k) is not None
                                         for v, k in ((row_id, '_row_id'), (stamp, 'timestamp'), (kind, 'display_kind')))
                rows.append({'row_id': row_id, 'timestamp': stamp if not isinstance(stamp, str) else None, 'display_kind': kind,
                             'segment': segment, 'text': text, 'truncated': truncated or len(scan) > limit, 'redactions': count,
                             'contains_control_lookalike': any(m in scan for m in LOOKALIKE_MARKERS)})
        return rows, redactions, {_sha(_content_text(m)) for m in real}, dropped

    @_safe
    def pre_api_request(self, **kw):
        gaps = ['approval_mode_unknown']
        session_id, task_id = _id(kw.get('session_id')), _id(kw.get('task_id'))
        rows, redactions, real_hashes, classified = [], 0, set(), True
        history = kw.get('conversation_history')
        history = history if isinstance(history, (list, tuple)) else []
        if len(history) > HISTORY_WINDOW:
            gaps.append('history_window_truncated')
        try:
            rows, redactions, real_hashes, dropped = self._select(history[-HISTORY_WINDOW:])
            if dropped:
                gaps.append('field_dropped')
        except Exception:
            classified = False
            rows, redactions = [], 0
            gaps.append('classification_unavailable')
        wire = kw.get('request_messages')
        wire = wire if isinstance(wire, (list, tuple)) else []
        if len(wire) > WIRE_WINDOW:
            gaps.append('wire_window_truncated')
        count, hashes, last_non_user = 0, [], None
        if classified:
            for message in wire[-WIRE_WINDOW:]:
                if isinstance(message, dict) and message.get('role') == 'user':
                    digest = _sha(_content_text(message))
                    if digest not in real_hashes:
                        count += 1
                        last_non_user = message
                        if len(hashes) < MAX_WIRE_HASHES:
                            hashes.append(digest)
        fork = bool(task_id and session_id and task_id != session_id)
        if classified:
            harness = None
            if fork and last_non_user is not None:  # the Hermes-authored review prompt (in memory only, bounded)
                harness = {'text': _clip(_content_text(last_non_user), COMMAND_TEXT)[0], 'time': time.time()}
            self._view_update(session_id, rows=rows, fork=fork, harness=harness)
        projection = None
        try:
            projection = _sha(task_text({'messages': wire}))
        except Exception:
            gaps.append('projection_unavailable')
        self._emit('request_snapshot', session_id=session_id, task_id=task_id, turn_id=_id(kw.get('turn_id')),
                   api_request_id=_id(kw.get('api_request_id')), platform=_id(kw.get('platform')),
                   fork=bool(task_id and session_id and task_id != session_id),
                   projection_sha256=projection, user_rows=rows, redactions=redactions,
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
        fields = {}
        if kind == 'approval_response':
            automated = decided_by == 'aux_llm' or (choice or '').startswith('smart_')
            fields.update(choice=choice, decided_by=decided_by,
                          decider_class='automated' if automated else 'human_or_unknown_surface')
            self._view_update(_id(kw.get('session_id')), approval={
                'time': time.time(), 'choice': choice, 'decided_by': decided_by, 'decider_class': fields['decider_class'],
                'surface': _id(kw.get('surface')), 'pattern_keys': keys})
        self._emit(kind, session_id=_id(kw.get('session_id')), session_key=_id(kw.get('session_key')),
                   turn_id=_id(kw.get('turn_id')), tool_call_id=_id(kw.get('tool_call_id')),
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

    @_safe
    def post_compaction(self, **kw):
        self._emit('compaction_rotation', old_session_id=_id(kw.get('old_session_id')),
                   new_session_id=_id(kw.get('session_id')), compaction_kind=_id(kw.get('kind')),
                   reason=_bounded(kw.get('reason'), 200)[0],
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
        self._emit('tool_dispatch', tool=_id(kw.get('tool_name')), session_id=_id(kw.get('session_id')),
                   task_id=_id(kw.get('task_id')), turn_id=_id(kw.get('turn_id')),
                   tool_call_id=_id(kw.get('tool_call_id')), api_request_id=_id(kw.get('api_request_id')),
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
