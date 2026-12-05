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
    from .shadow import _redact_text, _sensitive
else:  # file-path loaders (service._sibling, tests)
    import importlib.util as _util
    from pathlib import Path as _Path
    _spec = _util.spec_from_file_location('hermes_safeagents_shadow_for_context', _Path(__file__).with_name('shadow.py'))
    _shadow = _util.module_from_spec(_spec)
    _spec.loader.exec_module(_shadow)
    _redact_text, _sensitive = _shadow._redact_text, _shadow._sensitive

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


def preview(tool, arguments):
    """One line saying what the call targeted, e.g. ``pytest -q tests/x.py`` or ``src/a.py``; None if unknown.

    ``arguments`` is the JSON text or object the model sent. Credential-named values are never previewed."""
    if isinstance(arguments, str):
        if len(arguments) > PARSE_LIMIT:
            return _short(arguments, PREVIEW_CHARS)
        try:
            arguments = json.loads(arguments)
        except ValueError:
            return _short(arguments, PREVIEW_CHARS)
    if isinstance(arguments, str):
        return _short(arguments, PREVIEW_CHARS)
    if not isinstance(arguments, dict):
        return None
    for key in (PRIMARY.get(tool, ()) if isinstance(tool, str) else ()) + GENERIC:
        value = arguments.get(key)
        if isinstance(value, list) and value and all(isinstance(v, str) for v in value[:5]):
            value = ' '.join(value[:5])
        if isinstance(value, str) and value.strip() and not _sensitive(key, value):
            if key in ('code', 'script'):  # first meaningful line of code
                value = next((line for line in value.splitlines() if line.strip() and not line.lstrip().startswith('#')), value)
            return _short(value, PREVIEW_CHARS)
    for key, value in list(arguments.items())[:20]:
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
                    except ValueError:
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
