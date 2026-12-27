"""The gate inside Hermes (gate-decisions): ``pre_tool_call`` decides, ``post_approval_response``
records prompt outcomes and mirrors the owner's answers, ``post_tool_call`` checks the executed
arguments and records cron authority.

Never raises. Everything that can block (state, bridge calls, recognition, the decision, consuming a
``once``) runs inside the enforced deadline; the hook thread only waits for it. An internal error
blocks in ``enforce`` and is recorded in ``observe``. Missing ids only remove evidence.
"""
from __future__ import annotations

import collections
import json
import logging
import os
import threading
import time
import uuid
from dataclasses import dataclass
from pathlib import Path

from . import adapters
from . import authority as A
from . import bridge, deadline, drift
from . import classifier as C
from . import decide as D
from . import facts as F
from . import paths, records, state
from .recognize import Context, recognize

LOG = logging.getLogger('hermes-safeagents.gate')
RULE_PREFIX = 'hermes-safeagents:'
PENDING = 256
JUDGED = 1024
SLACK = 0.25          # the hook returns within deadline + 250 ms


@dataclass
class Judged:
    """What one call's decision produced, handed from the worker back to the hook thread."""
    facts: F.Facts
    decision: D.Decision
    situation: D.Situation
    args_digest: str
    mode: str


def configured_mode(root=None) -> str:
    """The mode in the gate's own config (environment variables never change it). ``off`` only when
    the gate was never set up; a store that exists but cannot be read counts as ``enforce``."""
    root = Path(root or state.DEFAULT_ROOT)
    try:
        if not os.path.lexists(root):
            return 'off'
        return state.GateState(root).load().mode
    except Exception:
        return 'enforce'


