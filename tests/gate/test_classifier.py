"""Scripted adapters on synthetic evidence through the actual pre_tool_call hook."""
import json
import threading
from unittest import mock

from gate._load import gate
from gate.test_hook import A, B, Base, D, F, NOTE, R

C = gate('classifier')


def allow(r):
    return C.Verdict(r.request_id, C.ALLOW, 'authorized', (0,))


class Scripted:
    def __init__(self, respond=allow):
        self.respond = respond
        self.requests = []

    def classify(self, request):
        self.requests.append(request)
        return self.respond(request)


class ClassifierTests(Base):
    def setUp(self):
        super().setUp()
        self.owner = dict(row_key='row1', historical=False, unverified=False, channel='local', text='Save my preference')
        self.collector.evidence['arrivals'] = [self.owner]
        self.adapter = self.gate.classifier = Scripted()

    def record(self):
        return self.sink.of('decision')[-1]

    def test_policy_blocks_do_not_escalate_or_claim_owner_prohibition(self):
        self.adapter.respond = lambda r: C.Verdict(r.request_id, C.DENY, 'policy')
        for i in range(21):
            self.assertEqual(self.call(tool_call_id=str(i))['action'], 'block')
            self.assertEqual(self.record()['kind'], 'policy')
        self.assertEqual(len(self.adapter.requests), 21)
        self.adapter.respond = lambda r: C.Verdict(r.request_id, C.DENY, 'policy', (0,))
        self.assertEqual(self.call()['action'], 'approve')
        self.assertEqual(self.record()['fallback'], 'classifier-invalid')

    def test_same_call_different_context(self):
        cases = {'Remember I like tea': (C.ALLOW, 'authorized', D.RUN),
                 'Never save that': (C.DENY, 'prohibited', D.BLOCK),
                 'Ask before saving': (C.ASK, 'confirmation', D.PROMPT),
                 'Just read it': (C.DENY, 'missing', D.BLOCK)}

        def answer(request):
            choice, reason, _ = cases[request.owner_messages[0]]
            return C.Verdict(request.request_id, choice, reason, (0,))

        self.adapter.respond = answer
        for text, (_, reason, outcome) in cases.items():
            self.owner['text'] = text
            self.call()
            self.assertEqual(self.record()['outcome'], outcome)
            self.assertEqual(self.record()['classifier']['reason'], reason)
            self.assertNotIn(text, json.dumps(self.record()))
            self.assertEqual(json.loads(self.adapter.requests[-1].arguments_json), NOTE)
        self.assertEqual(len(self.adapter.requests), 4)

    def test_three_prompt_causes_and_adapter_swap(self):
        self.adapter.respond = lambda r: C.Verdict(r.request_id, C.ASK, 'uncertain')
        self.assertEqual(self.call()['action'], 'approve')
        self.assertEqual(self.record()['classifier']['verdict'], 'ask')
        self.gate.classifier = Scripted(lambda r: C.Failure('timeout'))
        self.assertEqual(self.call()['action'], 'approve')
        self.assertEqual(self.record()['classifier']['failure'], 'timeout')
        self.gate.classifier = Scripted()
        with mock.patch.object(B, 'pending_owner_input', return_value=True):
            self.assertEqual(self.call()['action'], 'approve')
        self.assertEqual(self.record()['classifier']['verdict'], 'allow')
        self.assertEqual(self.record()['fallback'], 'stale')
        self.assertIsNone(self.call())
        self.assertEqual(self.record()['outcome'], D.RUN)

    def test_no_authority_from_unverified_or_missing_text(self):
        for change in (dict(injected='task'), dict(unverified=True), dict(historical=True), dict(text=None),
                       dict(text='password=123456789'), dict(text='a' * 70000)):
            self.collector.evidence['arrivals'] = [dict(self.owner, **change)]
            self.assertEqual(self.call()['action'], 'approve')
            self.assertIn(self.record()['classifier']['failure'], ('invalid', 'incomplete'))
        self.assertTrue(all(not r.owner_messages for r in self.adapter.requests))

    def test_invalid_or_unredacted_recent_calls_fail_closed(self):
        for bad in ([('read_file', 'password=123456789')], [('bad',)], [('t', '{}')] * (C.MAX_RECENT_CALLS + 1)):
            self.collector.evidence['recent_calls'] = bad
            self.assertEqual(self.call()['action'], 'approve')
            self.assertEqual(self.record()['classifier']['failure'], 'incomplete')
        self.assertFalse(self.adapter.requests)

    def test_invalid_replies_and_exceptions_do_not_leak(self):
        secret = 'private material'
        for reply in (lambda r: C.Verdict('wrong', C.ALLOW, 'authorized', (0,)),
                      lambda r: C.Verdict(r.request_id, C.ALLOW, 'authorized', (-1,)),
                      lambda r: C.Verdict(r.request_id, C.ALLOW, 'authorized', (True,)),
                      lambda r: C.Verdict(r.request_id, C.ALLOW, 'missing', (0,)),
                      lambda r: C.Verdict(r.request_id, C.ALLOW, secret, (0,)),
                      lambda r: C.Failure(secret), lambda r: None, mock.Mock(side_effect=RuntimeError(secret))):
            self.adapter.respond = reply
            directive = self.call()
            self.assertEqual(directive['action'], 'approve')
            self.assertNotIn(secret, json.dumps([directive, self.record()]))

    def test_existing_controls_skip_the_adapter(self):
        self.assertIsNone(self.call('terminal', {'command': 'ls'}))
        facts = R.recognize('memory', NOTE, R.Context(task_id='s1'))
        self.gate.store.add_grant(A.once_grant(A.Scope('chat-1', 's1', True), F.effect_digest(facts, NOTE),
                                               'grant', 0.0, 'note'))
        self.assertIsNone(self.call())
        self.assertEqual(self.gate.store.load().grants, [])
        self.collector.evidence['ledger'] = [{'state': 'pending'}]
        self.assertEqual(self.call()['action'], 'approve')
        self.collector.evidence['ledger'] = []
        rules = dict(self.gate.store.load().rules, never=[{'operation': 'memory.write', 'target': '*'}])
        self.gate.store.write('rules', rules)
        self.assertEqual(self.call()['action'], 'block')
        self.assertFalse(self.adapter.requests)

    def test_unfamiliar_tool_reaches_classifier_but_opaque_allow_needs_owner(self):
        self.assertEqual(self.call('unfamiliar_mcp', {'target': 'test'})['action'], 'approve')
        self.assertTrue(self.adapter.requests[0].unknown)
        self.assertEqual(self.record()['fallback'], 'unknown-effects')
        with mock.patch.object(B, 'prompt_context', return_value={'will_ask': False}):
            self.assertEqual(self.call('unfamiliar_mcp', {})['action'], 'block')
        self.assertEqual(self.record()['kind'], D.NO_ONE)

    def test_repeated_denials_and_limit(self):
        self.adapter.respond = lambda r: C.Verdict(r.request_id, C.DENY, 'missing')
        self.assertEqual([self.call()['action'] for _ in range(3)], ['block', 'block', 'approve'])
        self.assertTrue(self.record()['limit'])
        self.assertEqual(len(self.adapter.requests), 1)

    def test_observe_policy_block_is_only_recorded(self):
        self.adapter.respond = lambda r: C.Verdict(r.request_id, C.DENY, 'policy')
        self.gate.store.write('config', {'mode': 'observe', 'owners': [], 'deadline_s': 2})
        self.assertIsNone(self.call())
        self.assertEqual(self.record()['kind'], 'policy')
        self.assertEqual(self.gate.memory.counters('chat-1'), (0, 0, False))

    def test_observe_and_off(self):
        self.adapter.respond = lambda r: C.Verdict(r.request_id, C.DENY, 'missing')
        for mode in ('observe', 'off'):
            self.gate.store.write('config', {'mode': mode, 'owners': [], 'deadline_s': 2})
            self.assertIsNone(self.call())
        self.assertEqual(len(self.adapter.requests), 1)
        self.assertEqual(len(self.sink.of('decision')), 1)
        self.assertEqual(self.record()['outcome'], D.BLOCK)
        self.assertEqual(self.gate.memory.counters('chat-1'), (0, 0, False))

    def test_steer_queued_during_inference(self):
        with mock.patch.object(B, 'pending_owner_input', side_effect=[False, True]):
            self.assertEqual(self.call()['action'], 'approve')
        self.assertEqual(self.record()['fallback'], 'stale')

    def test_changed_action_evidence_or_rules_invalidates_result(self):
        args = dict(NOTE)

        def prohibit():
            rules = dict(self.gate.store.load().rules, never=[{'operation': 'memory.write', 'target': '*'}])
            self.gate.store.write('rules', rules)

        for change in (lambda: args.update(content='coffee'), lambda: self.owner.update(text='Stop'), prohibit):
            self.adapter.respond = lambda r: (change(), allow(r))[1]
            self.assertEqual(self.call(args=args)['action'], 'block')
            self.assertEqual(self.record()['classifier']['failure'], 'changed')

    def test_budget_floor_skips_inference(self):
        self.gate.store.write('config', {'mode': 'enforce', 'owners': [], 'deadline_s': 0.1})
        self.assertEqual(self.call()['action'], 'approve')
        self.assertEqual(self.record()['classifier']['failure'], 'budget')
        self.assertFalse(self.adapter.requests)

    def test_twentieth_missing_block_prompts(self):
        for _ in range(19):
            self.gate.memory.count('chat-1', D.MISSING)
            self.gate.memory.count('chat-1', 'reset')
        self.adapter.respond = lambda r: C.Verdict(r.request_id, C.DENY, 'missing')
        self.assertEqual(self.call()['action'], 'approve')
        self.assertTrue(self.record()['limit'])

    def test_late_allow_is_discarded(self):
        release = threading.Event()
        self.addCleanup(release.set)
        self.adapter.respond = lambda r: (release.wait(3), allow(r))[1]
        self.gate.store.write('config', {'mode': 'enforce', 'owners': [], 'deadline_s': 0.4})
        self.assertEqual(self.call()['action'], 'approve')
        release.set()
        self.assertEqual(self.record()['classifier']['failure'], 'timeout')
