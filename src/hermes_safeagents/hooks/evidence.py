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
import itertools
import logging
import math
import os
import re
import threading
import time
import weakref
from pathlib import Path

LOG = logging.getLogger('hermes-safeagents')
SCHEMA = 2
SELF_SCAN_CHARS = 1 << 18  # total string/key characters scanned for self-protection matches per call


def _load_selfguard():
    if __package__:
        from ..shared import selfguard
        return selfguard
    import importlib.util as util  # file-path loaders (tests, observe.py)
    spec = util.spec_from_file_location('hermes_safeagents_selfguard', Path(__file__).resolve().parents[1] / 'shared' / 'selfguard.py')
    module = util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


try:
    selfguard = _load_selfguard()
except Exception:  # never let a broken optional module stop the plugin from loading
    selfguard = None


def _self_protection_scan(args):
    """(check ids, truncated): every string and key scanned on its own, in walk order, up to
    SELF_SCAN_CHARS characters in total. Strings are matched raw, never JSON-escaped."""
    hits, budget, truncated, stack, pushed = [], SELF_SCAN_CHARS, False, [args], 1
    while stack:
        value = stack.pop()
        if isinstance(value, (dict, list, tuple)):
            children = (list(value.values()) + [key for key in value if isinstance(key, str)]
                        if isinstance(value, dict) else value)
            pushed += len(children)  # counted on push, so a cyclic structure cannot grow the stack unbounded
            if pushed > ARGS_MAX_ITEMS:
                return hits, True
            stack.extend(children)
            continue
        if not isinstance(value, str) or not value:
            continue
        if budget <= 0:
            return hits, True
        part = value[:budget]
        truncated = truncated or len(part) < len(value)
        budget -= len(part)
        for check_id in selfguard.matches(part):
            if check_id not in hits:
                hits.append(check_id)
    return hits, truncated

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


# Hermes d29f6663 background_review.py composes the fork's user message exactly as: prompt, optional /refine
# focus section, then a fixed tool-restriction suffix (optionally naming configured extra tools).
REVIEW_FOCUS = ('\n\nThe user explicitly requested this review with the following focus — prioritize it over the '
                'general instructions above:\n')
REVIEW_SUFFIX = re.compile(r'\n\nYou can only call (?:memory and skill |skill )management tools\. Other tools will be '
                           r'denied at runtime — do not attempt them\.(?: Exception — these configured tools are also '
                           r'allowed: [^\n]*\.)?\Z')


def composed_review_message(message, prompt):
    """True when ``message`` is exactly ``prompt`` [+ focus section] + Hermes's fixed suffix."""
    if not message.startswith(prompt):
        return False
    rest = message[len(prompt):]
    suffix = REVIEW_SUFFIX.search(rest)
    if suffix is None:
        return False
    middle = rest[:suffix.start()]
    return middle == '' or middle.startswith(REVIEW_FOCUS)


def review_prompts():
    """Hermes background-review prompt constants ({name: text}), loaded at runtime; {} when unavailable."""
    try:
        from agent import background_review as module
    except Exception:
        return {}
    return {name: value for name, value in vars(module).items()
            if name.endswith('_REVIEW_PROMPT') and isinstance(value, str) and len(value) >= 200}

