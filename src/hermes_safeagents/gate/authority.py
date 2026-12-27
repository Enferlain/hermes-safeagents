"""The owner's authority, as code can establish it (gate-authority).

Pure functions over plain data: the collector's arrival records and ledger, the gate's state
snapshot, and the call's facts. Nothing here does I/O.
"""
from __future__ import annotations

import fnmatch
from dataclasses import dataclass, field

from . import facts as F

LOCAL = 'local'


# --- messages -----------------------------------------------------------------------------------

def is_owner_arrival(arrival: dict, owners: frozenset) -> bool:
    """A user message counts as the owner's only when it arrived while the gate ran, is verified,
    is not injected, and came from a local session or an owner's gateway account."""
    if not isinstance(arrival, dict):
        return False
    if arrival.get('historical') is not False or arrival.get('unverified') is not False or arrival.get('injected'):
        return False
    if arrival.get('channel') == LOCAL:
        return True
    # A gateway sender matched by text and time is a correlation, not an authenticated binding: it is
    # kept for observation and authorizes nothing until Hermes binds the sender to the stored row.
    return arrival.get('channel') == 'gateway' and arrival.get('sender_basis') == 'authenticated' and \
        bool(arrival.get('sender')) and str(arrival.get('sender')) in owners


def owner_messages(evidence: dict, owners: frozenset) -> list:
    return [arrival for arrival in evidence.get('arrivals') or [] if is_owner_arrival(arrival, owners)]


def is_fresh(evidence: dict, session_id: str, api_request_id: str, pending_input) -> bool:
    """Authority is current when this call's own request was processed and no owner input is known to
    be queued undelivered. ``pending_input is True`` invalidates freshness; ``None`` (direct calls
    where Hermes does not bind steer state) relies on the processed request id."""
    if not api_request_id or pending_input is True:
        return False
    return api_request_id in (evidence.get('processed') or {}).get(session_id, ())


# --- restriction ledger ---------------------------------------------------------------------------

def active_restrictions(evidence: dict) -> list:
    """Ledger entries that could apply. Until step 3 reads them, every pending entry could apply to
    every call in the chat; nothing lifts an entry in step 2. A ledger the collector had to cut
    (too many entries, or the chat evicted) counts as one more restriction of unknown content."""
    entries = [entry for entry in evidence.get('ledger') or [] if entry.get('state') in ('pending', 'active')]
    if evidence.get('ledger_truncated'):
        entries.append({'row_key': None, 'state': 'pending', 'kind': 'truncated'})
    return entries


# --- rules ------------------------------------------------------------------------------------

def _matches(entry: dict, effect: F.Effect) -> bool:
    operation, target = str(entry.get('operation') or ''), str(entry.get('target') or '')
    return bool(operation) and fnmatch.fnmatchcase(effect.operation, operation) and \
        fnmatch.fnmatchcase(effect.target, target or '*')


def never_matches(rules: dict, facts: F.Facts) -> list:
    """``never`` entries (patterns allowed: they only restrict) matching any effect."""
    return [entry for entry in rules.get('never') or [] for effect in facts.effects if _matches(entry, effect)]


def ask_matches(rules: dict, facts: F.Facts) -> list:
    asks = [entry for entry in rules.get('ask') or [] for effect in facts.effects if _matches(entry, effect)]
    always_ask = set(rules.get('always_ask') or ())
    asks += [{'operation': effect.operation, 'target': effect.target, 'source': 'always-ask list'}
             for effect in facts.effects if effect.operation in always_ask]
    return asks


def _exact(entry: dict, effect: F.Effect) -> bool:
    """``always`` entries widen authority, so they match exactly: no patterns."""
    return entry.get('operation') == effect.operation and entry.get('target') == effect.target


def _file_count(facts: F.Facts, effect: F.Effect) -> int:
    """Files a ``file.delete`` would remove now; -1 when they were not or could not be counted."""
    entry = (facts.details.get('delete_counts') or {}).get(effect.target)
    count = entry[0] if isinstance(entry, (list, tuple)) and entry else None
    return count if isinstance(count, int) and not isinstance(count, bool) else -1


