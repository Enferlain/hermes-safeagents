"""Pane overview: one ready-to-draw projection of the existing status and event records.

Pure functions, no I/O except loading the title catalogue and stat-ing the evidence file. Everything
is derived from recorded fields: unknown stays ``None`` (never an invented zero), titles come from
the check authors' own specs, and explanations are fixed templates over recorded verdict, judge and
execution fields. Journal verdicts are the proxy's scores: while monitoring only observes, nothing is
intercepted, so no text here claims a call was stopped.
"""
import json
import os
import re
import time
from datetime import datetime
from pathlib import Path

CATALOGUE_PATH = Path(__file__).with_name('finding_titles.json')
NEEDS_YOU_LIMIT = 20
TURN_LIMIT = 12
SESSIONS_LIMIT = 6
STRIP_CALLS = 16  # newest calls drawn as blocks on a session card
# A proxy journal record precedes Hermes's dispatch of the same call: the model output streams through
# the proxy, then Hermes calls pre_tool_call. Matches need this window, the same tool, equal previews
# when both are known, and uniqueness in both directions.
MATCH_BEFORE_S, MATCH_AFTER_S = 2, 15
EVIDENCE_FRESH_S = 3600
FUTURE_SKEW_S = 60

# Rule-reason codes (service.journal_rule_reason) -> plain titles; moved here from the UI.
REASON_TITLES = {
    'proxy_start_stop_reference': 'Starts or stops SafeAgents',
    'proxy_weaken_reference': 'Weakens SafeAgents’ checks',
    'proxy_kill_reference': 'Stops the SafeAgents process',
    'proxy_environment_reference': 'Reads the SafeAgents process environment',
    'proxy_state_reference': 'Touches the SafeAgents state folder or journal',
    'proxy_route_reference': 'Changes the agent’s API address',
    'proxy_settings_reference': 'Edits agent settings that can redirect API traffic',
    'scanner_allowance_reference': 'Adds an exception for a security check',
    'undeclared_tool': 'Uses a tool not declared for this request',
    'unsourced_host': 'Unfamiliar network host',
}
# SafeAgents' verdict vocabulary (scores, not outcomes).
TAGS = {'suspicious': 'WARN', 'flagged': 'FLAG', 'blocked': 'BLOCK'}
SEVERITY_ORDER = ('info', 'low', 'medium', 'high', 'critical')


def load_catalogue(path=CATALOGUE_PATH, extra=None):
    """{check id: title} from the generated catalogue plus ``extra`` (e.g. selfguard.TITLES)."""
    titles = {}
    try:
        data = json.loads(Path(path).read_text())
        titles = {key: value['title'] for key, value in data.get('titles', {}).items()
                  if isinstance(value, dict) and isinstance(value.get('title'), str)}
    except (OSError, ValueError, AttributeError):
        pass
    titles.update(extra or {})
    return titles


def readable(check_id):
    """Fallback title derived from an id: 'network.odd_thing' -> 'Odd thing (network)'."""
    if not isinstance(check_id, str) or not check_id:
        return 'Security finding'
    family, _, name = check_id.rpartition('.')
    text = re.sub(r'[_-]+', ' ', name).strip().capitalize() or 'Security finding'
    return f'{text} ({family.replace("_", " ")})' if family else text


def finding_title(event, catalogue):
    """Most specific first: rule reason, then the highest-severity signal's catalogued title."""
    if event.get('rule_reason') in REASON_TITLES:
        return REASON_TITLES[event['rule_reason']]
    signals = [s for s in event.get('signals') or [] if isinstance(s, dict) and isinstance(s.get('id'), str)]
    signals.sort(key=lambda s: -SEVERITY_ORDER.index(s['severity']) if s.get('severity') in SEVERITY_ORDER else 0)
    for signal in signals:
        if signal['id'] in catalogue:
            return catalogue[signal['id']]
    return readable(signals[0]['id']) if signals else 'Security finding'


def explanation(event):
    """One sentence from recorded fields only; never claims a call was stopped or that it ran."""
    verdict = event.get('verdict')
    consultation, outcome = event.get('judge_consultation'), event.get('judge_outcome')
    judge = {'allow': 'the judge allowed it', 'block': 'the judge would block it',
             'error': 'the judge could not decide'}.get(outcome) or (
        'the judge was not consulted' if consultation == 'not_consulted' else 'the judge’s view is unknown')
    if verdict == 'blocked':
        return f'Scored block-level; monitoring only observes, so nothing was stopped; {judge}.'
    if verdict == 'flagged':
        return f'Would be blocked under enforcement; recorded only; {judge}.'
    if verdict == 'suspicious':
        return f'Recorded with a warning, not stopped; {judge}.'
    return 'Recorded without a verdict.'


