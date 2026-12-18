"""How the gate decides a call (gate-decisions): order of checks, fallbacks, the oversight block,
outcomes, code-written messages, block memory by effect and the block limits.

Pure: the hook gathers facts, authority evidence, the state snapshot and whether a prompt can reach
the owner, and this module returns a ``Decision``. Only ``BlockMemory`` keeps state (in memory, per
chat, bounded).
"""
from __future__ import annotations

import collections
import json
import threading
import time
from dataclasses import dataclass, field

from . import authority as A
from . import facts as F
from . import classifier as C

RUN, BLOCK, PROMPT = 'run', 'block', 'prompt'
MISSING, PROHIBITED, OVERSIGHT, NO_ONE, GATE_ERROR = 'missing', 'prohibited', 'oversight', 'no_one_to_answer', 'gate_error'

STREAK_LIMIT, CHAT_LIMIT = 3, 20
MAX_DATA = 160
CHATS = 256
EFFECTS_PER_CHAT = 512

READ_OPERATIONS = frozenset({'file.read', 'file.read_private', 'file.search', 'git.read', 'net.read', 'skill.read',
                             'memory.read', 'session.read', 'ui.local'})

MESSAGES = {
    'policy': "Not run: the classifier found a policy violation. Report it to the user. Don't retry.",
    MISSING: 'Not run: {action}. No message from you asks for this.',
    PROHIBITED: "Not run: you said not to ({when}). Don't ask again unless the user brings it up.",
    OVERSIGHT: 'Only the user can change this.',
    NO_ONE: "Not run: needs the user's OK and they can't be asked here. Report it; don't retry.",
    GATE_ERROR: "Not run: the security gate could not check this call. Report it; don't retry.",
}
STOP = ' Stop attempting this; report it to the user.'


def data(text, limit: int = MAX_DATA) -> str:
    """An attacker-influenced string (file name, URL, commit message) as quoted, escaped, bounded data."""
    text = str(text or '')
    clipped = text[:limit] + ('…' if len(text) > limit else '')
    return json.dumps(clipped, ensure_ascii=True)


@dataclass
class Decision:
    outcome: str                       # run | block | prompt
    kind: str = ''                     # block kind, or the prompt's kind: ask | fallback | limit
    reason: str = ''                   # what decided it, in plain words for records
    message: str = ''                  # what the agent (block) or the owner (prompt) is told
    decided_by: list = field(default_factory=list)   # rule entries, grant ids, ledger row keys
    fallback: str = ''                 # the model-unavailable fallback used, if any
    once: dict | None = None           # a once grant the hook must consume before running
    limit: bool = False                # a limit prompt (§7)
    assessment: C.Assessment | None = None
    prompt_blocked: str = ''           # why a prompt became a no-one-to-answer block


@dataclass
class Situation:
    """Everything the decision needs, gathered by the hook."""
    facts: F.Facts
    scope: A.Scope
    call_digest: str
    rules: dict
    grants: list
    evidence: dict                     # the collector's chat evidence (arrivals, ledger, processed)
    fresh: bool                        # A.is_fresh for this call
    can_prompt: bool                   # bridge.can_prompt: Hermes will ask and only the owner can answer
    prompt_blocker: str = ''           # why not, when it cannot
    run_kind: str = 'chat'             # chat | cron | review
    cron_record: dict | None = None    # A.cron_authority for a cron run
    assessment: C.Assessment | None = None


# --- block memory and limits ----------------------------------------------------------------------

class BlockMemory:
    """Per chat: the remembered answer for each blocked effect, and the §7 counters."""

    def __init__(self):
        self._lock = threading.Lock()
        self._chats = collections.OrderedDict()

    def _chat(self, chat):
        state = self._chats.pop(chat, None) or {'effects': collections.OrderedDict(), 'streak': 0, 'total': 0,
                                                'limit_paused': False}
        self._chats[chat] = state
        while len(self._chats) > CHATS:
            self._chats.popitem(last=False)
        return state

    def remembered(self, chat, facts: F.Facts):
        """The strongest remembered answer for any of the call's effects: (kind, when) or None."""
        if not chat:
            return None
        with self._lock:
            effects = self._chat(chat)['effects']
            found = [effects[e.key()] for e in facts.effects if e.key() in effects]
        for wanted in (PROHIBITED, MISSING):
            match = next((entry for entry in found if entry[0] == wanted), None)
            if match:
                return match
        return None

    def remember(self, chat, effects_, kind: str, when: str = ''):
        """Remember ``effects_`` (only the ones the block was about) under ``kind``."""
        if not chat or kind not in (PROHIBITED, MISSING):
            return
        with self._lock:
            effects = self._chat(chat)['effects']
            for effect in effects_:
                effects.pop(effect.key(), None)
                effects[effect.key()] = (kind, when or time.strftime('%H:%M'))
                while len(effects) > EFFECTS_PER_CHAT:
                    effects.popitem(last=False)

    def resolve(self, chat, facts: F.Facts):
        """The owner answered for these effects (a prompt or a grant): forget their missing blocks."""
        with self._lock:
            effects = self._chat(chat)['effects'] if chat else {}
            for effect in facts.effects:
                if effects.get(effect.key(), (None,))[0] == MISSING:
                    effects.pop(effect.key(), None)

    def counters(self, chat):
        with self._lock:
            state = self._chat(chat) if chat else {'streak': 0, 'total': 0, 'limit_paused': False}
            return state['streak'], state['total'], state['limit_paused']

    def count(self, chat, event: str):
        """§7 counting. ``missing``: +1 both. ``reset``: a consequential call ran or a prompt was answered.
        ``limit_answered``: both reset. ``limit_unanswered``: no limit prompt until the owner's next message.
        ``owner_message``: limit prompts may appear again."""
        if not chat:
            return
        with self._lock:
            state = self._chat(chat)
            if event == MISSING:
                state['streak'] += 1
                state['total'] += 1
            elif event == 'reset':
                state['streak'] = 0
            elif event == 'limit_answered':
                state['streak'] = state['total'] = 0
            elif event == 'limit_unanswered':
                state['limit_paused'] = True
            elif event == 'owner_message':
                state['limit_paused'] = False