SECRET_PATTERNS = (
    ('private_key', re.compile(
        r'-----BEGIN [A-Z ]*PRIVATE KEY(?: BLOCK)?-----[\s\S]*?(?:-----END [A-Z ]*PRIVATE KEY(?: BLOCK)?-----|\Z)')),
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


UUID4 = re.compile(r'[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}')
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
    """Hermes's strong genuine-inbound-message test; the weaker turn test only if it is missing."""
    try:
        from agent.conversation_compression import _is_real_user_message
        return _is_real_user_message
    except Exception:
        pass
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
        collector._new_process()  # the child's rows are a new sequence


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


def _cap_strings(value, limit, budget=None):
    """Copy for hashing the first ``limit`` canonical bytes, with bounded total work and allocation.

    Walks in canonical order (dict items sorted by key, as ``sort_keys=True`` encodes them), cuts every
    string and key to ``limit`` characters, and stops copying once the characters already copied exceed
    ``limit``: UTF-8 bytes are at least characters, so everything after that point lies beyond the hashed
    prefix. Total copied text is therefore at most about 2 * ``limit`` characters (one cut item may cross
    the budget), whatever the number of items. Structure size is already bounded by _too_many_nodes."""
    budget = [limit + 1] if budget is None else budget
    if isinstance(value, str):
        budget[0] -= min(len(value), limit)
        return value[:limit]
    if isinstance(value, dict):
        out = {}
        for key, item in sorted(value.items(), key=lambda kv: kv[0]):  # TypeError on mixed keys, as json
            if budget[0] < 0:
                break
            budget[0] -= min(len(key), limit) if isinstance(key, str) else 1
            out[key[:limit] if isinstance(key, str) else key] = _cap_strings(item, limit, budget)
        return out
    if isinstance(value, (list, tuple)):
        out = []
        for item in value:
            if budget[0] < 0:
                break
            budget[0] -= 1
            out.append(_cap_strings(item, limit, budget))
        return out
    budget[0] -= 1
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


_CLOCK = threading.local()


def task_shape(session_id, task_id):
    """Coarse, text-free shape of a task id for provenance checks in the trial report."""
    if not task_id:
        return 'missing'
    if task_id == session_id:
        return 'session'
    if UUID4.fullmatch(task_id):
        return 'uuid4'
    for prefix in ('sa-', 'cron:', 'bg_', 'dtask:', 'task_', 'preview_', 'sha256:'):
        if task_id.startswith(prefix):
            return prefix.rstrip(':_-')
    return 'session_like' if re.fullmatch(r'\d{8}_\d{6}_[0-9a-f]{6}', task_id) else 'other'


def _safe(method):
    """A callback never raises to Hermes and always returns None. Its duration up to the row being queued
    is recorded on the row (``hook_us``), so the trial can check hook latency from the store alone."""
    @functools.wraps(method)
    def wrapper(self, **kw):
        _CLOCK.started = time.perf_counter()
        try:
            method(self, **kw)
        except Exception as exc:
            LOG.warning('Evidence observation unavailable (%s)', type(exc).__name__)
        return None
    return wrapper


LOCAL_PLATFORMS = frozenset({'cli', 'tui', 'desktop', 'local'})  # a missing platform is 'unknown', never local
ARRIVALS_PER_CHAT = 4096   # row keys remembered per chat
RECENT_TOOL_CALLS = 24       # prior assistant tool calls kept per chat for live classifier context (no tool outputs)
RECENT_TOOL_ARG_CHARS = 2048 # per-call argument cap after redaction
LEDGER_PER_CHAT = 200      # restriction entries kept per chat
PROCESSED_PER_SESSION = 64 # recent request ids processed per session
ADMISSIONS = 512           # gateway admissions remembered for sender matching
ADMISSION_WINDOW = 600.0   # seconds between a gateway admission and the history row it matches
EVICTED_CHATS = 4096       # keys of evicted chats that held restrictions (their ledger is then unknown)
HCOM_BATCH = re.compile(r'^\s*<hcom>.*</hcom>\s*$', re.S)


def _is_hcom_batch(message):
    """Detect an <hcom>...</hcom> batch on the untruncated message content (LIBRARY_REVIEW §1.6)."""
    parts = _text_parts(message) if isinstance(message, dict) else []
    if not parts:
        return False
    first = parts[0].lstrip()
    last = parts[-1].rstrip()
    return first.startswith('<hcom>') and last.endswith('</hcom>')


def _row_key(message):
    row_id = _scalar(message.get('_row_id')) if isinstance(message, dict) else None
    if row_id is not None:
        return f'row:{row_id}'
    return 'sha:' + _sha(f"{message.get('timestamp')}|{_content_text(message)}")


def _complete_text(message, limit):
    """Unlike the observation preview, a partial row must never clear a pending check."""
    content = message.get('content')
    if not isinstance(content, str):
        if not isinstance(content, list) or len(content) > 1000:
            return None
        if any(not isinstance(b, dict) or b.get('type') != 'text' or not isinstance(b.get('text'), str)
               for b in content):
            return None
        if sum(len(b['text']) for b in content) + 2 * (len(content) - 1) > limit:
            return None
    text = _content_text(message, limit + 1)
    if not text.strip() or len(text) > limit or redact(text)[1]:
        return None
    return text


def _ledger():
    if __package__:
        from ..gate import ledger
        return ledger
    import importlib.util
    import sys
    import types
    prefix = '_hsa_standalone_pkg'
    mod_name = f'{prefix}.gate.ledger'
    if mod_name in sys.modules:
        return sys.modules[mod_name]
    plugin_root = Path(__file__).resolve().parents[1]
    gate_dir = plugin_root / 'gate'
    added = []
    try:
        if prefix not in sys.modules:
            root_pkg = types.ModuleType(prefix)
            root_pkg.__path__ = [str(plugin_root)]
            sys.modules[prefix] = root_pkg
            added.append(prefix)
        gate_pkg_name = f'{prefix}.gate'
        if gate_pkg_name not in sys.modules:
            gate_pkg = types.ModuleType(gate_pkg_name)
            gate_pkg.__path__ = [str(gate_dir)]
            sys.modules[gate_pkg_name] = gate_pkg
            added.append(gate_pkg_name)
        spec = importlib.util.spec_from_file_location(mod_name, gate_dir / 'ledger.py')
        mod = importlib.util.module_from_spec(spec)
        sys.modules[mod_name] = mod
        added.append(mod_name)
        spec.loader.exec_module(mod)
        return mod
    except BaseException:
        for name in added:
            sys.modules.pop(name, None)
        raise


def _extract_recent_calls(history):
    """Bounded recent assistant tool calls (name + redacted arguments) from conversation history.
    Never includes raw tool outputs or assistant prose (Claude Code Auto Mode / DeepSeek model)."""
    calls = []
    for row in history or ():
        if not isinstance(row, dict) or row.get('role') != 'assistant':
            continue
        for tc in row.get('tool_calls') or ():
            if not isinstance(tc, dict):
                continue
            fn = tc.get('function') if isinstance(tc.get('function'), dict) else tc
            name = fn.get('name')
            if not isinstance(name, str) or not name.strip():
                continue
            name = name.strip()[:128]
            raw_args = fn.get('arguments')
            if isinstance(raw_args, str):
                text = raw_args
            elif raw_args is None:
                text = '{}'
            else:
                try:
                    text = json.dumps(raw_args, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(',', ':'))
                except (TypeError, ValueError):
                    text = '{}'
            redacted, _ = redact(text[:RECENT_TOOL_ARG_CHARS + MARGIN])
            if len(text) > RECENT_TOOL_ARG_CHARS or len(redacted) > RECENT_TOOL_ARG_CHARS:
                args_json = json.dumps({'_truncated': True, 'preview': redacted[:RECENT_TOOL_ARG_CHARS - 64]},
                                       ensure_ascii=False, separators=(',', ':'))
            else:
                args_json = redacted
            calls.append((name, args_json))
    return calls[-RECENT_TOOL_CALLS:]


class EvidenceCollector:
    def __init__(self, telemetry, classifier=None, prompts=None, injection_plugins=None, *, ledger_worker=None,
                 capture_messages=False):
        self.ledger_worker = ledger_worker
        self.capture_messages = bool(capture_messages)
        self._inherited = collections.OrderedDict()
        self.telemetry = telemetry
        self.started = time.time()
        # Callable returning plugins allowed to inject messages; unknown means every arrival is unverified.
        self._injection_plugins = injection_plugins or (lambda: frozenset({'unknown'}))
        self._conversations = collections.OrderedDict()  # session id -> conversation id (from pre_tool_call)
        self._chats = collections.OrderedDict()          # chat key -> arrivals, ledger, processed request ids
        # (platform, text sha) -> [(sender id, admitted at)]. pre_api_request carries no gateway chat id, so a
        # match also needs the time window, is consumed, and two different senders in the window mean no sender.
        self._admissions = collections.OrderedDict()
        self._evicted_restricted = collections.OrderedDict()  # chat key -> True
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
        self._new_process()
        self._views_lock = threading.Lock()
        _COLLECTORS.add(self)

    def _new_process(self):
        self._process = f'{os.getpid()}-{os.urandom(4).hex()}'
        self._seq = itertools.count(1)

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

        The snapshot is only the one recorded for ``api_request_id`` (``match: 'exact'``). Without it the view
        has no snapshot (``match: None``): another request's snapshot could hold later evidence or another
        provenance, so it is never substituted. Snapshots of other tasks are never returned."""
        if not session_id or not task_id:
            return None
        with self._views_lock:
            view = self._views.get((session_id, task_id))
            if view is None:
                return None
            snapshot = view['snapshots'].get(api_request_id) if api_request_id is not None else None
            match = 'exact' if snapshot is not None else None
            carried = self._archived.get(session_id) or {'rows': (), 'approvals': ()}
            user_task = snapshot is not None and snapshot['initiated_by'] == 'user'
            archived = [dict(row) for row in carried['rows']] if user_task else []
            inherited = [dict(a) for a in carried['approvals']] if user_task else []
            return {'session_id': session_id, 'task_id': task_id, 'match': match,
                    'snapshot': None if snapshot is None else {
                        **snapshot, 'rows': [dict(row) for row in snapshot['rows']],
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
        if self._classifier is fallback_is_real_user:
            return 'display_kind_null_not_synthetic'
        return 'hermes_real_user_message' if getattr(self._classifier, '__name__', '') == '_is_real_user_message' \
            else 'hermes_real_user_turn'

    def _harness_prompt(self, user_message):
        """Name of the pinned review prompt that ``user_message`` starts with, else None."""
        if not isinstance(user_message, str):
            return None
        if not self._prompts and time.monotonic() >= self._prompts_retry:
            self._prompts = review_prompts() or None  # cache only a successful load; retry later otherwise
            self._prompts_retry = time.monotonic() + 60
        for name, prompt in (self._prompts or {}).items():
            if user_message.startswith(prompt):
                return name  # candidate only; _provenance decides
        return None

    def _provenance(self, session_id, task_id, user_message, real_texts=()):
        """(class, prompt name, rejected prompt name). Content equality never establishes harness authorship
        alone: the task must also be a fork-shaped task (Hermes gives a review fork a bare uuid4 task id)
        that is neither the session's own task nor its compaction continuation, and no authentic user row
        in the request's history may itself start with the prompt (a user pasting it)."""
        user_task = False
        if session_id and task_id:
            if task_id == session_id:
                user_task = True
            else:
                with self._views_lock:
                    user_task = task_id in self._ancestors(session_id)
        name = self._harness_prompt(user_message)
        if user_task:
            return 'user', None, name  # the session's own task is never harness, whatever it contains
        if name:
            prefix = self._prompts[name][:200]
            with self._views_lock:  # a review fork follows an observed turn of the session's own task
                parent_seen = any(key[0] == session_id and any(s['initiated_by'] == 'user' for s in v['snapshots'].values())
                                  for key, v in self._views.items())
            if (UUID4.fullmatch(task_id or '') and parent_seen and composed_review_message(user_message, self._prompts[name])
                    and not any(text.startswith(prefix) for text in real_texts)):
                return 'harness', name, None
            return 'unknown', None, name
        return 'unknown', None, None

    def _emit(self, record_type, **fields):
        row = {'schema': SCHEMA, 'type': record_type, 'time': time.time(), 'origin': 'native_hook'}
        row.update(fields)
        started = getattr(_CLOCK, 'started', None)
        # Process instance + per-process sequence: a gap in seq means rows were dropped before the store.
        row.update(process=self._process, seq=next(self._seq),
                   hook_us=round((time.perf_counter() - started) * 1e6) if started is not None else None)
        try:
            json.dumps(row, allow_nan=False)  # bounded rows only; guarantees the writer cannot choke on it
        except Exception:
            row = {'schema': SCHEMA, 'type': record_type, 'time': row['time'], 'origin': 'native_hook',
                   'process': row['process'], 'seq': row['seq'], 'hook_us': row['hook_us'], 'gaps': ['row_unserializable']}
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
        # Every user-role row (not only classified ones: a fallback classifier hides prompt-like text) for the
        # pasted-prompt check, with hashes so the turn's own message can be excluded.
        user_role = [m for m in history if isinstance(m, dict) and m.get('role') == 'user']
        return (rows, redactions, {_sha(_content_text(m)) for m in real}, dropped, selection,
                [(_content_text(m, 256).lstrip(), _sha(_content_text(m))) for m in user_role], real)

    # -- authority evidence for the gate (all under _views_lock) ----------------------------------------

    def _chat_key(self, session_id):
        if session_id in self._conversations:
            return self._conversations[session_id]
        chain = self._ancestors(session_id)
        return chain[-1] if chain else session_id

    @staticmethod
    def _new_chat():
        return {'arrivals': collections.OrderedDict(), 'ledger': [], 'processed': {}, 'last_request': None,
                'ledger_truncated': False, 'entries': [], 'visible': set(), 'request': None, 'recent_calls': []}

    def _chat(self, key):
        chat = self._chats.pop(key, None)
        if chat is None:
            chat = self._new_chat()
            chat['ledger_truncated'] = self._evicted_restricted.pop(key, False)
        self._chats[key] = chat
        while len(self._chats) > SESSION_VIEWS:
            victim, evicted = self._chats.popitem(last=False)
            if evicted['entries'] or evicted['ledger'] or evicted['ledger_truncated']:  # forgetting a restriction must not lift it
                self._bounded_put(self._evicted_restricted, victim, True, EVICTED_CHATS)
        return chat

    @property
    def _capturing_messages(self):
        return self.ledger_worker is not None or self.capture_messages

    def _learn_conversation(self, session_id, conversation_id):
        """Record the chat id and fold state kept under the session's earlier key into it."""
        old = self._chat_key(session_id)
        if self._capturing_messages and old != conversation_id and session_id in self._conversations:
            # Never migrate a previously bound chat to another lineage on a tool call.
            return
        self._bounded_put(self._conversations, session_id, conversation_id, SESSION_VIEWS * 4)
        if old == conversation_id:
            return
        source = self._chats.pop(old, None)
        truncated = self._evicted_restricted.pop(old, False)
        if source is None and not truncated:
            return
        target = self._chat(conversation_id)
        target['ledger_truncated'] = target['ledger_truncated'] or truncated
        if source is None:
            return
        if self._capturing_messages:
            if target['entries'] and source['entries']:
                # Two independently observed histories cannot safely grant authority after a merge.
                target['ledger_truncated'] = True
            target['entries'] = (target['entries'] + source['entries'])[-LEDGER_PER_CHAT:]
            target['visible'] = source['visible']
            target['request'] = source['request']
            target['recent_calls'] = (target.get('recent_calls', []) + source.get('recent_calls', []))[-RECENT_TOOL_CALLS:]
        for key, arrival in source['arrivals'].items():
            if key not in target['arrivals']:
                self._bounded_put(target['arrivals'], key, arrival, ARRIVALS_PER_CHAT)
        seen = {entry.get('row_key') for entry in target['ledger']}
        target['ledger'].extend(entry for entry in source['ledger'] if entry.get('row_key') not in seen)
        self._trim_ledger(target)
        target['ledger_truncated'] = target['ledger_truncated'] or source['ledger_truncated']
        for sid, ids in source['processed'].items():
            merged = target['processed'].setdefault(sid, collections.deque(maxlen=PROCESSED_PER_SESSION))
            merged.extend(i for i in ids if i not in merged)
        stamps = [t for t in (target['last_request'], source['last_request']) if t is not None]
        target['last_request'] = max(stamps) if stamps else None

    @staticmethod
    def _trim_ledger(chat):
        if len(chat['ledger']) > LEDGER_PER_CHAT:
            del chat['ledger'][:-LEDGER_PER_CHAT]
            chat['ledger_truncated'] = True

    def _admitted_sender(self, platform, text, stamp):
        """The gateway sender of a history row: the one admission of this text on this platform within the
        window, consumed. ``None`` when there is none, the row has no time, or senders collide."""
        entries = self._admissions.get((platform, _sha(text[:SCAN_CHARS])))
        if not entries or stamp is None:
            return None
        near = [entry for entry in entries if abs(stamp - entry[1]) <= ADMISSION_WINDOW]
        if not near or len({sender for sender, _ in near}) != 1:
            return None
        entries.remove(near[0])
        return near[0][0]

    def _observe_authority(self, session_id, api_request_id, real, initiated_by, platform,
                           task_id=None, history=(), truncated=False):
        """Arrival records and code-only ledger entries for new genuine rows; mark the request processed.
        Synchronous and in memory, so the gate's freshness check never waits for the writer."""
        try:
            injectors = frozenset(self._injection_plugins() or ())
        except Exception:
            injectors = frozenset({'unknown'})
        channel = 'local' if platform in LOCAL_PLATFORMS else ('gateway' if platform else 'unknown')
        worker = self.ledger_worker
        capturing = self._capturing_messages
        if capturing:
            ledger = _ledger()
            proposals = {}
            previous_message = None
            for row in history:
                if isinstance(row, dict) and row.get('role') == 'user' and previous_message is not None:
                    proposals[id(row)] = previous_message
                previous_message = row if isinstance(row, dict) and row.get('role') == 'assistant' else None
        arrivals = []
        with self._views_lock:
            chat = self._chat(self._chat_key(session_id))
            previous = chat['last_request']
            if capturing:
                # Do not let a request arriving during collection see a partial snapshot.
                chat['request'] = None
                chat['visible'] = set(self._inherited.get(session_id, ()))
                if (truncated
                        or (session_id in self._parents and session_id not in self._inherited)):
                    chat['ledger_truncated'] = True
                existing = {e.message.key: e for e in chat['entries']}
                seen = set()
            for message in real:
                key = _row_key(message)
                if capturing:
                    if key in seen:
                        chat['ledger_truncated'] = True
                    seen.add(key)
                if key in chat['arrivals']:
                    if capturing:
                        entry = existing.get(key)
                        if (entry is None or entry.message.text != _complete_text(message, ledger.MAX_TEXT)
                                or entry.message.timestamp != _epoch(message.get('timestamp'))):
                            chat['ledger_truncated'] = True
                        elif entry.message.session == session_id:
                            chat['visible'].add(key)
                    continue
                text = _content_text(message)
                stamp = _epoch(message.get('timestamp'))
                historical = stamp is None or stamp < self.started or (previous is not None and stamp <= previous)
                injected = 'hcom' if _is_hcom_batch(message) else ('task' if initiated_by != 'user' else None)
                sender = self._admitted_sender(platform, text, stamp) if channel == 'gateway' else None
                arrival = {'row_key': key, 'timestamp': stamp, 'channel': channel, 'sender': sender,
                           'sender_basis': 'correlated' if sender else None,
                           'historical': historical, 'unverified': bool(injectors), 'injected': injected}
                self._bounded_put(chat['arrivals'], key, arrival, ARRIVALS_PER_CHAT)
                arrivals.append(arrival)
                if capturing:
                    observed = time.time()
                    private = dict(arrival)
                    if (self._classifier is fallback_is_real_user or stamp is None or stamp > observed
                            or not fallback_is_real_user(message)):
                        private['unverified'] = True
                    proposal = proposals.get(id(message))
                    reply_to = _complete_text(proposal, ledger.MAX_TEXT) if proposal else ''
                    full_text = _complete_text(message, ledger.MAX_TEXT)
                    complete = full_text is not None and reply_to is not None
                    if not complete:
                        private['unverified'] = True
                    ledger.capture(chat, worker, private, session_id, full_text or '', reply_to or '', complete)
                    chat['visible'].add(key)
                    if len(chat['entries']) > LEDGER_PER_CHAT:
                        del chat['entries'][0]
                        chat['ledger_truncated'] = True
            processed = chat['processed'].setdefault(session_id, collections.deque(maxlen=PROCESSED_PER_SESSION))
            if api_request_id and api_request_id not in processed:
                processed.append(api_request_id)
            chat['last_request'] = time.time()
            if capturing:
                chat['visible'].intersection_update(e.message.key for e in chat['entries'])
                chat['recent_calls'] = _extract_recent_calls(history)
                chat['request'] = (session_id, task_id, api_request_id)
        return arrivals

    def _emit_arrivals(self, session_id, api_request_id, arrivals):
        for arrival in arrivals:
            self._emit('message_arrival', session_id=session_id, api_request_id=api_request_id,
                       conversation_id=self._conversations.get(session_id), **{k: v for k, v in arrival.items()})

    def is_own_line(self, session_id, task_id, conversation_id):
        """Whether the call is on the chat's own line of work: the task is the session's own (or a
        compaction continuation of it) and the session is the chat's root or an observed compaction
        descendant of it. A delegated child has its own session but inherits the parent's conversation
        id, so it is not; neither is a review fork (its own task id). Unknown ids are not."""
        if not session_id or not task_id or not conversation_id:
            return False
        with self._views_lock:
            chain = self._ancestors(session_id)
        return (task_id == session_id or task_id in chain) and \
            (session_id == conversation_id or conversation_id in chain)

    def authority(self, session_id, conversation_id=None, *, task_id=None, api_request_id=None, owners=frozenset()):
        """A copy of the chat's arrival records, ledger and processed request ids, for the gate."""
        with self._views_lock:
            if session_id and conversation_id:   # never miss state kept under the session's earlier key
                self._learn_conversation(session_id, conversation_id)
            key = conversation_id or self._chat_key(session_id)
            chat = self._chats.get(key)
            if self._capturing_messages:
                ledger = _ledger()
                if chat is None or self._chat_key(session_id) != key:
                    return {'chat': key, 'ledger_truncated': self.ledger_worker is not None}
                return {'chat': key, **ledger.view(chat, (session_id, task_id, api_request_id), owners,
                                                   include_ledger=self.ledger_worker is not None)}
            if chat is None:
                return {'chat': key, 'arrivals': [], 'ledger': [], 'processed': {},
                        'ledger_truncated': key in self._evicted_restricted}
            return {'chat': key, 'arrivals': [dict(a) for a in chat['arrivals'].values()],
                    'ledger': [dict(e) for e in chat['ledger']],
                    'processed': {sid: list(ids) for sid, ids in chat['processed'].items()},
                    'ledger_truncated': chat['ledger_truncated']}

    @_safe
    def post_gateway_admission(self, **kw):
        source = kw.get('source') if isinstance(kw.get('source'), dict) else {}
        sender = _id(source.get('user_id'))
        text = kw.get('text') if isinstance(kw.get('text'), str) else ''
        platform = _id(kw.get('platform')) or ''
        if sender and text and platform:
            key = (platform, _sha(text[:SCAN_CHARS]))
            now = time.time()
            with self._views_lock:
                entries = [entry for entry in self._admissions.get(key) or [] if now - entry[1] <= ADMISSION_WINDOW]
                entries.append((sender, now))
                self._bounded_put(self._admissions, key, entries[-16:], ADMISSIONS)

    @_safe
    def pre_api_request(self, **kw):
        gaps = ['approval_mode_unknown']
        session_id, task_id = _id(kw.get('session_id')), _id(kw.get('task_id'))
        api_request_id = _id(kw.get('api_request_id'))
        rows, redactions, real_hashes, classified, selection, real_texts, real = [], 0, set(), True, {}, [], []
        arrivals = []
        history = kw.get('conversation_history')
        history = history if isinstance(history, (list, tuple)) else []
        if len(history) > HISTORY_WINDOW:
            gaps.append('history_window_truncated')
        try:
            rows, redactions, real_hashes, dropped, selection, real_texts, real = self._select(history[-HISTORY_WINDOW:])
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
        user_message = kw.get('user_message')
        if real_texts and isinstance(user_message, str) and real_texts[-1][1] == _sha(user_message[:SCAN_CHARS]):
            real_texts = real_texts[:-1]  # the turn's own message (Hermes-authored in a fork) is not a prior user row
        initiated_by, prompt, rejected = self._provenance(session_id, task_id, user_message,
                                                          [text for text, _ in real_texts])
        if rejected:
            gaps.append('harness_prompt_unverified')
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
            arrivals = self._observe_authority(session_id, api_request_id, real, initiated_by,
                                               _id(kw.get('platform')), task_id, history[-HISTORY_WINDOW:],
                                               len(history) > HISTORY_WINDOW)
        projection = None
        try:
            projection = _sha(task_text({'messages': wire}))
        except Exception:
            gaps.append('projection_unavailable')
        self._emit('request_snapshot', session_id=session_id, task_id=task_id, turn_id=_id(kw.get('turn_id')),
                   conversation_id=self._conversations.get(session_id),
                   api_request_id=api_request_id, platform=_id(kw.get('platform')),
                   initiated_by=initiated_by, harness_prompt=prompt, harness_prompt_rejected=rejected,
                   task_shape=task_shape(session_id, task_id), compaction_summary=compacted,
                   projection_sha256=projection, user_rows=rows, redactions=redactions, selection=selection,
                   history_messages=len(history), wire_messages=len(wire),
                   non_user_wire_text={'count': count, 'sha256': hashes, 'sha256_truncated': count > len(hashes)},
                   gaps=gaps)
        self._emit_arrivals(session_id, api_request_id, arrivals)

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
                if self._capturing_messages:
                    parent = self._chats.get(self._chat_key(old))
                    if parent and parent['request'] and parent['request'][0] == old:
                        self._bounded_put(self._inherited, new, frozenset(parent['visible']), LINEAGE_LINKS)
                        self._bounded_put(self._conversations, new, self._chat_key(old), SESSION_VIEWS * 4)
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
        self_protection = []
        try:  # bounded by node count and a character budget; cycles are cut by the node count
            if selfguard is None:
                gaps.append('self_protection_unavailable')
            elif 'args_oversize' in gaps:
                gaps.append('self_protection_unscanned')
            else:
                self_protection, cut = _self_protection_scan(kw.get('args'))
                if cut:
                    gaps.append('self_protection_truncated')
        except Exception:
            gaps.append('self_protection_unscanned')
        session_id, task_id, tool_call_id = _id(kw.get('session_id')), _id(kw.get('task_id')), _id(kw.get('tool_call_id'))
        conversation_id = _id(kw.get('conversation_id'))
        if session_id and conversation_id:
            with self._views_lock:
                self._learn_conversation(session_id, conversation_id)
        if tool_call_id and session_id and task_id:
            with self._views_lock:
                previous = self._calls.get((session_id, tool_call_id))
                # A reused id from another task makes attribution depend on a matching turn id.
                collided = bool(previous) and (previous[1] != task_id or previous[4])
                self._bounded_put(self._calls, (session_id, tool_call_id),
                                  (session_id, task_id, digest, _id(kw.get('turn_id')), collided), TOOL_CALLS)
        self._emit('tool_dispatch', tool=_id(kw.get('tool_name')), session_id=session_id, conversation_id=conversation_id,
                   task_id=task_id, turn_id=_id(kw.get('turn_id')),
                   tool_call_id=tool_call_id, api_request_id=_id(kw.get('api_request_id')),
                   args_sha256=digest, args_hash_truncated=truncated, self_protection=self_protection, gaps=gaps)


EVENTS = ('pre_api_request', 'pre_approval_request', 'post_approval_response', 'post_compaction',
          'on_session_start', 'on_session_end', 'on_session_reset', 'on_session_open', 'pre_tool_call',
          'post_gateway_admission')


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


REVIEW_TURN = re.compile(r'^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)[,.]\d+ .*conversation turn: session=(\S+) .* '
                         r'origin=background_review$')
REVIEW_WINDOW_S = 600  # a review fork's requests follow its turn start


def review_turns(paths):
    """[(session, epoch)] of Hermes background-review turn starts in agent logs (local-time stamps).
    Only the session id and time are read; message previews in the line are never kept."""
    out = []
    for path in paths:
        lines = _read_store_file(path)
        for line in lines or ():
            match = REVIEW_TURN.match(line)
            if match:
                try:
                    stamp = time.mktime(time.strptime(match.group(1), '%Y-%m-%d %H:%M:%S'))
                except (ValueError, OverflowError):
                    continue
                out.append((match.group(2), stamp))
    return out


def harness_crosscheck(harness, uuid4_snapshots, turns):
    """Hard gate for provenance: every harness snapshot must follow a logged review turn of its session."""
    by_session = {}
    for session, stamp in turns:
        by_session.setdefault(session, []).append(stamp)
    def near(session, stamp):
        return any(0 <= stamp - start <= REVIEW_WINDOW_S for start in by_session.get(session, ()))
    covered = sum(any(s == session and 0 <= stamp - start <= REVIEW_WINDOW_S for s, stamp in harness)
                  for session, start in turns)
    return {'review_turns_logged': len(turns), 'harness_snapshots': len(harness),
            'harness_without_review_turn': sum(not near(s, t) for s, t in harness),
            'review_turns_with_harness_snapshot': covered,
            'uuid4_unknown_near_review_turn': sum(near(s, t) for s, t in uuid4_snapshots)}


def evidence_report(directory, agent_logs=()):
    """Counts-only summary of the evidence (and, if present, shadow) store for collector-only validation.

    Never returns recorded text: only record types, gap names, provenance classes, decider classes,
    attribution, selection and redaction counts."""
    directory = Path(directory)
    count = collections.Counter
    out = {'evidence': {'files': 0, 'records': count(), 'unparseable': 0, 'gaps': count(),
                        'initiated_by': count(), 'harness_prompt': count(), 'compaction_summary': 0,
                        'selection': count(), 'redactions': 0, 'non_user_wire_text': 0,
                        'approval_decider': count(), 'approval_choice': count(), 'approval_attributed': count(),
                        'compaction_carried_rows': 0, 'provenance_by_task_shape': count(), 'self_protection': count(),
                        'harness_prompt_rejected': 0},
           'shadow': {'files': 0, 'records': 0, 'unparseable': 0, 'by_track': {}}}
    evidence = out['evidence']
    latency, sequences, snapshots, dispatches, harness, uuid4_unknown = {}, {}, set(), [], [], []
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
            if isinstance(row.get('hook_us'), int) and not isinstance(row.get('hook_us'), bool) and row['hook_us'] >= 0:
                latency.setdefault(kind, []).append(row['hook_us'])
            if isinstance(row.get('process'), str) and _count(row.get('seq')):
                sequences.setdefault(row['process'], []).append(row['seq'])
            key = tuple(row.get(k) if isinstance(row.get(k), str) else None
                        for k in ('session_id', 'task_id', 'api_request_id'))
            gaps = row.get('gaps')
            evidence['gaps'].update(g for g in (gaps if isinstance(gaps, list) else ()) if isinstance(g, str))
            if kind == 'request_snapshot':
                snapshots.add(key)
                evidence['provenance_by_task_shape'][f"{row.get('initiated_by')}|{row.get('task_shape')}"] += 1
                evidence['harness_prompt_rejected'] += bool(row.get('harness_prompt_rejected'))
                if isinstance(row.get('session_id'), str) and isinstance(row.get('time'), (int, float)):
                    if row.get('initiated_by') == 'harness':
                        harness.append((row['session_id'], row['time']))
                    elif row.get('task_shape') == 'uuid4':
                        uuid4_unknown.append((row['session_id'], row['time']))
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
            elif kind == 'tool_dispatch':
                dispatches.append(key)
                hits = row.get('self_protection')
                known = selfguard.TITLES if selfguard is not None else {}
                evidence['self_protection'].update(h for h in (hits if isinstance(hits, list) else ()) if h in known)
            elif kind == 'compaction_rotation':
                evidence['compaction_carried_rows'] += _count(row.get('carried_rows'))
    def percentiles(values):
        values = sorted(values)
        pick = lambda q: values[min(len(values) - 1, int(q * len(values)))]  # noqa: E731
        return {'n': len(values), 'p50': pick(0.5), 'p95': pick(0.95), 'p99': pick(0.99), 'max': values[-1]}
    evidence['hook_latency_us'] = {kind: percentiles(v) for kind, v in sorted(latency.items())}
    # Rows are numbered per process; numbers missing inside a process's range were dropped before the store.
    # (Rotation removes only the oldest rows, so it moves the range start and creates no false gap.)
    evidence['dropped_rows'] = {'processes': len(sequences), 'missing_in_sequence': sum(
        max(s) - min(s) + 1 - len(set(s)) for s in sequences.values()), 'duplicates': sum(
        len(s) - len(set(s)) for s in sequences.values())}
    complete = [k for k in dispatches if all(k)]
    evidence['snapshot_coverage'] = {'tool_dispatches': len(dispatches), 'with_all_ids': len(complete),
                                     'with_request_snapshot': sum(k in snapshots for k in complete)}
    if agent_logs:
        logs = [Path(p) for p in agent_logs]
        evidence['harness_crosscheck'] = harness_crosscheck(harness, uuid4_unknown, review_turns(logs))
        evidence['harness_crosscheck']['logs_unreadable'] = sum(_read_store_file(p) is None for p in logs)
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
