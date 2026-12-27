"""Readable context for the pane: short, redacted previews of what a tool call targeted, the request that
started each turn, and session titles.

Read-only and local. Previews come from Hermes's own ``state.db`` (assistant ``tool_calls`` keyed by call
id) and from the SafeAgents journal's ``arguments``; nothing new is recorded. Every string returned is
cut, credential-redacted (the shadow scorer's patterns and key rules) and cut again, so a secret that
straddles the cut is still caught. Redaction is best effort, not a guarantee; the pane is a local view.
``HERMES_SAFEAGENTS_PREVIEWS=0`` turns all of it off.

Queries are bounded (LIMIT, one session, recent rows) and run with a short timeout.
"""
import json
import re
import sqlite3
from contextlib import closing

if __package__:
    from ..hooks.shadow import _redact_text, _sensitive, bounded_arguments
else:  # file-path loaders (service._sibling, tests)
    import importlib.util as _util
    from pathlib import Path as _Path
    _spec = _util.spec_from_file_location('hermes_safeagents_shadow_for_context', _Path(__file__).resolve().parents[1] / 'hooks' / 'shadow.py')
    _shadow = _util.module_from_spec(_spec)
    _spec.loader.exec_module(_shadow)
    _redact_text, _sensitive, bounded_arguments = _shadow._redact_text, _shadow._sensitive, _shadow.bounded_arguments

PREVIEW_CHARS = 120
REQUEST_CHARS = 80
RAW_CUT = 400            # characters redacted before the final cut (margin for straddling secrets)
PARSE_LIMIT = 64 * 1024  # arguments longer than this are not parsed; their head is previewed as text
CALL_ROWS = 400          # assistant rows scanned for one session's tool calls
REQUEST_ROWS = 200       # user rows scanned for one session's turn requests
TITLE_SESSIONS = 50

# Which argument names what a call is about, per tool family; first match wins.
PRIMARY = {
    'terminal': ('command', 'cmd'), 'execute_code': ('code', 'script'), 'process': ('command', 'action'),
    'read_file': ('path', 'file_path'), 'write_file': ('path', 'file_path'), 'patch': ('path', 'file_path'),
    'search_files': ('pattern', 'query', 'path'), 'browser_navigate': ('url',), 'web_search': ('query',),
    'web_extract': ('urls', 'url'), 'skill_view': ('name',), 'memory': ('action', 'target'),
}
GENERIC = ('command', 'cmd', 'path', 'file_path', 'url', 'query', 'pattern', 'code', 'name', 'action', 'text')
# Wire text Hermes sends as role=user that a person did not type (display_kind NULL rows included).
# Preview-only additions to the shadow patterns (previews are read by people, so err on hiding):
# a PEM block hides everything after its header (the shared pattern matches only the header line), and
# a credential flag hides the value that follows it, with or without '='.
PEM = re.compile(r'-----BEGIN[^\n]*', re.S)
FLAG_VALUE = re.compile(r'(?i)(?<!\S)(--?(?:[a-z]+-)?(?:password|passwd|pass|pwd|token|secret|api-?key|auth)(?:=|\s+))(\S+)')
# Includes Hermes's compaction restatement of an unfinished request (session_rules.turns, #100818).
NOT_TYPED = re.compile(r'^\s*(\[CONTEXT COMPACTION|\[STILL IN PROGRESS|<memory|<system|\[SYSTEM|\[Background|\[Note:|\[IMPORTANT)', re.I)


def _short(text, limit):
    """Hide PEM bodies, collapse whitespace, cut with a margin, redact, then cut to ``limit`` characters."""
    if not isinstance(text, str):
        return None
    head = text[:RAW_CUT * 4]
    marker = head.find('-----BEGIN')
    if marker >= 0 or len(text) > len(head) and '-----BEGIN' in text[len(head) - 10:len(head) + 10]:
        head = head[:max(marker, 0)] + '[REDACTED:pem_block]'
    head = ' '.join(head.split())[:RAW_CUT]
    head = FLAG_VALUE.sub(lambda m: m.group(1) + '[REDACTED:flag_value]', head)
    cleaned, _ = _redact_text(head)
    cleaned = cleaned.strip()
    if not cleaned:
        return None
    return cleaned if len(cleaned) <= limit else cleaned[:limit - 1].rstrip() + '…'


