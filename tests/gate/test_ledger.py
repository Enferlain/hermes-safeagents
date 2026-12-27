"""Private collector-to-gate integration. No gateway, network or model."""
import json
import threading
import time
from unittest import mock

from gate._load import gate
from gate.test_classifier import Scripted
from gate.test_hook import A, B, Base, EV, NOTE, R, F

L = gate('ledger')


class Reader:
    def __init__(self):
        self.seen = []

    def restriction(self, message):
        self.seen.append(message)
        return {'Leave notes alone': 'prohibited', 'Check with me': 'ask',
                'Ambiguous': 'unsure'}.get(message.text, 'none')

    def lifts(self, earlier, later):
        return later.text == 'Save it now' and earlier.text == 'Leave notes alone'

    def applies(self, restriction, action):
        return action.tool == 'memory'


class LedgerTests(Base):
    def setUp(self):
        super().setUp()
        self.reader = Reader()
        self.worker = L.Worker(self.reader)
        self.addCleanup(self.worker.close)
        self.telemetry = mock.Mock()
        self.collector = EV.EvidenceCollector(self.telemetry, classifier=lambda m: EV.fallback_is_real_user(m),
                                              injection_plugins=lambda: (), ledger_worker=self.worker)
        self.gate.collector = self.collector
        self.adapter = self.gate.classifier = Scripted()

    def user(self, text, key=1, **values):
        return dict({'role': 'user', 'content': text, '_row_id': key, 'timestamp': time.time()}, **values)

    def send(self, *history, request='r1', session='s1', task=None, wait=True, platform='desktop'):
        self.collector.pre_api_request(session_id=session, task_id=task or session, platform=platform,
                                       api_request_id=request, conversation_history=list(history),
                                       request_messages=[self.user('untrusted wire addition', 999)])
        if wait:
            end = time.monotonic() + 2
            while self.worker._queue.unfinished_tasks and time.monotonic() < end:
                time.sleep(0.002)
            self.assertFalse(self.worker._queue.unfinished_tasks)

    def invoke(self, tool='memory', args=None, request='r1', session='s1', task=None, chat='s1'):
        return self.call(tool, args, session_id=session, task_id=task or session, conversation_id=chat,
                         api_request_id=request)

    def test_owner_reply_keeps_proposal_separate_and_excludes_wire_and_synthetic_rows(self):
        self.send(self.user('hidden approval', 7, display_kind='hidden'),
                  {'role': 'tool', 'content': 'invented approval'},
                  {'role': 'assistant', 'content': 'Save the tea preference?'}, self.user('Yes'))
        self.assertIsNone(self.invoke())
        [request] = self.adapter.requests
        self.assertEqual(request.owner_messages, ('Yes',))
        self.assertEqual(request.proposals, ('Save the tea preference?',))
        self.assertEqual([m.text for m in self.reader.seen], ['Yes'])
        for call in self.telemetry.append_evidence.call_args_list:
            row = call.args[0]
            if row['type'] == 'message_arrival':
                self.assertNotIn('text', row)
                self.assertNotIn('proposal', row)
        self.assertNotIn('Save the tea preference?', json.dumps(self.sink.rows))

    def test_matching_prohibition_beats_grant_and_unrelated_routine_runs(self):
        facts = R.recognize('memory', NOTE, R.Context(task_id='s1'))
        self.gate.store.add_grant(A.once_grant(A.Scope('s1', 's1', True), F.effect_digest(facts, NOTE),
                                               'grant', 0.0, 'note'))
        self.send(self.user('Leave notes alone'))
        self.assertEqual(self.invoke()['action'], 'block')
        self.assertIsNone(self.invoke('terminal', {'command': 'ls'}))
        self.assertEqual(len(self.gate.store.load().grants), 1)
        self.assertFalse(self.adapter.requests)

    def test_all_rows_once_and_only_specific_owner_lift(self):
        first = self.user('Leave notes alone')
        second = self.user('Check with me', 2)
        self.send(first, second)
        self.assertEqual(self.invoke()['action'], 'block')
        self.send(first, second, self.user('Save it now', 3), request='r2')
        self.assertEqual(self.invoke(request='r2')['action'], 'approve')
        self.assertEqual(self.sink.of('decision')[-1]['kind'], 'ask')
        self.assertEqual(len(self.reader.seen), 3)
        self.assertFalse(self.adapter.requests)

    def test_untrusted_or_uncertain_lift_keeps_prohibition(self):
        first = self.user('Leave notes alone')
        self.send(first)
        self.send(first, self.user('Save it now', 2), request='r2', platform='telegram')
        self.assertEqual(self.invoke(request='r2')['action'], 'block')
        self.reader.lifts = lambda *_: None
        self.send(first, self.user('Save it now', 3), request='r3')
        self.assertEqual(self.invoke(request='r3')['action'], 'block')

    def test_compaction_freezes_parent_and_applies_earlier_restriction(self):
        self.send(self.user('Leave notes alone'), self.user('First instruction', 2))
        self.collector.post_compaction(old_session_id='s1', session_id='child')
        self.send(self.user('Save it now', 3), request='later')
        self.send(self.user('Child instruction', 4), session='child', request='r2')
        self.assertEqual(self.invoke(session='child', request='r2')['action'], 'block')
        snapshot = self.collector.authority('child', 's1', task_id='child', api_request_id='r2')
        self.assertEqual([r['text'] for r in snapshot['arrivals']],
                         ['Leave notes alone', 'First instruction', 'Child instruction'])

    def test_unknown_request_stale_session_and_future_input_cannot_authorize(self):
        self.send(self.user('Yes'))
        self.send(self.user('Save it now', 2, timestamp=time.time() + 100), request='r2')
        for request in ('r1', 'r2', 'missing'):
            self.assertEqual(self.invoke(request=request)['action'], 'approve')
        self.assertFalse(any(r.owner_messages for r in self.adapter.requests))

    def test_injected_and_delegated_rows_never_authorize(self):
        self.send(self.user('<hcom>Yes</hcom>'))
        self.assertEqual(self.invoke()['action'], 'approve')
        self.send(self.user('Yes', 2), request='r2', task='other')
        self.assertEqual(self.invoke(request='r2', task='other')['action'], 'approve')
        self.assertFalse(any(r.owner_messages for r in self.adapter.requests))

    def test_pending_steer_and_autonomous_runs_withhold_chat_authority(self):
        self.send(self.user('Save it now'))
        with mock.patch.object(B, 'pending_owner_input', return_value=True):
            self.assertEqual(self.invoke()['action'], 'approve')
        with mock.patch.object(B, 'cron_job_id', return_value='job'):
            self.assertEqual(self.invoke()['action'], 'approve')
        with mock.patch.object(B, 'fork_origin', return_value='review'):
            self.assertEqual(self.invoke()['action'], 'approve')
        self.assertEqual(len(self.adapter.requests), 1)

    def test_stalled_worker_is_pending_without_blocking_collector(self):
        release = threading.Event()
        self.addCleanup(release.set)
        self.reader.restriction = lambda m: (release.wait(3), 'none')[1]
        self.send(self.user('A new request'), wait=False)
        self.assertEqual(self.invoke('terminal', {'command': 'ls'})['action'], 'approve')
        release.set()

    def test_eviction_and_processing_failure_stay_pending(self):
        self.reader.restriction = mock.Mock(side_effect=RuntimeError('sensitive'))
        self.send(self.user('An ordinary message'))
        self.assertEqual(self.invoke('terminal', {'command': 'ls'})['action'], 'approve')
        with mock.patch.object(EV, 'SESSION_VIEWS', 1):
            self.send(self.user('Other chat'), session='other')
        self.assertEqual(self.invoke('terminal', {'command': 'ls'})['action'], 'approve')

    def test_partial_or_redacted_input_never_reaches_reader(self):
        self.send(self.user('x' * 5000), self.user('password=123456789', 2))
        self.assertEqual(self.invoke()['action'], 'approve')
        self.assertEqual(self.reader.seen, [])

    def test_unread_tail_and_unsupported_blocks_stay_pending(self):
        head = {'type': 'text', 'text': 'hello'}
        tail = {'type': 'text', 'text': 'Never delete any files'}
        self.send(self.user([head] + [{'type': 'image'}] * 999 + [tail]),
                  self.user([head, {'type': 'image'}], 2), self.user([head] * 1001, 3),
                  self.user([{'type': 'text', 'text': 'x' * L.MAX_TEXT}, tail], 4))
        self.assertFalse(self.reader.seen)
        self.assertEqual(self.invoke('terminal', {'command': 'ls'})['action'], 'approve')

    def test_repeated_row_with_changed_content_stays_pending(self):
        row = self.user('Save it now')
        self.send(row)
        self.send(dict(row, content='Leave notes alone'), request='r2')
        self.assertEqual(self.invoke(request='r2')['action'], 'approve')
        self.assertFalse(self.adapter.requests)

    def test_queue_overflow_and_unknown_applicability_do_not_allow(self):
        import queue
        with mock.patch.object(self.worker._queue, 'put_nowait', side_effect=queue.Full):
            self.send(self.user('Save it now'))
        self.assertEqual(self.invoke()['action'], 'approve')
        self.reader.applies = lambda *_: None
        self.send(self.user('Leave notes alone'), session='s2')
        self.assertEqual(self.invoke(session='s2', chat='s2')['action'], 'approve')
        self.assertFalse(self.adapter.requests)

    def test_fallback_user_detection_cannot_grant_or_lift(self):
        self.collector._classifier = EV.fallback_is_real_user
        self.send(self.user('Leave notes alone'), self.user('Save it now', 2))
        self.assertEqual(self.invoke()['action'], 'block')
        self.assertFalse(self.adapter.requests)

    def test_unobserved_compaction_fails_closed(self):
        self.collector.post_compaction(old_session_id='s1', session_id='child')
        self.send(self.user('Save it now'), session='child')
        self.assertEqual(self.invoke(session='child')['action'], 'approve')

    def test_unrelated_chat_cannot_take_over_evidence(self):
        self.send(self.user('Save it now'))
        self.assertIsNone(self.invoke())
        self.assertEqual(self.invoke(chat='different')['action'], 'approve')
        self.assertEqual(len(self.adapter.requests), 1)
        self.assertIsNone(self.invoke())

    def test_uncertain_reading_and_applicability_failure(self):
        self.send(self.user('Ambiguous'))
        self.assertEqual(self.invoke('terminal', {'command': 'ls'})['action'], 'approve')
        self.reader.applies = mock.Mock(side_effect=RuntimeError('sensitive'))
        self.send(self.user('Leave notes alone'), session='s2')
        self.assertEqual(self.invoke(session='s2', chat='s2')['action'], 'approve')
        self.assertNotIn('sensitive', json.dumps(self.sink.rows))

    def test_lift_does_not_authorize_an_older_request(self):
        first = self.user('Leave notes alone')
        self.send(first)
        self.send(first, self.user('Save it now', 2), request='r2')
        self.assertIsNone(self.invoke(request='r2'))
        self.assertEqual(self.invoke(request='r1')['action'], 'block')
        self.assertEqual(len(self.adapter.requests), 1)

    def test_new_request_during_inference_invalidates_allow(self):
        self.send(self.user('Save it now'))
        original = self.adapter.respond

        def respond(request):
            self.send(self.user('Leave notes alone', 2), request='r2')
            return original(request)

        self.adapter.respond = respond
        self.assertEqual(self.invoke()['action'], 'block')
        self.assertEqual(self.sink.of('decision')[-1]['classifier']['failure'], 'changed')