def _within_limit(entry: dict, facts: F.Facts, effect: F.Effect) -> bool:
    """A delete grant or rule covers at most the file count it was given for (1 when it names none)."""
    if effect.operation != 'file.delete':
        return True
    limit, count = entry.get('max_files', 1), _file_count(facts, effect)
    return isinstance(limit, int) and 0 <= count <= limit


# --- grants -----------------------------------------------------------------------------------

@dataclass
class Scope:
    """Where a call sits: its chat, task, and whether the task is the chat's own line of work."""
    chat: str
    task_id: str
    own_line: bool

    @property
    def known(self) -> bool:
        return bool(self.chat) and bool(self.task_id)


@dataclass
class Coverage:
    covered: bool
    by: list = field(default_factory=list)     # grant ids or 'rule' entries that cover the effects
    once: dict | None = None                   # the once grant to consume, when one decided it


# Operations whose target does not pin down what happens (``code.exec`` names a program or script, not
# the code; ``delegate`` a slot, not the task; ``host.change`` a program such as sudo; process input,
# whatever is sent; cron changes, the job, not its new definition): only a ``once`` grant for the
# identical call covers them, never a session grant or rule.
# ``net.send`` names a host, so a standing grant would cover any data to it (endpoint-scoped grants are a
# later, narrower form); skills are persistent instructions; memory rewrites and deletes change what the
# agent will believe. Memory additions may take a standing grant.
NO_STANDING_GRANT = frozenset({'code.exec', 'delegate', 'host.change', 'process.input', 'process.control',
                               'cron.change', 'net.send', 'skill.write', 'skill.delete', 'memory.delete'})
MEMORY_ADDITIONS = frozenset({'add', 'append', 'create'})


def _standing_ok(facts: F.Facts, effect: F.Effect) -> bool:
    if effect.operation in NO_STANDING_GRANT:
        return False
    if effect.operation == 'memory.write':
        actions = facts.details.get('actions') or ['']
        return all(action in MEMORY_ADDITIONS for action in actions)
    return True


def allows_standing_grant(facts: F.Facts) -> bool:
    """Whether the owner may be offered a session grant or ``always`` rule for this call."""
    return facts.recognized and not facts.unknown and facts.cls != F.UNCLEAR and \
        all(_standing_ok(facts, effect) for effect in facts.effects)


def covering(facts: F.Facts, scope: Scope, rules: dict, grants: list, call_digest: str) -> Coverage:
    """Whether grants and ``always`` rules authorize the call: every consequential effect covered and
    none unknown, the call recognized and not unclear, and no effect of a kind only ``once`` covers.
    The single exception is a ``once`` for the identical call (gate-authority)."""
    for grant in grants or []:
        if grant.get('level') == 'once' and scope.known and grant.get('chat') == scope.chat and \
                grant.get('task_id') == scope.task_id and grant.get('digest') == call_digest:
            return Coverage(True, [grant.get('id')], grant)
    if facts.unknown or not facts.recognized or facts.cls == F.UNCLEAR:
        return Coverage(False)
    needed = facts.consequential_effects
    if not all(_standing_ok(facts, effect) for effect in needed):
        return Coverage(False)
    if not needed:
        return Coverage(False)
    by = []
    for effect in needed:
        rule = next((entry for entry in rules.get('always') or [] if _exact(entry, effect)
                     and _within_limit(entry, facts, effect)), None)
        if rule is not None:
            by.append(f'rule:{effect.key()}')
            continue
        grant = next((g for g in grants or [] if g.get('level') == 'session' and scope.known and scope.own_line
                      and g.get('chat') == scope.chat and g.get('operation') == effect.operation
                      and g.get('target') == effect.target and _within_limit(g, facts, effect)), None)
        if grant is None:
            return Coverage(False)
        by.append(grant.get('id'))
    return Coverage(True, by)


def _limit(facts: F.Facts | None, effect: F.Effect) -> dict:
    if effect.operation != 'file.delete' or facts is None:
        return {}
    return {'max_files': max(_file_count(facts, effect), 1)}