# Code previews: skip what every script starts with, prefer the line a reviewer would look at first.
BOILERPLATE = re.compile(r'^\s*(#|$|import\s|from\s+\S+\s+import\s|"""|\'\'\'|if\s+__name__\s*==)')
NOTEWORTHY = re.compile(r'(?i)(environ|getenv|secret|token|passw|api[_-]?key|credential|subprocess|os\.system|popen|'
                        r'requests\.|urllib|httpx|socket|curl|wget|open\([^\n]{0,200}["\'][wa]|write|unlink|rmtree|remove\(|chmod|eval\(|exec\()')


def code_preview(code):
    """The most telling line of a code argument, with how many more lines there are."""
    lines = [line for line in code[:PARSE_LIMIT].splitlines() if line.strip()]
    body = [line for line in lines if not BOILERPLATE.match(line)]
    # Only each line's head is searched: bounded work however long a line is.
    pick = next((line for line in body if NOTEWORTHY.search(line[:300])), body[0] if body else (lines[0] if lines else ''))
    rest = len(lines) - 1
    text = _short(pick, PREVIEW_CHARS - 14 if rest > 0 else PREVIEW_CHARS)
    return f'{text}  (+{rest} lines)' if text and rest > 0 else text


def operations_preview(operations):
    """``skill_manage`` / ``memory`` send an ``operations`` list: each operation's action with its skill
    name or memory target (and a supporting file), e.g. ``patch hermes-agent · add user``. Only those
    keys are read, never content or old/new strings; ``op`` is the legacy name of ``action`` and is used
    only when there is none. Secrets in these values rely on ``_short``'s pattern redaction."""
    parts = []
    for op in operations[:3]:
        if not isinstance(op, dict):
            continue
        words = []
        for key in ('action', 'op', 'name', 'target', 'file_path'):
            value = op.get(key)
            if isinstance(value, str) and value.strip() and not _sensitive(key, value) and not (key == 'op' and words):
                words.append(value.strip())
        if words:
            parts.append(' '.join(words))
    if not parts:
        return None
    more = len(operations) - 3
    return _short(' · '.join(parts) + (f' (+{more} more)' if more > 0 else ''), PREVIEW_CHARS)


def preview(tool, arguments, _depth=0):
    """One line saying what the call targeted, e.g. ``pytest -q tests/x.py`` or ``src/a.py``; None if unknown.

    ``arguments`` is the JSON text or object the model sent. Credential-named values are never previewed."""
    if isinstance(arguments, str):
        if len(arguments) > PARSE_LIMIT:
            return _short(arguments, PREVIEW_CHARS)
        try:
            arguments = json.loads(arguments)
        except (ValueError, RecursionError):
            return _short(arguments, PREVIEW_CHARS)
    if isinstance(arguments, str):
        return _short(arguments, PREVIEW_CHARS)
    if not isinstance(arguments, dict):
        return None
    # Hermes's tool_call wrapper: {"calls": [{"name", "arguments"}, ...]} shares its id with the inner call,
    # so the target is the inner calls' own previews (one level deep).
    if tool == 'tool_call' and _depth == 0 and isinstance(arguments.get('calls'), list):
        parts = [preview(c.get('name'), c.get('arguments'), 1) for c in arguments['calls'][:3] if isinstance(c, dict)]
        parts = [part for part in parts if part]
        return _short(' · '.join(parts), PREVIEW_CHARS) if parts else None
    if isinstance(arguments.get('operations'), list):
        # Never fall through to the catch-all below: it could preview a top-level content string.
        return operations_preview(arguments['operations'])
    for key in (PRIMARY.get(tool, ()) if isinstance(tool, str) else ()) + GENERIC:
        value = arguments.get(key)
        if isinstance(value, list) and value and all(isinstance(v, str) for v in value[:5]):
            value = ' '.join(value[:5])
        if isinstance(value, str) and value.strip() and not _sensitive(key, value):
            if key in ('code', 'script'):
                return code_preview(value)
            return _short(value, PREVIEW_CHARS)
    for key, value in list(arguments.items())[:20]:
        if isinstance(value, list) and value and all(isinstance(v, str) for v in value[:5]):
            value = ' '.join(value[:5])
        if isinstance(value, str) and value.strip() and not _sensitive(key, value):
            return _short(value, PREVIEW_CHARS)
    return None


