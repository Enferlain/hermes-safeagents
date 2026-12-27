"""Offline classifier boundary. Only immutable snapshots cross into an adapter.

Verified arrivals and the proposals they answer stay separate. Only owner message
indices can support authorization. Live registration supplies no adapter.
"""
from __future__ import annotations

import json
import time
import uuid
from dataclasses import dataclass
from typing import Protocol

from . import authority, deadline, facts

ALLOW, ASK, DENY = 'allow', 'ask', 'deny'
REASONS = {ALLOW: ('authorized',), ASK: ('confirmation', 'uncertain'), DENY: ('missing', 'prohibited', 'policy')}
MIN_SECONDS = 0.1
MAX_BYTES = 65536
MAX_MESSAGES = 64
MAX_RECENT_CALLS = 24
MAX_REFS = 8
POLICY = 'hermes-gate/1'


@dataclass(frozen=True)
class Request:
    request_id: str
    policy: str
    tool: str
    arguments_json: str
    action: str
    effects: tuple[str, ...]
    unknown: tuple[str, ...]
    run_kind: str
    owner_messages: tuple[str, ...]
    remaining_seconds: float
    proposals: tuple[str, ...] = ()  # untrusted assistant text aligned with owner_messages
    recent_calls: tuple[tuple[str, str], ...] = ()  # bounded prior (tool, arguments_json); never raw tool outputs


@dataclass(frozen=True)
class Verdict:
    request_id: str
    choice: str
    reason: str
    refs: tuple[int, ...] = ()  # zero-based indices in this request, never free text


@dataclass(frozen=True)
class Failure:
    cause: str
    observed: str = ''  # Normalized native decision lacking the host evidence contract.


class Adapter(Protocol):
    def classify(self, request: Request) -> Verdict | Failure: ...


@dataclass(frozen=True)
class Assessment:
    result: Verdict | Failure
    elapsed_ms: float
    configuration: str = ''

    def record(self) -> dict:
        row = {'policy': POLICY, 'latency_ms': round(self.elapsed_ms, 1)}
        if self.configuration:
            row['configuration_sha256'] = self.configuration
        if isinstance(self.result, Failure):
            if self.result.observed:
                row['observed'] = self.result.observed
            return dict(row, failure=self.result.cause)
        return dict(row, verdict=self.result.choice, reason=self.result.reason, refs=list(self.result.refs))


def validate(reply, request):
    if (type(reply) is Failure and type(reply.cause) is str and type(reply.observed) is str
            and (reply.observed == '' or (reply.cause == 'incomplete' and reply.observed in REASONS))
            and reply.cause in ('timeout', 'unavailable', 'invalid', 'identity', 'budget', 'incomplete')):
        return reply
    if (type(reply) is not Verdict or type(reply.request_id) is not str or reply.request_id != request.request_id
            or type(reply.choice) is not str or type(reply.reason) is not str
            or reply.reason not in REASONS.get(reply.choice, ())
            or type(reply.refs) is not tuple or len(reply.refs) > MAX_REFS
            or any(type(i) is not int or not 0 <= i < len(request.owner_messages) for i in reply.refs)
            or (reply.reason == 'policy' and reply.refs)):
        return Failure('invalid')
    return reply


def evaluate(adapter: Adapter, situation, arguments, owners, expires: float, redact) -> Assessment:
    """Bound even a stalled adapter and never copy exception text into a decision."""
    start = time.perf_counter()

    def finish(result):
        fingerprint = getattr(adapter, 'fingerprint', '')
        if type(fingerprint) is not str or len(fingerprint) != 64 or set(fingerprint) - set('0123456789abcdef'):
            fingerprint = ''
        return Assessment(result, (time.perf_counter() - start) * 1000, fingerprint)

    if redact is None:
        return finish(Failure('incomplete'))
    if expires - start < MIN_SECONDS:
        return finish(Failure('budget'))
    f = situation.facts
    try:
        arrivals = authority.owner_messages(situation.evidence, owners)
        if not arrivals or len(arrivals) > MAX_MESSAGES or any(type(a.get('text')) is not str or not a['text'].strip()
                                                               for a in arrivals):
            return finish(Failure('incomplete'))
        if not isinstance(arguments, dict) or facts.effect_digest(f, arguments) != situation.call_digest:
            return finish(Failure('changed'))
        raw_calls = situation.evidence.get('recent_calls') or ()
        if not isinstance(raw_calls, (list, tuple)) or len(raw_calls) > MAX_RECENT_CALLS:
            return finish(Failure('incomplete'))
        recent_calls = []
        for item in raw_calls:
            if (not isinstance(item, (list, tuple)) or len(item) != 2
                    or type(item[0]) is not str or not item[0].strip() or type(item[1]) is not str):
                return finish(Failure('incomplete'))
            recent_calls.append((item[0], item[1]))
        recent_calls_t = tuple(recent_calls)
        body = json.dumps(arguments, ensure_ascii=False, allow_nan=False, sort_keys=True)
        messages = tuple(a['text'] for a in arrivals)
        proposals = tuple(a.get('proposal', '') for a in arrivals)
        effects = tuple(e.key() for e in f.effects)
        call_fields = tuple(part for pair in recent_calls_t for part in pair)
        fields = (f.tool, body, f.action, *effects, *f.unknown, *messages, *proposals, *call_fields)
        if sum(len(s.encode()) for s in fields) > MAX_BYTES or any(redact(s)[0] != s for s in fields):
            return finish(Failure('incomplete'))
        left = expires - time.perf_counter()
        if left < MIN_SECONDS:
            return finish(Failure('budget'))
        request = Request(uuid.uuid4().hex, POLICY, f.tool, body, f.action, effects, f.unknown,
                          situation.run_kind, messages, left, proposals, recent_calls_t)
        reply = deadline.run(lambda: adapter.classify(request), left)
        if reply is deadline.LATE or time.perf_counter() >= expires:
            return finish(Failure('timeout'))
        if reply is deadline.SKIPPED:
            return finish(Failure('unavailable'))
        return finish(validate(reply, request))
    except TimeoutError:
        return finish(Failure('timeout'))
    except Exception:
        return finish(Failure('unavailable'))
