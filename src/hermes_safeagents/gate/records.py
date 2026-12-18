"""The gate's owner-only records (gate-decisions, Decision records): decisions, errors, argument
mismatches, drift, tamper alerts and prompt outcomes, written through the telemetry writer (the hook
only enqueues). Text is redacted and bounded; other routine calls are only counted.
"""
from __future__ import annotations

import json
import threading
import time

from . import facts as F

SCHEMA = 'hermes-safeagents.gate/1'
MAX_TEXT = 300
MAX_EFFECTS = 32
COUNT_EVERY = 500           # routine calls between count rows
COUNT_SECONDS = 300.0


def _identity(text):
    return text, 0


class Recorder:
    def __init__(self, telemetry, redact=None, mode=''):
        self.telemetry = telemetry
        self.redact = redact or _identity
        self.mode = mode
        self._lock = threading.Lock()
        self._routine = 0
        self._routine_since = time.time()

    # --- helpers ---------------------------------------------------------------------------------
    def _text(self, value, limit=MAX_TEXT):
        # Bounded before redaction (the hook thread pays for it); the margin keeps a secret that
        # straddles the cut from surviving as a fragment the patterns no longer match.
        text, _count = self.redact(str(value or '')[:limit * 4])
        return text[:limit] + ('…' if len(text) > limit else '')

    def _emit(self, record_type, **fields):
        row = {'schema': SCHEMA, 'type': record_type, 'time': time.time(), 'mode': self.mode}
        row.update(fields)
        try:
            json.dumps(row, allow_nan=False)
        except (TypeError, ValueError):
            row = {'schema': SCHEMA, 'type': record_type, 'time': row['time'], 'mode': self.mode,
                   'error': 'record not serializable'}
        try:
            self.telemetry.append_gate(row)
        except Exception:
            pass   # a record must never fail the hook

    def _facts(self, facts: F.Facts) -> dict:
        return {'tool': self._text(facts.tool, 80), 'class': facts.cls, 'state': facts.state,
                'effects': [[effect.operation, self._text(effect.target, 200)] for effect in facts.effects[:MAX_EFFECTS]],
                'effects_truncated': len(facts.effects) > MAX_EFFECTS,
                'unknown': [self._text(reason, 120) for reason in facts.unknown[:8]],
                'signals': [self._text(signal, 80) for signal in facts.signals[:8]]}

    # --- records ---------------------------------------------------------------------------------
    def decision(self, ids: dict, facts: F.Facts, decision, args_digest: str, latency_ms: float, directive: str = '',
                 mode: str = ''):
        """One record per consequential call, per routine call a restriction prompted or blocked, else a count."""
        if facts.cls == F.ROUTINE and decision.outcome == 'run':
            self._count_routine()
            return
        self._emit('decision', mode=mode or self.mode, **{k: self._text(v, 120) for k, v in ids.items()},
                   action=self._text(facts.action),
                   args_sha256=args_digest, facts=self._facts(facts), outcome=decision.outcome, kind=decision.kind,
                   reason=self._text(decision.reason), decided_by=[self._text(d, 120) for d in decision.decided_by[:16]],
                   fallback=decision.fallback, prompt_blocked=self._text(decision.prompt_blocked),
                   limit=decision.limit, directive=directive, latency_ms=round(latency_ms, 1),
                   **({'classifier': decision.assessment.record()} if decision.assessment else {}))

    def _count_routine(self):
        with self._lock:
            self._routine += 1
            due = self._routine >= COUNT_EVERY or time.time() - self._routine_since >= COUNT_SECONDS
            if not due:
                return
            count, since = self._routine, self._routine_since
            self._routine, self._routine_since = 0, time.time()
        self._emit('routine_count', count=count, since=since)

    def flush_counts(self):
        with self._lock:
            count, since = self._routine, self._routine_since
            self._routine, self._routine_since = 0, time.time()
        if count:
            self._emit('routine_count', count=count, since=since)

    def error(self, ids: dict, where: str, exc: BaseException, directive: str = ''):
        """The exception type only: messages can carry arguments."""
        self._emit('error', **{k: self._text(v, 120) for k, v in ids.items()}, where=where,
                   error=type(exc).__name__, directive=directive)

    def mismatch(self, ids: dict, judged: str, executed: str, plugins):
        self._emit('mismatch', **{k: self._text(v, 120) for k, v in ids.items()}, judged_sha256=judged,
                   executed_sha256=executed, pre_tool_call_plugins=sorted(self._text(p, 80) for p in plugins)[:32])

    def drift(self, files, prompting_off: bool):
        self._emit('drift', files=sorted(str(f) for f in files)[:64], prompting_off=prompting_off)

    def tamper(self, alerts):
        self._emit('tamper', alerts=[self._text(alert, 200) for alert in alerts][:16])

    def prompt_outcome(self, rule_key: str, choice: str, ids: dict, limit: bool, mirrored: str = ''):
        self._emit('prompt_outcome', rule_key=self._text(rule_key, 80), choice=self._text(choice, 40),
                   **{k: self._text(v, 120) for k, v in ids.items()}, limit=limit, mirrored=mirrored)