def request_line(text):
    """First non-empty line of a user message, redacted and cut; None for wire text nobody typed."""
    if isinstance(text, str) and text.lstrip().startswith('[{'):  # multimodal parts stored as JSON
        try:
            parts = json.loads(text)
            text = next((p['text'] for p in parts if isinstance(p, dict) and isinstance(p.get('text'), str)), None)
        except (ValueError, TypeError):
            pass
    if not isinstance(text, str) or NOT_TYPED.match(text):
        return None
    line = next((line for line in text[:RAW_CUT * 4].splitlines() if line.strip()), None)
    return _short(line, REQUEST_CHARS)


def _connect(path):
    return closing(sqlite3.connect(path.as_uri() + '?mode=ro', uri=True, timeout=0.5))


def read(db_path, session_id=None, session_ids=()):
    """{'previews': {tool_call_id: text}, 'requests': [(time, text)], 'titles': {session_id: title}} from
    ``state.db``. Each query stands alone: one that fails (a locked file, another Hermes schema) leaves the
    others' results. Never raises."""
    out = {'previews': {}, 'requests': [], 'titles': {}}
    try:
        if not db_path.is_file():
            return out
        db_ctx = _connect(db_path)
    except (OSError, ValueError, sqlite3.Error):
        return out
    with db_ctx as db:
        if session_id:
            try:
                rows = db.execute('SELECT tool_calls FROM messages WHERE session_id=? AND role=\'assistant\' '
                                  'AND tool_calls IS NOT NULL ORDER BY id DESC LIMIT ?', (session_id, CALL_ROWS)).fetchall()
                for (raw,) in rows:
                    try:
                        calls = json.loads(raw) if isinstance(raw, str) and len(raw) <= 4 * PARSE_LIMIT else []
                    except (ValueError, RecursionError):
                        continue
                    for call in calls if isinstance(calls, list) else []:
                        function = call.get('function') if isinstance(call, dict) else None
                        if not isinstance(function, dict):
                            continue
                        text = preview(function.get('name'), function.get('arguments'))
                        for key in ('id', 'call_id'):
                            if isinstance(call.get(key), str) and text and call[key] not in out['previews']:
                                out['previews'][call[key]] = text
            except Exception:  # noqa: BLE001 - a preview is optional; never fail the overview
                out['previews'] = {}
            try:
                rows = db.execute('SELECT timestamp, substr(content, 1, ?) FROM messages WHERE session_id=? '
                                  'AND role=\'user\' AND display_kind IS NULL AND active=1 ORDER BY id DESC LIMIT ?',
                                  (RAW_CUT * 4, session_id, REQUEST_ROWS)).fetchall()
                out['requests'] = sorted((stamp, line) for stamp, content in rows
                                         if isinstance(stamp, (int, float)) and (line := request_line(content)))
            except Exception:  # noqa: BLE001
                out['requests'] = []
        ids = [sid for sid in dict.fromkeys(session_ids) if isinstance(sid, str)][:TITLE_SESSIONS]
        if ids:
            try:
                marks = ','.join('?' * len(ids))
                for sid, title in db.execute(f'SELECT id, substr(title, 1, 400) FROM sessions WHERE id IN ({marks})', ids):
                    text = _short(title, REQUEST_CHARS)
                    if text:
                        out['titles'][sid] = text
            except Exception:  # noqa: BLE001
                out['titles'] = {}
    return out