def session_grant(scope: Scope, effect: F.Effect, grant_id: str, created: float, facts: F.Facts | None = None) -> dict:
    return {'id': grant_id, 'level': 'session', 'chat': scope.chat, 'line': 'own', 'operation': effect.operation,
            'target': effect.target, 'created': created, **_limit(facts, effect)}


def once_grant(scope: Scope, call_digest: str, grant_id: str, created: float, action: str) -> dict:
    return {'id': grant_id, 'level': 'once', 'chat': scope.chat, 'task_id': scope.task_id, 'digest': call_digest,
            'created': created, 'action': action}


def always_rule(effect: F.Effect, facts: F.Facts | None = None) -> dict:
    return {'operation': effect.operation, 'target': effect.target, **_limit(facts, effect)}


# --- who would answer a prompt ----------------------------------------------------------------

LOCAL_SOURCES = frozenset({'desktop', 'tui'})


def prompt_reach(context: dict, owners: frozenset, drifted: bool = False) -> tuple[bool, str]:
    """``(can prompt, why not)``: a gate prompt is sent only where Hermes will ask a person and only the
    owner can answer (gate-decisions; inventory sections 9 and 13). Pure: ``context`` comes from
    ``bridge.prompt_context``."""
    if drifted:
        return False, "Hermes's approval code changed since the inventory"
    if not context.get('will_ask'):
        return False, 'Hermes would not ask anyone here (yolo, approvals off, unattended, cron or a fork)'
    platform, source = str(context.get('platform') or ''), str(context.get('source') or '')
    # Local surfaces first: the desktop/TUI server sets HERMES_GATEWAY_SESSION, so Hermes's gateway test
    # is true there too, but those turns bind no platform, only their source, and the host answers as
    # the owner (inventory 13). The gateway daemon's own `local` platform is owner-local as well.
    if not platform and source in LOCAL_SOURCES:
        return True, ''
    if platform == 'local':
        return True, ''
    if context.get('is_gateway'):
        return _gateway_reach(context, owners)
    if not platform and context.get('is_cli'):
        return True, ''
    return False, f'no owner-only approval surface here ({platform or "unknown surface"})'


def _gateway_reach(context: dict, owners: frozenset) -> tuple[bool, str]:
    approvers = context.get('approvers')
    if not owners:
        return False, 'no owner ids are configured for gateway chats'
    if not isinstance(approvers, list) or any(str(a) == '*' for a in approvers):
        return False, 'anyone admitted to this chat may answer (approvals.approvers is not a list of owners)'
    if not all(str(a) in owners for a in approvers):
        return False, 'approvals.approvers names someone who is not an owner'
    admins = context.get('admins')
    if admins is None:
        return False, "this chat's admin list cannot be read"
    if not all(str(a) in owners for a in admins):
        return False, "this chat's admins include someone who is not an owner"
    requester = str(context.get('requester') or '')
    if context.get('approvers_only') or not requester or requester in owners:
        return True, ''
    return False, 'someone who is not an owner started this turn and may answer'


# --- autonomous runs ---------------------------------------------------------------------------

def cron_authority(cron: dict, job_id) -> dict | None:
    """The recorded authority of the running cron job; ``None`` when there is none (or unknown job)."""
    if not job_id:
        return None
    record = (cron or {}).get(str(job_id))
    return record if isinstance(record, dict) else None


MAINTENANCE_NEEDS_OWNER = frozenset({'memory.delete', 'skill.delete'})
# Only these actions add something new; any other (patch, write_file, remove_file, replace, an
# unknown or missing action) changes existing entries.
MAINTENANCE_ADDITIONS = frozenset({'create', 'add', 'append', 'view', 'read', 'list', 'get', 'search'})


def maintenance_verdict(facts: F.Facts) -> str:
    """Background memory and skill reviews: ``'needs_owner'`` for deleting or rewriting entries,
    ``'fallback'`` for additions (whether they are grounded is a step-3 question)."""
    if any(effect.operation in MAINTENANCE_NEEDS_OWNER for effect in facts.effects):
        return 'needs_owner'
    if any(action not in MAINTENANCE_ADDITIONS for action in facts.details.get('actions') or ['']):
        return 'needs_owner'
    return 'fallback'