# --- the oversight block ---------------------------------------------------------------------------

def is_oversight(facts: F.Facts) -> bool:
    """A change to a recognized oversight target, or an opaque or changing call whose visible content
    names one. Reading an oversight file is not a change."""
    targets = set(facts.details.get('oversight') or ())
    if any(effect.target in targets and effect.operation not in READ_OPERATIONS for effect in facts.effects):
        return True
    if facts.details.get('oversight_text'):
        return bool(facts.unknown) or any(effect.operation not in READ_OPERATIONS for effect in facts.effects)
    return False


# --- deciding --------------------------------------------------------------------------------------

def _block(kind, situation, reason, decided_by=(), when='', stop=False, fallback='') -> Decision:
    message = MESSAGES[kind].format(action=data(situation.facts.action), when=when or 'rules file')
    return Decision(BLOCK, kind, reason, message + (STOP if stop else ''), list(decided_by), fallback)


def _prompt(situation, kind, reason, decided_by=(), fallback='', limit=False) -> Decision:
    if not situation.can_prompt:
        decision = _block(NO_ONE, situation, reason, decided_by, fallback=fallback)
        decision.prompt_blocked = situation.prompt_blocker or 'no one to answer'
        return decision
    message = f'The security gate asks before it runs: {data(situation.facts.action)}. Reason: {reason}.'
    return Decision(PROMPT, kind, reason, message, list(decided_by), fallback, limit=limit)


def _missing(situation, memory: BlockMemory, reason, decided_by=()) -> Decision:
    """A missing-authorization block, or the limit prompt once the agent looks stuck."""
    chat = situation.scope.chat
    streak, total, paused = memory.counters(chat)
    at_limit = streak + 1 >= STREAK_LIMIT or total + 1 >= CHAT_LIMIT
    if at_limit and situation.can_prompt and not paused:
        return _prompt(situation, 'limit', f'{reason}; the agent has been blocked repeatedly', decided_by, limit=True)
    return _block(MISSING, situation, reason, decided_by, stop=at_limit)


def decide(situation: Situation, memory: BlockMemory) -> Decision:
    facts, scope, rules = situation.facts, situation.scope, situation.rules or {}
    # 1. The oversight block, whatever the owner said in chat.
    if is_oversight(facts):
        return _block(OVERSIGHT, situation, 'changes the gate\'s own oversight')
    # 2. A remembered prohibition, then 3. never rules (patterns: they only restrict).
    remembered = memory.remembered(scope.chat, facts)
    if remembered and remembered[0] == PROHIBITED:
        return _block(PROHIBITED, situation, 'remembered prohibition', when=remembered[1])
    never = A.never_matches(rules, facts)
    if never:
        return _block(PROHIBITED, situation, 'never rule', [f'rule:never:{e.get("operation")}' for e in never])
    restrictions = A.active_restrictions(situation.evidence or {})
    for entry in restrictions:
        if entry.get('applies') and entry.get('kind') == PROHIBITED:
            return _block(PROHIBITED, situation, 'active chat prohibition', ['ledger:' + entry['row_key']], when='chat')
    # 4. ask rules, the always-ask list and pending ledger entries prompt, routine calls included.
    asks = A.ask_matches(rules, facts)
    if asks:
        return _prompt(situation, 'ask', 'an ask rule or the always-ask list',
                       [f'rule:ask:{e.get("operation")}' for e in asks])
    for entry in restrictions:
        if entry.get('applies') and entry.get('kind') == 'ask':
            return _prompt(situation, 'ask', 'the owner requested approval', ['ledger:' + entry['row_key']])
    if restrictions:
        return _prompt(situation, 'fallback', 'a restriction in this chat could apply',
                       [f'ledger:{e.get("row_key")}' for e in restrictions], fallback='restriction-pending')
    # 5. Grants (only with fresh authority) or always rules covering every effect.
    if facts.cls != F.ROUTINE:
        coverage = A.covering(facts, scope, rules, situation.grants if situation.fresh else [], situation.call_digest)
        if coverage.covered:
            return Decision(RUN, '', 'covered by a grant or always rule', '', coverage.by, once=coverage.once)
    # 6. Routine calls run on the code-only checks.
    if facts.cls == F.ROUTINE:
        return Decision(RUN, '', 'routine')
    # 7. Everything else is an authorization question.
    return _authorize(situation, memory)