FULL_CHARS = 4000        # full-call view: the shadow scorer's rendered-argument limit
REASON_CHARS = 800
FIND_BEFORE_S, FIND_AFTER_S = 15, 120  # journal record time vs the assistant row that carried the call
FIND_ROWS = 300


# A PEM block from its header through its END line, or to the end of the text when cut away.
# (Private key blocks are already fully redacted to [REDACTED:private_key] by evidence.redact.)
PEM_BLOCK = re.compile(r'-----BEGIN[^\n]*[\s\S]*?(?:-----END[^\n]*-----|\Z)')


def _strip_pem(text):
    return PEM_BLOCK.sub('[REDACTED:pem_block]', text).replace('[REDACTED:private_key]', '[REDACTED:pem_block]')


def full_arguments(arguments):
    """(text, truncated): the whole call for a person to read, redacted like the shadow scorer's rendering
    (patterns, credential-named keys and flags, a second pass over the text) plus PEM bodies, at most
    FULL_CHARS. Multi-line string values are shown as they are, not JSON-escaped."""
    if isinstance(arguments, str):
        try:
            arguments = json.loads(arguments[:PARSE_LIMIT * 4])
        except (ValueError, RecursionError):
            text, _ = _redact_text(_strip_pem(arguments[:FULL_CHARS + RAW_CUT]))
            text = FLAG_VALUE.sub(lambda m: m.group(1) + '[REDACTED:flag_value]', text)
            return text[:FULL_CHARS], len(arguments) > FULL_CHARS
    try:
        rendered, _ = bounded_arguments(arguments)
    except (ValueError, RecursionError):
        return '[arguments could not be rendered]', False
    if isinstance(rendered, str):
        text, truncated = rendered, rendered.endswith(' [...]')
    elif isinstance(rendered, dict):
        lines = []
        for key, value in rendered.items():
            if isinstance(value, str) and ('\n' in value or len(value) > 80):
                lines.append(f'{key}:\n{value}')
            else:
                lines.append(f'{key}: {json.dumps(value, ensure_ascii=False)}')
        text, truncated = '\n'.join(lines), False
    else:
        text, truncated = json.dumps(rendered, ensure_ascii=False, indent=2), False
    text = FLAG_VALUE.sub(lambda m: m.group(1) + '[REDACTED:flag_value]', _strip_pem(text))
    text, _ = _redact_text(text)
    return (text[:FULL_CHARS], truncated or len(text) > FULL_CHARS)


def reason_text(judge):
    """The judge's recorded explanation after its 'allow:'/'block:'/'error:' outcome word, redacted and cut."""
    if not isinstance(judge, str) or ':' not in judge:
        return None
    reason = judge.split(':', 1)[1]
    reason = re.sub(r'\s*observation_id=[0-9a-f-]{36}', '', reason)
    cleaned = FLAG_VALUE.sub(lambda m: m.group(1) + '[REDACTED:flag_value]', ' '.join(_strip_pem(reason[:REASON_CHARS + RAW_CUT]).split()))
    cleaned, _ = _redact_text(cleaned)
    return (cleaned[:REASON_CHARS - 1] + '…' if len(cleaned) > REASON_CHARS else cleaned) or None


def proxy_request(task):
    """The latest user text the proxy saw (SafeAgents joins every user-role message, newest last), skipping
    wire text nobody typed and Hermes's 'Current time:' context lines. A fallback when no conversation
    is linked; it can include harness text."""
    if not isinstance(task, str):
        return None
    for part in reversed(task.split('\n\n')):
        lines = [line for line in part.splitlines() if line.strip() and not line.startswith('Current time:')]
        text = '\n'.join(lines).strip()
        if text and not NOT_TYPED.match(text) and text != '[...]':
            return _short(text, 300)
    return None