class Gate:
    def __init__(self, telemetry, collector, store: state.GateState, redact=None):
        self.classifier: C.Adapter | None = None
        self._model_observation = False
        self._redact = redact
        self.collector = collector
        self.store = store
        self.memory = D.BlockMemory()
        self.recorder = records.Recorder(telemetry, redact)
        self._lock = threading.Lock()
        self._pending = collections.OrderedDict()   # rule_key -> prompt context
        self._judged = collections.OrderedDict()    # (session, tool_call_id) -> args digest, cron authority
        self._owner_rows = {}                       # chat -> owner arrival keys seen (limit pause)
        self._private_chats = set()
        self._alerts = ()
        self._drifted = drift.check()
        self.prompting_allowed = drift.prompting_allowed(self._drifted)
        if self._drifted:
            self.recorder.drift(self._drifted, not self.prompting_allowed)
        # Seeded here, at plugin load: the hook thread never loads state or calls into Hermes itself.
        self._hook_timeout = bridge.hook_callback_timeout()
        try:
            snapshot = store.load()
            self._mode, self._budget = snapshot.mode, snapshot.deadline(self._hook_timeout)
        except Exception:
            self._mode, self._budget = 'enforce', state.DEFAULT_DEADLINE

    # --- pre_tool_call -------------------------------------------------------------------------
    def pre_tool_call(self, **kw):
        started = time.perf_counter()
        ids = _ids(kw)
        try:
            budget = self._deadline()
            result = deadline.run(lambda: self._judge(kw, ids, budget, started), budget)
            if result is deadline.LATE or result is deadline.SKIPPED:
                judged = self._unchecked(kw, ids, 'recognition was too slow' if result is deadline.LATE
                                         else 'recognition skipped: earlier checks still running')
            else:
                judged = result
            if judged is None:          # mode off: no directive, no record
                return None
            return self._finish(self._consume(judged, started), ids, started)
        except Exception as exc:
            return self._error(ids, 'pre_tool_call', exc)

    def _deadline(self) -> float:
        """The budget the last worker saw (no state or Hermes access on the hook thread)."""
        return self._budget

    def _judge(self, kw, ids, budget, started) -> Judged | None:
        snapshot = self.store.load()
        self._mode, self._budget = snapshot.mode, snapshot.deadline(self._hook_timeout)
        if snapshot.mode == 'off':
            return None
        self._note_alerts(snapshot.alerts)
        if self._model_observation and snapshot.mode == 'enforce':
            # The observer's ledger includes unqualified model readings. Never use it to enforce.
            return self._unchecked(kw, ids, 'restart Hermes before enforcing after model observation')
        tool, args = kw.get('tool_name'), kw.get('args')
        session, task, call_id, chat = ids['session_id'], ids['task_id'], ids['tool_call_id'], ids['conversation_id']
        rules = snapshot.rules
        ctx = Context(task_id=task, budget=paths.Budget.seconds(max(0.1, budget * 0.7)), rules=rules,
                      chat_read_private=bool(chat) and chat in self._private_chats)
        args_digest = F.digest(args) if isinstance(args, dict) else F.digest(repr(args))
        if not isinstance(tool, str) or not tool:   # gate-decisions: a missing tool name is a gate error
            facts = F.unrecognized('', 'no tool name')
            situation = D.Situation(facts=facts, scope=A.Scope('', '', False), call_digest='', rules={}, grants=[],
                                    evidence={}, fresh=False, can_prompt=False)
            return Judged(facts, D.gate_error(), situation, args_digest, snapshot.mode)
        facts = recognize(tool, args, ctx)
        # Restrictions come from whatever chat evidence exists (they only restrict); grants, once and
        # chat messages need the ids they depend on.
        worker = getattr(self.collector, 'ledger_worker', None)
        capturing = worker is not None or bool(getattr(self.collector, 'capture_messages', False))

        def read_evidence():
            if capturing:
                return self.collector.authority(session, chat, task_id=task, api_request_id=ids['api_request_id'],
                                                owners=snapshot.owners)
            return self._evidence(session, chat)

        evidence = read_evidence()
        expires = started + min(budget, self._budget) - 0.05
        before = F.digest(evidence) if capturing or self.classifier is not None else None
        if worker is not None:
            evidence = worker.resolve(evidence, facts, args, expires, self._redact)
        own_line = bool(self.collector) and self.collector.is_own_line(session, task, chat)
        scope = A.Scope(chat=chat, task_id=task, own_line=own_line)
        grants = [g for g in snapshot.grants if g.get('level') != 'once' or call_id]
        fresh = A.is_fresh(evidence, session, ids['api_request_id'], bridge.pending_owner_input())
        self._note_owner_messages(chat, evidence, snapshot.owners)
        job = bridge.cron_job_id()
        origin = bridge.fork_origin()
        run_kind = 'cron' if job else ('review' if origin and origin != 'unknown' else 'chat')
        can_prompt, why = A.prompt_reach(bridge.prompt_context(), snapshot.owners, not self.prompting_allowed)
        situation = D.Situation(facts=facts, scope=scope, call_digest=F.effect_digest(facts, args), rules=rules,
                                grants=grants, evidence=evidence, fresh=fresh, can_prompt=can_prompt,
                                prompt_blocker=why, run_kind=run_kind,
                                cron_record=A.cron_authority(snapshot.cron, job) if job else None)
        decision = D.decide(situation, self.memory)
        # Run inference only at the existing unavailable fallback.
        assessment = None
        if self.classifier is not None and decision.fallback == 'model-unavailable' and run_kind == 'chat':
            assessment = C.evaluate(self.classifier, situation, args, snapshot.owners, expires, self._redact)
        if assessment is not None or worker is not None:
            current = read_evidence()
            # A queued steer can invalidate authorization before the collector sees a new row.
            latest = self.store.load()
            if self._model_observation and latest.mode == 'enforce':
                self._mode = latest.mode
                return self._unchecked(kw, ids, 'restart Hermes before enforcing after model observation')
            if (latest != snapshot or F.digest(kw.get('args')) != args_digest
                    or F.digest(current) != before):
                decision = D.gate_error()
                if assessment is not None:
                    decision.assessment = C.Assessment(C.Failure('changed'), assessment.elapsed_ms,
                                                       assessment.configuration)
            else:
                situation.fresh = fresh and A.is_fresh(current, session, ids['api_request_id'],
                                                       bridge.pending_owner_input())
                situation.assessment = assessment
                decision = D.decide(situation, self.memory)
        return Judged(facts, decision, situation, args_digest, snapshot.mode)

    def _consume(self, judged: Judged, started: float) -> Judged:
        """Use up the once a decision rests on, on the hook thread after the worker returned (a late
        worker can then never burn it), within what is left of the deadline. Observe changes no
        permissions. Not consumed in time, or used by someone else first: decided again without it."""
        if judged.mode != 'enforce':
            return judged
        # A RUN resting on a once runs only once that very grant was consumed; another matching once
        # found on re-deciding must be consumed in turn.
        while judged.decision.once is not None:
            once = judged.decision.once
            left = self._budget + SLACK - (time.perf_counter() - started) - 0.05
            used = deadline.run(lambda grant=once.get('id'): self.store.consume_once(grant), left) \
                if left > 0.05 else None
            if used is True:
                return judged
            grants = judged.situation.grants
            if used is False:      # someone else used it: try the others
                judged.situation.grants = [g for g in grants if g.get('id') != once.get('id')]
            else:                  # no time left, or the store stalled: no once authorizes this call
                judged.situation.grants = [g for g in grants if g.get('level') != 'once']
            judged.decision = D.decide(judged.situation, self.memory)
        return judged

    def _unchecked(self, kw, ids, reason) -> Judged | None:
        """Incomplete checks must never offer a prompt that could bypass a prohibition."""
        if self._mode == 'off':
            return None
        facts = F.unrecognized(str(kw.get('tool_name') or ''), reason)
        situation = D.Situation(facts=facts, scope=A.Scope(ids['conversation_id'], ids['task_id'], False),
                                call_digest='', rules={}, grants=[], evidence={}, fresh=False, can_prompt=False)
        decision = D.gate_error()
        decision.reason = reason
        return Judged(facts, decision, situation, '', self._mode)

    def _evidence(self, session, chat) -> dict:
        if self.collector is None or not (session or chat):
            return {}
        return self.collector.authority(session, chat or None)

    def _finish(self, judged: Judged, ids, started):
        decision, situation = judged.decision, judged.situation
        if judged.mode == 'enforce':    # in observe nothing was blocked or run on the gate's say
            D.settle(decision, situation, self.memory)
        if decision.outcome == D.RUN and any(e.operation == 'file.read_private' for e in judged.facts.effects) \
                and ids['conversation_id']:
            self._private_chats.add(ids['conversation_id'])
        directive = None
        if judged.mode == 'enforce':
            if decision.outcome == D.BLOCK:
                directive = {'action': 'block', 'message': decision.message}
            elif decision.outcome == D.PROMPT:
                rule_key = f'{RULE_PREFIX}{uuid.uuid4()}'
                with self._lock:
                    self._pending[rule_key] = {'chat': ids['conversation_id'], 'facts': judged.facts,
                                               'scope': situation.scope, 'limit': decision.limit,
                                               'kind': decision.kind, 'fallback': decision.fallback,
                                               'ids': dict(ids), 'args': judged.args_digest}
                    while len(self._pending) > PENDING:
                        self._pending.popitem(last=False)
                directive = {'action': 'approve', 'message': decision.message, 'rule_key': rule_key}
        self._remember_judged(ids, judged, decision)
        self.recorder.decision(ids, judged.facts, decision, judged.args_digest,
                               (time.perf_counter() - started) * 1000, directive['action'] if directive else '',
                               mode=judged.mode)
        return directive

    def _remember_judged(self, ids, judged, decision):
        if not ids['tool_call_id']:
            return
        cron = None
        if judged.mode == 'enforce' and decision.outcome == D.RUN and \
                judged.facts.details.get('cron_action') in ('create', 'add', 'update', 'edit'):
            cron = self._cron_authority(judged.facts, ids, 'covered')
        with self._lock:
            self._judged[(ids['session_id'], ids['tool_call_id'])] = (judged.args_digest, cron)
            while len(self._judged) > JUDGED:
                self._judged.popitem(last=False)

    def _error(self, ids, where, exc):
        LOG.warning('Gate error in %s (%s)', where, type(exc).__name__)
        enforce = self._mode == 'enforce'   # seeded at load (unreadable state seeds enforce)
        directive = {'action': 'block', 'message': D.MESSAGES[D.GATE_ERROR]} if enforce else None
        try:
            self.recorder.error(ids, where, exc, 'block' if directive else '')
        except Exception:
            pass
        return directive

    # --- bookkeeping ---------------------------------------------------------------------------
    def _note_alerts(self, alerts):
        alerts = tuple(alerts or ())
        if alerts and alerts != self._alerts:
            self.recorder.tamper(alerts)
        self._alerts = alerts

    def _note_owner_messages(self, chat, evidence, owners):
        if not chat:
            return
        keys = {arrival.get('row_key') for arrival in A.owner_messages(evidence, owners)}
        with self._lock:
            seen = self._owner_rows.setdefault(chat, set())
            new = keys - seen
            seen |= keys
        if new:
            self.memory.count(chat, 'owner_message')

    def _cron_authority(self, facts, ids, source):
        return {'chat': ids['conversation_id'] or None, 'source': source, 'definition': facts.details.get('cron_definition'),
                'effects': [effect.key() for effect in facts.effects], 'recorded': time.time()}

    # --- post_approval_response ----------------------------------------------------------------
    def post_approval_response(self, **kw):
        try:
            key = str(kw.get('pattern_key') or '')
            if not key.startswith('plugin_rule:' + RULE_PREFIX):
                return None
            rule_key = key[len('plugin_rule:'):]
            with self._lock:
                prompt = self._pending.pop(rule_key, None)
            choice = _choice(kw.get('choice'))
            if prompt is None:
                self.recorder.prompt_outcome(rule_key, choice, {}, False, 'unknown prompt')
                return None
            D.answered(self.memory, prompt['chat'], prompt['facts'], choice, prompt['limit'])
            if choice in ('once', 'session', 'always') and prompt['chat'] and \
                    any(e.operation == 'file.read_private' for e in prompt['facts'].effects):
                self._private_chats.add(prompt['chat'])   # Hermes runs it: the chat has read private data
            mirrored = self._mirror(prompt, choice)
            self.recorder.prompt_outcome(rule_key, choice, prompt['ids'], prompt['limit'], mirrored)
        except Exception as exc:
            self._error({}, 'post_approval_response', exc)
        return None

    def _mirror(self, prompt, choice) -> str:
        """Session and always answers become gate grants where a standing grant is allowed; ask-kind
        prompts and once-only operations count as once (Hermes runs the call; nothing is stored)."""
        facts, scope = prompt['facts'], prompt['scope']
        cron = facts.details.get('cron_action') in ('create', 'add', 'update', 'edit')
        if cron and choice in ('once', 'session', 'always'):
            with self._lock:
                key = (prompt['ids']['session_id'], prompt['ids']['tool_call_id'])
                digest = self._judged.get(key, (prompt['args'], None))[0]
                self._judged[key] = (digest, self._cron_authority(facts, prompt['ids'], f'prompt:{choice}'))
        # Ask rules, the always-ask list, ask-first restrictions and the limit prompt are asked each time.
        asked_each_time = prompt['kind'] in ('ask', 'limit') or prompt.get('fallback') == 'restriction-pending'
        if choice not in ('session', 'always') or asked_each_time or not A.allows_standing_grant(facts):
            return 'once'
        effects = facts.consequential_effects
        if choice == 'session':
            if not (scope.known and scope.own_line):
                return 'once'
            for effect in effects:
                self.store.add_grant(A.session_grant(scope, effect, state.new_grant_id(), time.time(), facts))
            return 'session'
        for effect in effects:
            self.store.add_always_rule(A.always_rule(effect, facts))
        return 'always'

    # --- post_tool_call ------------------------------------------------------------------------
    def post_tool_call(self, **kw):
        try:
            ids = _ids(kw)
            if not ids['tool_call_id']:
                return None
            with self._lock:
                judged = self._judged.pop((ids['session_id'], ids['tool_call_id']), None)
            if judged is None:
                return None
            digest, cron = judged
            args = kw.get('args')
            executed = F.digest(args) if isinstance(args, dict) else F.digest(repr(args))
            mismatched = bool(digest) and executed != digest
            if mismatched:
                self.recorder.mismatch(ids, digest, executed, bridge.pre_tool_call_plugins())
            # Authority is recorded only for the job definition the owner's answer was about, and only
            # when the job was really created or changed.
            if cron is not None and not mismatched:
                job = _job_id(kw.get('result'))
                if job:
                    self.store.set_cron_authority(job, cron)
        except Exception as exc:
            self._error({}, 'post_tool_call', exc)
        return None