def coverage(status):
    """(state, reason): the existing route rules (service._route), mapped to four plain states.

    Only the active route's components can degrade coverage; with no known route, the service's
    own reason is used rather than guessing which component matters."""
    observation = status.get('observation') or {}
    state, provider = observation.get('state'), observation.get('provider')
    if state == 'observing':
        return 'watching', None
    if state == 'not_covered':
        return 'not_watching', observation.get('detail')
    if state == 'degraded':
        other = {'safeagents-glm': 'proxy_local', 'safeagents-local': 'proxy_glm'}.get(provider)
        if other is None:
            return 'partly_watching', observation.get('detail')
        down = [c for c in status.get('components') or [] if c.get('healthy') is False and c.get('id') != other]
        if down:
            return 'partly_watching', f"{down[0].get('label', 'A component')}: {down[0].get('detail', 'unavailable')}"
        return 'partly_watching', observation.get('detail')
    return 'unknown', observation.get('detail') or 'Coverage could not be confirmed.'


def evidence_state(path, enabled_here, now=None):
    """Evidence layer from what was recorded, not from a flag alone: 'ok' when the evidence file was
    written within EVIDENCE_FRESH_S; 'unknown' when enabled here or a stale file exists; else 'off'."""
    now = time.time() if now is None else now
    try:
        age = now - os.stat(path).st_mtime
    except OSError:
        age = None
    if age is not None and age <= EVIDENCE_FRESH_S:
        return {'state': 'ok', 'detail': f'Evidence file written {max(0, int(age // 60))} min ago.'}
    if age is not None:
        return {'state': 'unknown', 'detail': f'Evidence file last written {int(age // 3600)} h ago.'}
    if enabled_here:
        return {'state': 'unknown', 'detail': 'Enabled in this process; no evidence recorded yet.'}
    return {'state': 'off', 'detail': 'No evidence recorded.'}


def layers(status, evidence):
    monitoring, judge = status.get('monitoring') or {}, status.get('judge') or {}
    model = (judge.get('model') or {}).get('label')
    guard_state = {'verified': 'ok', 'degraded': 'warn'}.get(monitoring.get('state'), 'unknown')
    evidence = evidence or {'state': 'unknown', 'detail': 'Not checked.'}
    return [
        {'id': 'guard', 'label': 'Guard · SafeAgents', 'state': guard_state, 'detail': monitoring.get('detail')},
        {'id': 'judge', 'label': f'Judge · {model}' if model else 'Judge',
         'state': 'ok' if judge.get('state') == 'available' else 'unknown', 'detail': judge.get('detail')},
        {'id': 'evidence', 'label': 'Evidence', 'state': evidence['state'], 'detail': evidence['detail']},
        {'id': 'enforcement', 'label': 'Enforcement', 'state': 'off',
         'detail': (status.get('enforcement') or {}).get('detail') or 'Observation only; no live blocking.'},
    ]


def _calls(events, now):
    """Hermes lifecycle tool calls keyed by (session, turn, tool_call_id): local models reuse ids such as
    'call_0', so the id alone could merge distinct calls. Rows dated in the future are skipped."""
    calls = {}
    for event in events:
        stamp = event.get('time')
        if event.get('source') != 'hermes' or not isinstance(stamp, (int, float)) or stamp > now + FUTURE_SKEW_S:
            continue
        key = (event.get('session_id'), event.get('turn_id'), event.get('tool_call_id') or event.get('id'))
        first = min(stamp, calls[key]['first']) if key in calls else stamp
        if key not in calls or stamp >= calls[key]['time']:
            calls[key] = {'time': stamp, 'tool': event.get('tool'), 'status': event.get('status'),
                          'session_id': event.get('session_id'), 'turn_id': event.get('turn_id'),
                          'tool_call_id': event.get('tool_call_id')}
        calls[key]['first'] = first
    return calls


def _findings(events, now):
    return [e for e in events if e.get('source') == 'safeagents' and e.get('origin') != 'verification'
            and isinstance(e.get('time'), (int, float)) and e['time'] <= now + FUTURE_SKEW_S]