def canonical(arguments):
    """Arguments compared as data: parsed JSON re-encoded with sorted keys, else the raw text; None if absent."""
    if isinstance(arguments, str):
        try:
            arguments = json.loads(arguments)
        except (ValueError, RecursionError):
            return arguments
    try:
        return json.dumps(arguments, sort_keys=True, separators=(',', ':'), ensure_ascii=False)
    except (TypeError, ValueError, RecursionError):
        return None


def find_call(db_path, tool, arguments, stamp):
    """The Hermes call a journal finding refers to, searched in every session: an assistant row within the
    window whose tool call has the same tool, an id, and identical arguments (compared as data). Unique or
    nothing: {'session_id', 'tool_call_id', 'time', 'title', 'request'} or None."""
    target = canonical(arguments) if isinstance(arguments, str) and len(arguments) <= 4 * PARSE_LIMIT else None
    if not (isinstance(tool, str) and target and isinstance(stamp, (int, float))):
        return None
    try:
        if not db_path.is_file():
            return None
        with _connect(db_path) as db:
            rows = db.execute('SELECT session_id, timestamp, tool_calls FROM messages WHERE role=\'assistant\' '
                              'AND tool_calls IS NOT NULL AND timestamp BETWEEN ? AND ? ORDER BY id LIMIT ?',
                              (stamp - FIND_BEFORE_S, stamp + FIND_AFTER_S, FIND_ROWS)).fetchall()
            hits = []
            for sid, when, raw in rows:
                try:
                    calls = json.loads(raw) if isinstance(raw, str) and len(raw) <= 4 * PARSE_LIMIT else []
                except (ValueError, RecursionError):
                    continue
                for call in calls if isinstance(calls, list) else []:
                    function = call.get('function') if isinstance(call, dict) else None
                    cid = call.get('id') if isinstance(call, dict) and isinstance(call.get('id'), str) else (call.get('call_id') if isinstance(call, dict) else None)
                    if (isinstance(function, dict) and function.get('name') == tool and isinstance(cid, str) and cid
                            and canonical(function.get('arguments')) == target):
                        hits.append((sid, cid, when))
            if len({(sid, cid) for sid, cid, _ in hits}) != 1:
                return None
            sid, cid, when = hits[0]
            title = db.execute('SELECT substr(title, 1, 400) FROM sessions WHERE id=?', (sid,)).fetchone()
            try:
                users = db.execute('SELECT substr(content, 1, ?) FROM messages WHERE session_id=? AND role=\'user\' '
                                   'AND display_kind IS NULL AND active=1 AND timestamp<=? ORDER BY id DESC LIMIT 20',
                                   (RAW_CUT * 4, sid, when + 1)).fetchall()
            except sqlite3.Error:
                users = []
            request = next((line for (content,) in users if (line := request_line(content))), None)
            return {'session_id': sid, 'tool_call_id': cid, 'time': when,
                    'title': _short(title[0], REQUEST_CHARS) if title else None, 'request': request}
    except (OSError, ValueError, sqlite3.Error):
        return None


# ---- Where a finding matched (OpenSpec finding-match) --------------------------------------------
HOST_REASON = re.compile(r'host `([^`\s]{1,253})` appears nowhere in the conversation')
LINE_CUT = 2000      # characters of one line considered (bounded work)
BEFORE_CHARS, MATCH_CHARS, AFTER_CHARS, CONTEXT_CHARS = 18, 80, 60, 160  # short lead: the highlight stays in view


def _redact_line(text):
    """One line as people may see it: PEM, credential flag values and the shadow patterns redacted."""
    text = FLAG_VALUE.sub(lambda m: m.group(1) + '[REDACTED:flag_value]', _strip_pem(text[:LINE_CUT]))
    cleaned, _ = _redact_text(text)
    return cleaned