# Exactly Hermes's aliases (approval/gate.py _CHOICE_ALIASES); Hermes refuses any other string.
CHOICE_ALIASES = {'approve': 'once', 'approved': 'once', 'allow': 'once'}


def _choice(value) -> str:
    choice = str(value or '').strip().lower()[:40]
    return CHOICE_ALIASES.get(choice, choice)


def _ids(kw) -> dict:
    return {name: _text_id(kw.get(name)) for name in ('session_id', 'task_id', 'tool_call_id', 'conversation_id',
                                                     'api_request_id', 'turn_id')}


def _text_id(value) -> str:
    return value[:200] if isinstance(value, str) else ''


def _job_id(result, top: bool = True) -> str:
    """The job id from cronjob_manage's result (JSON text or a dict); '' when absent or when the result
    reports a failure."""
    if isinstance(result, str):
        try:
            result = json.loads(result)
        except ValueError:
            return ''
    if isinstance(result, dict):
        # Hermes reports {"success": true, "job_id": ...} for a created or changed job; anything else
        # (success false, an error body, another shape) records no authority.
        if top and (result.get('success') is not True or result.get('error')):
            return ''
        for key in ('job_id', 'id'):
            if isinstance(result.get(key), (str, int)) and str(result[key]):
                return str(result[key])[:200]
        job = result.get('job')
        if isinstance(job, dict):
            return _job_id(job, top=False)
    return ''