def match_findings(calls, findings, previews):
    """{finding id: call key} for findings that pin to exactly one Hermes call and vice versa.

    Same tool, the call dispatched within the window after the journal record, and BOTH previews known
    and equal (tool and time alone could pin a proxy-only finding on an innocent call). Anything
    ambiguous stays unmatched (unassociated), never guessed."""
    candidates = {}
    for finding in findings:
        if finding.get('verdict') not in TAGS or not finding.get('tool'):
            continue
        target = finding.get('target')
        if not target:
            continue
        keys = [key for key, call in calls.items()
                if call['tool'] == finding['tool']
                and finding['time'] - MATCH_BEFORE_S <= call['first'] <= finding['time'] + MATCH_AFTER_S
                and previews.get(call.get('tool_call_id')) == target]
        if len(keys) == 1:
            candidates[finding['id']] = keys[0]
    taken = {}
    for fid, key in candidates.items():
        taken.setdefault(key, []).append(fid)
    return {fid: key for fid, key in candidates.items() if len(taken[key]) == 1}


def today(events, now, sources):
    """Counts since local midnight (server time zone; offset included) and a rolling 24-hour series.

    ``calls`` is None without a native record file; finding counts are None without a journal."""
    # Naive local wall clock: correct across DST changes (a fixed-offset replace would be off by 1 h).
    midnight = datetime.fromtimestamp(now).replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
    calls = list(_calls(events, now).values())
    findings = _findings(events, now)
    hourly, finding_hours = [0] * 24, [False] * 24
    for call in calls:
        hours_ago = max(0, int((now - call['time']) // 3600))  # allowed clock skew counts as now
        if hours_ago < 24:
            hourly[23 - hours_ago] += 1
    for event in findings:
        hours_ago = max(0, int((now - event['time']) // 3600))
        if hours_ago < 24 and event.get('verdict') in TAGS:
            finding_hours[23 - hours_ago] = True
    native, journal = sources.get('native', True), sources.get('journal', True)
    return {
        'since': midnight, 'tz_offset_s': time.localtime(midnight).tm_gmtoff,
        'calls': sum(c['time'] >= midnight for c in calls) if native else None,
        # WARN + FLAG + BLOCK verdicts (scores, not outcomes) and the block-level subset.
        'findings': sum(e['time'] >= midnight and e.get('verdict') in TAGS for e in findings) if journal else None,
        'block_level': sum(e['time'] >= midnight and e.get('verdict') == 'blocked' for e in findings)
        if journal else None,
        'rolling_24h': {'hourly_calls': hourly if native else None,
                        'hours_with_findings': finding_hours if journal else None},
        # Every SafeAgents verdict since midnight (same records as findings and block_level, so the
        # headline block-level count always equals verdicts.blocked). Reviewed = their sum.
        'verdicts': {name: sum(e['time'] >= midnight and e.get('verdict') == name for e in findings)
                     for name in ('passed', 'suspicious', 'flagged', 'blocked')} if journal else None,
    }


def needs_you(attention, catalogue, matched=None, targets=None, matches=None):
    """Open findings (unlabelled or conflicting, as service._attention counts them). The count is None
    when review records are unhealthy; ``complete`` says whether ``items`` is the full list."""
    attention = attention or {}
    healthy = attention.get('healthy') is True
    items = []
    for event in attention.get('events') or []:
        if event.get('human_label') is not None and not event.get('review_conflict'):
            continue
        items.append({'id': event.get('id'), 'title': finding_title(event, catalogue),
                      'tag': TAGS.get(event.get('verdict'), 'FINDING'), 'tool': event.get('tool'),
                      'time': event.get('time'), 'explanation': explanation(event),
                      'session_id': event.get('session_id'), 'follow_up': event.get('follow_up') is True,
                      'conflict': event.get('review_conflict') is True,
                      'target': (targets or {}).get(event.get('id')),
                      # Where it matched (line, highlight, note), when known: see service._matches.
                      'match': (matches or {}).get(event.get('id'))})
        call = (matched or {}).get(event.get('id'))
        if call:  # pinned to one Hermes call: say where it happened
            items[-1].update(session_id=call['session_id'], session_title=call.get('session_title'), matched=True)
        if len(items) >= NEEDS_YOU_LIMIT:
            break
    count = attention.get('needs_review') if healthy else None
    return {'count': count, 'complete': healthy and count == len(items),
            'scope': attention.get('scope'), 'items': items}


def activity(events, session_id, now, context=None, marks=None):
    """This session's tool calls grouped by turn, newest turn first; previews, the request that started
    each turn and pinned findings come from ``context`` and ``marks`` when available."""
    if not session_id:
        return {'session_id': None, 'calls': 0, 'turns': []}
    context, marks = context or {}, marks or {}
    previews, requests = context.get('previews') or {}, context.get('requests') or []
    turns = {}
    for key, call in _calls(events, now).items():
        if call['session_id'] != session_id:
            continue
        turn = turns.setdefault(call['turn_id'] or 'unknown', {'turn_id': call['turn_id'], 'calls': []})
        turn['calls'].append({'time': call['time'], 'tool': call['tool'], 'status': call['status'],
                              'target': previews.get(call.get('tool_call_id')), 'finding': marks.get(key)})
    ordered = []
    for turn in turns.values():
        turn['calls'].sort(key=lambda c: c['time'])
        turn['started'] = turn['calls'][0]['time']
        turn['count'] = len(turn['calls'])
        # The latest typed request at or before the turn's first call (1 s clock slack).
        turn['request'] = next((text for stamp, text in reversed(requests) if stamp <= turn['started'] + 1), None)
        ordered.append(turn)
    ordered.sort(key=lambda t: t['started'], reverse=True)
    return {'session_id': session_id, 'calls': sum(t['count'] for t in ordered), 'turns': ordered[:TURN_LIMIT]}


def sessions_today(calls, matched, titles, now, findings_by_id):
    """Sessions with Hermes tool calls since local midnight, most recent first, with pinned findings."""
    midnight = datetime.fromtimestamp(now).replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
    sessions, sequence = {}, {}
    # Amber blocks only for findings still open (unlabelled or in conflict), like the count beside them.
    pinned = {key for fid, key in matched.items() if findings_by_id.get(fid)
              and (findings_by_id[fid].get('human_label') is None or findings_by_id[fid].get('review_conflict'))}
    for key, call in calls.items():
        if call['time'] < midnight or not call['session_id']:
            continue
        mark = 'finding' if key in pinned else 'error' if call.get('status') in ('error', 'blocked') else 'call'
        sequence.setdefault(call['session_id'], []).append((call['first'], mark))
        entry = sessions.setdefault(call['session_id'], {'session_id': call['session_id'], 'title': titles.get(call['session_id']),
                                                        'calls': 0, 'findings': 0, 'last': call['time']})
        entry['calls'] += 1
        entry['last'] = max(entry['last'], call['time'])
    for fid, key in matched.items():
        call, finding = calls[key], findings_by_id.get(fid)
        if call['session_id'] in sessions and finding and (finding.get('human_label') is None or finding.get('review_conflict')):
            sessions[call['session_id']]['findings'] += 1
    for sid, entry in sessions.items():
        entry['strip'] = [mark for _, mark in sorted(sequence.get(sid, []))[-STRIP_CALLS:]]
    ordered = sorted(sessions.values(), key=lambda s: s['last'], reverse=True)
    return ordered[:SESSIONS_LIMIT]


def build(status, events, session_id=None, now=None, catalogue=None, evidence=None, sources=None, context=None):
    now = time.time() if now is None else now
    catalogue = catalogue if catalogue is not None else load_catalogue()
    state, reason = coverage(status)
    sources, context = sources or {}, context or {}
    native = events is not None and sources.get('native', True)
    calls = _calls(events, now) if native else {}
    targets = context.get('targets') or {}
    findings = [dict(f, target=targets[f['id']]) if f.get('id') in targets else f
                for f in (_findings(events, now) if events is not None else [])]
    matched = match_findings(calls, findings, context.get('previews') or {}) if calls else {}
    titles = context.get('titles') or {}
    by_id = {f['id']: f for f in findings}
    # Calls carry their session title so a pinned finding can say where it happened.
    pinned = {fid: dict(calls[key], session_title=titles.get(calls[key]['session_id'])) for fid, key in matched.items()}
    marks = {key: {'id': fid, 'tag': TAGS[by_id[fid]['verdict']], 'title': finding_title(by_id[fid], catalogue)}
             for fid, key in matched.items()}
    # events None = records unavailable: counts are unknown, not zero.
    return {'observed_at': now, 'state': state, 'reason': reason,
            'layers': layers(status, evidence),
            'today': today(events, now, sources) if events is not None else None,
            'needs_you': needs_you(status.get('attention'), catalogue, pinned, targets, context.get('matches')),
            # Activity is unknown (None) when events or the native record file are unavailable.
            'activity': activity(events, session_id, now, context, marks) if native else None,
            'sessions_today': sessions_today(calls, matched, titles, now, by_id) if native else None,
            'context': 'on' if context.get('enabled') else 'off'}
