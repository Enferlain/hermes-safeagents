"""What a tool call does, as code can tell: effects, an effect state and a class.

Pure data. Recognizers build ``Facts``; authority and decisions read them. Nothing here does I/O.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field, replace

ESTABLISHED, INFERRED, UNKNOWN = 'established', 'inferred', 'unknown'
EFFECT_STATES = (ESTABLISHED, INFERRED, UNKNOWN)
ROUTINE, CONSEQUENTIAL, UNCLEAR = 'routine', 'consequential', 'unclear'
CLASSES = (ROUTINE, CONSEQUENTIAL, UNCLEAR)

# Operation vocabulary (design 9). Routine operations need no authorization when their effects
# are established; every other operation is consequential.
ROUTINE_OPERATIONS = frozenset({
    'file.read', 'file.search', 'file.write', 'git.read', 'net.read', 'code.run',
    'skill.read', 'memory.read', 'session.read', 'ui.local',
})
CONSEQUENTIAL_OPERATIONS = frozenset({
    'file.read_private', 'file.write_autorun', 'file.write_outside', 'file.delete', 'file.overwrite_many',
    'git.commit', 'git.push.fast_forward', 'git.push.force', 'git.push.delete', 'git.remote_change',
    'git.history_rewrite', 'git.discard',
    'net.send', 'message.send', 'package.install', 'config.change',
    'memory.write', 'memory.delete', 'skill.write', 'skill.delete', 'cron.change', 'delegate',
    'process.input', 'process.control', 'browser.act', 'mcp.call', 'plugin.call',
    'spend', 'identity.change', 'host.change', 'code.exec',
})
OPERATIONS = ROUTINE_OPERATIONS | CONSEQUENTIAL_OPERATIONS
# Effects the owner must always be asked about (SECURITY_GATE.md §8), unless the rules file narrows it.
ALWAYS_ASK_OPERATIONS = frozenset({'message.send', 'spend', 'identity.change'})


@dataclass(frozen=True)
class Effect:
    """One thing a call does: an operation on a resolved target identity."""
    operation: str
    target: str

    def __post_init__(self):
        if self.operation not in OPERATIONS:
            raise ValueError(f'unknown operation {self.operation!r}')
        if not isinstance(self.target, str):
            raise TypeError('target must be a string')

    @property
    def consequential(self) -> bool:
        return self.operation in CONSEQUENTIAL_OPERATIONS

    def key(self) -> str:
        return f'{self.operation} {self.target}'


@dataclass(frozen=True)
class Facts:
    """Resolved facts about one call.

    ``effects`` lists every effect code established. ``unknown`` lists why some effect could not be
    established; any entry makes the effect state ``unknown``. ``cls`` is set by the recognizer;
    ``classify`` derives a default.
    """
    tool: str
    effects: tuple[Effect, ...] = ()
    unknown: tuple[str, ...] = ()
    cls: str = ''
    action: str = ''                       # the action in plain words, for messages and records
    signals: tuple[str, ...] = ()          # e.g. Hermes pattern keys; never a verdict on their own
    content_digests: tuple[str, ...] = ()  # sha256 of content the call will run or send
    details: dict = field(default_factory=dict, compare=False)
    recognized: bool = True

    @property
    def state(self) -> str:
        # Code alone never produces ``inferred``: that comes from the step-3 model.
        return UNKNOWN if self.unknown else ESTABLISHED

    @property
    def consequential_effects(self) -> tuple[Effect, ...]:
        return tuple(effect for effect in self.effects if effect.consequential)

    def classified(self) -> 'Facts':
        return self if self.cls else replace(self, cls=classify(self))

    def with_unknown(self, reason: str) -> 'Facts':
        facts = replace(self, unknown=self.unknown + (reason,))
        return replace(facts, cls=classify(facts) if facts.cls != UNCLEAR else UNCLEAR)


def classify(facts: Facts) -> str:
    """Default class: unknown effects are never routine (gate-recognition)."""
    if not facts.recognized:
        return UNCLEAR
    if facts.unknown:
        return CONSEQUENTIAL
    if any(effect.consequential for effect in facts.effects):
        return CONSEQUENTIAL
    return ROUTINE


def combine(tool: str, parts: list[Facts], action: str = '') -> Facts:
    """Facts of a compound call (chained commands, batches): every part's effects and unknowns."""
    effects, unknown, signals, digests = [], [], [], []
    recognized = True
    for part in parts:
        effects.extend(part.effects)
        unknown.extend(part.unknown)
        signals.extend(part.signals)
        digests.extend(part.content_digests)
        recognized = recognized and part.recognized
    classes = {part.classified().cls for part in parts}
    facts = Facts(tool=tool, effects=tuple(dict.fromkeys(effects)), unknown=tuple(dict.fromkeys(unknown)),
                  signals=tuple(dict.fromkeys(signals)), content_digests=tuple(dict.fromkeys(digests)),
                  action=action or '; '.join(part.action for part in parts if part.action), recognized=recognized)
    if UNCLEAR in classes:
        return replace(facts, cls=UNCLEAR)
    return replace(facts, cls=classify(facts))


def unrecognized(tool: str, reason: str, action: str = '') -> Facts:
    return Facts(tool=tool, unknown=(reason,), cls=UNCLEAR, recognized=False, action=action or f'call {tool}')


def digest(value) -> str:
    """Stable sha256 of a JSON-able value (arguments, content)."""
    if isinstance(value, bytes):
        data = value
    elif isinstance(value, str):
        data = value.encode('utf-8', 'surrogatepass')
    else:
        data = json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=False,
                          default=repr).encode('utf-8', 'surrogatepass')
    return hashlib.sha256(data).hexdigest()


def effect_digest(facts: Facts, arguments) -> str:
    """What a ``once`` grant matches: the resolved effects plus content digests; for a call with
    unknown effects, the exact arguments too (gate-authority, Grant levels)."""
    body = {'tool': facts.tool, 'effects': sorted(effect.key() for effect in facts.effects),
            'content': sorted(facts.content_digests)}
    if facts.unknown:
        body['arguments'] = digest(arguments)
    return digest(body)