def _attach_model(gate, snapshot):
    """Pin one accepted classifier route for observe_model or enforce_model.

    Owner messages are captured in memory on the collector and passed directly to the single
    classifier (like DeepSeek/Guardian/Claude Code), without a separate restriction LLM worker.
    """
    observing = snapshot.mode == 'observe' and snapshot.config.get('observe_model') is True
    enforcing = snapshot.mode == 'enforce' and snapshot.config.get('enforce_model') is True
    if ((not observing and not enforcing) or snapshot.alerts
            or gate._redact is None or gate.collector is None):
        return
    store = gate.store
    pid = os.getpid()

    def permitted():
        if os.getpid() != pid:
            return False
        current = store.load()
        return not current.alerts and current.config == snapshot.config

    try:
        model = adapters.configured(snapshot, permitted=permitted)
    except ValueError:
        LOG.warning('Gate classifier disabled: invalid inference, evidence or reviewer settings')
        return
    gate.collector.capture_messages = True
    gate.classifier = model
    gate._model_observation = observing


def register(ctx, telemetry, collector, redact=None, root=None):
    """Register the gate's hooks for the configured mode; ``off`` registers nothing."""
    store = state.GateState(root or state.DEFAULT_ROOT, floor=True)
    try:
        snapshot = store.load()
    except Exception:
        if not os.path.lexists(store.root):
            return None
        snapshot = state._defaults(['store unreadable at registration'], tight=True)
    if snapshot.mode == 'off':
        return None
    gate = Gate(telemetry, collector, store, redact)

    def guarded(method):
        def hook(**kwargs):
            try:
                return method(**kwargs)
            except BaseException as exc:
                if isinstance(exc, (KeyboardInterrupt, SystemExit)):
                    raise
                return gate._error({}, method.__name__, exc)
        return hook
    ctx.register_hook('pre_tool_call', guarded(gate.pre_tool_call))
    ctx.register_hook('post_tool_call', guarded(gate.post_tool_call))
    ctx.register_hook('post_approval_response', guarded(gate.post_approval_response))
    _attach_model(gate, snapshot)
    return gate
