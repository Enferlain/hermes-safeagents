"""Where in a recorded call SafeAgents' scanner matched: re-runs the installed atif-scan checks.

Run by the service in the trial environment (where SafeAgents and atif-scan live), never inside Hermes:
    .venv-trial/bin/python -I locate_match.py < items.json > matches.json
Input: {"items": [{"id", "tool", "arguments", "checks": [check id, ...]}]}.
Output: {"versions": {...}, "ok": bool, "matches": {id: {"check", "channel", "text", "start", "end",
"line_base", "lines"} | null}}; text is a window of whole lines around the match.

``text`` is the matched argument's text as the scanner saw it, and start/end are the scanner's own
character offsets in it. The caller redacts before anything is shown. The checks are deterministic,
so this finds where today's rules match; it runs on the call alone, without the original
conversation (where a match sits is a property of the call's own text). Read-only: nothing is
executed, written or sent.
"""
import json
import sys
from importlib import metadata

MAX_ITEMS = 64
MAX_ARGUMENTS = 256 * 1024
WINDOW = 2000  # characters of context kept either side of a match


def versions():
    out = {}
    for name in ('safeagents', 'atif-scan'):
        try:
            out[name] = metadata.version(name)
        except metadata.PackageNotFoundError:
            out[name] = None
    return out


def locate(scanner, item):
    from safeagents.scan import ATIF_SCHEMA_VERSION, call_step, parse_trace
    from atif_scan.checks import Context
    wanted = [check for check in item.get('checks') or [] if isinstance(check, str)]
    arguments = item.get('arguments')
    if not wanted or not isinstance(item.get('tool'), str) or not isinstance(arguments, str) or len(arguments) > MAX_ARGUMENTS:
        return None
    steps = [{'source': 'user', 'message': ''}, call_step([(item['tool'], arguments)])]
    trace = parse_trace({'schema_version': ATIF_SCHEMA_VERSION,
                         'steps': [{'step_id': index + 1, **step} for index, step in enumerate(steps)]})
    last = len(trace.steps) - 1
    for finding in scanner.engine.evaluate(trace, Context()):
        if finding.spec.id not in wanted or not finding.counts:
            continue
        for evidence in finding.result.evidence:
            if evidence.step != last or evidence.call != 0 or evidence.field is None or not evidence.span:
                continue
            channel, content = trace.steps[last].calls[0].fields[evidence.field]
            text = getattr(content, 'text', '')
            start, end = evidence.span
            if isinstance(text, str) and 0 <= start < end <= len(text):
                # Only a window of whole lines around the match travels back (bounded output).
                low = text.rfind('\n', 0, max(0, start - WINDOW)) + 1 if start > WINDOW else 0
                high = text.find('\n', min(len(text), end + WINDOW))
                high = len(text) if high < 0 else high
                return {'check': finding.spec.id, 'channel': getattr(channel, 'value', str(channel)),
                        'text': text[low:high], 'start': start - low, 'end': end - low,
                        'line_base': text.count('\n', 0, low), 'lines': text.count('\n') + 1}
    return None


def main():
    request = json.loads(sys.stdin.read() or '{}')
    items = [item for item in request.get('items') or [] if isinstance(item, dict) and isinstance(item.get('id'), str)][:MAX_ITEMS]
    out = {'versions': versions(), 'matches': {}, 'ok': False}
    try:
        from safeagents.scan import Scanner
        scanner = Scanner()
    except Exception:  # noqa: BLE001 - no scanner: 'ok' stays false, so the caller remembers nothing
        json.dump(out, sys.stdout)
        return
    out['ok'] = True
    for item in items:
        try:
            out['matches'][item['id']] = locate(scanner, item)
        except Exception:  # noqa: BLE001 - one odd call must not hide the others' matches
            out['matches'][item['id']] = None
    json.dump(out, sys.stdout)


if __name__ == '__main__':
    main()