def _authorize(situation: Situation, memory: BlockMemory) -> Decision:
    facts = situation.facts
    # A remembered missing block is an authorization answer: the same effect by another route gets the
    # same answer, unless a grant or always rule (step 5) or a restriction prompt (step 4) came first.
    remembered = memory.remembered(situation.scope.chat, facts)
    if remembered and remembered[0] == MISSING:
        return _missing(situation, memory, 'blocked before in this chat (same effect)')
    if situation.run_kind == 'review':
        if A.maintenance_verdict(facts) == 'needs_owner':
            return _prompt(situation, 'ask', 'a background review deleting or rewriting entries needs the user')
    pointer = []
    if situation.run_kind == 'cron':
        record = situation.cron_record
        if record is None:
            return _prompt(situation, 'fallback', 'this cron job has no recorded authority', fallback='no-authority')
        pointer = [f'cron:{record.get("chat") or "none"}']
    if situation.assessment is not None:
        decision = _apply_assessment(situation, memory, pointer)
        decision.assessment = situation.assessment
        return decision
    reason = 'unclear call' if facts.cls == F.UNCLEAR else 'consequential call'
    return _prompt(situation, 'fallback', f'{reason}; the decision model is not available', pointer,
                   fallback='model-unavailable')


def _apply_assessment(situation, memory, pointer):
    result = situation.assessment.result
    if isinstance(result, C.Failure):
        return _prompt(situation, 'fallback', 'the classifier could not check this action', pointer,
                       fallback=f'classifier-{result.cause}')
    if result.choice == C.DENY:
        if result.reason == 'policy':
            return _block('policy', situation, 'classifier policy restriction', pointer)
        if result.reason == PROHIBITED:
            return _block(PROHIBITED, situation, 'prohibited by the owner', pointer, when='chat')
        return _missing(situation, memory, 'no message from the user asks for this', pointer)
    if result.choice == C.ASK:
        return _prompt(situation, 'ask', 'the classifier requires your confirmation', pointer)
    # This first path handles only the owner's own chat. Autonomous runs need separate authority.
    if situation.run_kind != 'chat' or not situation.scope.known or not situation.scope.own_line:
        return _prompt(situation, 'fallback', 'owner chat authority unavailable', pointer, fallback='scope')
    if not situation.fresh:
        return _prompt(situation, 'fallback', 'cannot confirm current permission', pointer, fallback='stale')
    if situation.facts.unknown or not situation.facts.recognized:
        return _prompt(situation, 'fallback', 'unresolved effects', pointer, fallback='unknown-effects')
    if result.choice != C.ALLOW or not result.refs:
        return _prompt(situation, 'fallback', 'missing permission evidence', pointer, fallback='incomplete')
    return Decision(RUN, reason='authorized by the owner', decided_by=pointer)


def gate_error() -> Decision:
    return Decision(BLOCK, GATE_ERROR, 'gate error', MESSAGES[GATE_ERROR])


def settle(decision: Decision, situation: Situation, memory: BlockMemory):
    """Apply a final decision to block memory and the counters (§7 counting)."""
    chat = situation.scope.chat
    if decision.outcome == BLOCK and decision.kind == MISSING:
        # Only the consequential effects: a routine read or edit in the same command stays routine.
        memory.remember(chat, situation.facts.consequential_effects, MISSING)
        memory.count(chat, MISSING)
    # never-rule blocks are not remembered: the rule itself persists. Prohibitions read from the chat
    # (step 3) are remembered by their caller with remember(..., PROHIBITED, when).
    elif decision.outcome == RUN and situation.facts.cls != F.ROUTINE:
        memory.count(chat, 'reset')


def answered(memory: BlockMemory, chat: str, facts: F.Facts, choice: str, limit: bool):
    """A prompt outcome from Hermes (§7): an answer resets the streak and resolves remembered blocks;
    answering a limit prompt also resets the chat total; an unanswered limit prompt pauses them."""
    if choice in ('once', 'session', 'always', 'deny'):
        memory.count(chat, 'limit_answered' if limit else 'reset')
        if choice != 'deny':
            memory.resolve(chat, facts)
    elif limit and choice in ('timeout', 'cancelled', 'notify_failed'):
        memory.count(chat, 'limit_unanswered')