def locate_host(reason, arguments):
    """For an 'unfamiliar network host' finding: SafeAgents' own reason names the host; find it in the
    call's argument strings. {'text', 'start', 'end', 'channel'} or None."""
    found = HOST_REASON.fullmatch(reason) if isinstance(reason, str) else None
    if not found or not isinstance(arguments, str):
        return None
    host = found.group(1)
    # Whole host names only: 'evil.com' must not match inside 'notevil.com'.
    bounded = re.compile(r'(?<![A-Za-z0-9.-])' + re.escape(host) + r'(?![A-Za-z0-9-])')
    try:
        values = json.loads(arguments[:PARSE_LIMIT * 4])
    except (ValueError, RecursionError):
        values = arguments
    stack, seen = [values], 0
    while stack and seen < 2000:
        value = stack.pop(0)
        seen += 1
        if isinstance(value, str):
            hit = bounded.search(value[:PARSE_LIMIT * 4])
            if hit:
                return {'text': value, 'start': hit.start(), 'end': hit.end(), 'channel': 'arguments', 'host': host}
        elif isinstance(value, dict):
            stack.extend(value.values())
        elif isinstance(value, list):
            stack.extend(value)
    return None


def _pem_lines(text):
    """Line numbers (0-based) inside a PEM block, from its BEGIN line through its END line (or to the end).
    Blanked before any line is shown: a key body line carries no header for per-line redaction to see."""
    blocked = set()
    for found in re.finditer(r'-----BEGIN[^\n]*[\s\S]*?(?:-----END[^\n]*-----|\Z)', text):
        blocked.update(range(text.count('\n', 0, found.start()), text.count('\n', 0, found.end()) + 1))
    return blocked


def excerpt(text, start, end, around=3, line_base=0, total=None):
    """The matched line, redacted, split around the match for highlighting, plus a few redacted lines of
    context. PEM blocks are blanked across lines first. The matched text is shown only when it survives
    redaction unchanged; a match that is itself a credential shows as its redaction marker. ``text`` may be
    a window of whole lines: ``line_base`` lines precede it and ``total`` is the full line count."""
    if not (isinstance(text, str) and isinstance(start, int) and isinstance(end, int) and 0 <= start < end <= len(text)):
        return None
    blocked = _pem_lines(text[:PARSE_LIMIT * 4])
    lines = ['[REDACTED:pem_block]' if n in blocked else line for n, line in enumerate(text.split('\n'))]
    index = text.count('\n', 0, start)
    col = start - (text.rfind('\n', 0, start) + 1)
    line = lines[index]
    raw = line[col:min(col + (end - start), len(line))]
    redacted = _redact_line(line)
    if raw and raw in redacted:
        spots = [i for i in range(len(redacted)) if redacted.startswith(raw, i)]
        at = min(spots, key=lambda i: abs(i - col))
        before, hit, after, hidden = redacted[:at], raw, redacted[at + len(raw):], False
    else:
        marker = redacted.find('[REDACTED')
        close = redacted.find(']', marker) + 1 if marker >= 0 else -1
        before, hit, after, hidden = (redacted[:marker], redacted[marker:close], redacted[close:], True) if marker >= 0 else (redacted, '', '', True)
    lead = before.lstrip()
    trimmed = {'before': ('…' + lead[-BEFORE_CHARS:]) if len(lead) > BEFORE_CHARS else lead,
               'match': hit[:MATCH_CHARS] + ('…' if len(hit) > MATCH_CHARS else ''),
               'after': (after[:AFTER_CHARS] + '…') if len(after) > AFTER_CHARS else after}
    low, high = max(0, index - around), min(len(lines), index + around + 1)
    context = []
    for n in range(low, high):
        shown = _redact_line(lines[n])
        context.append({'n': line_base + n + 1, 'text': shown[:CONTEXT_CHARS] + ('…' if len(shown) > CONTEXT_CHARS else '')})
    return {'line': line_base + index + 1, 'of': total if isinstance(total, int) else line_base + len(lines), **trimmed, 'hidden': hidden, 'context': context,
            'hit': {'before': before[-200:], 'match': hit[:200], 'after': after[:200]}}
