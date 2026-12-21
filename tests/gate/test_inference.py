"""Exercise the owner store, offline runner and plugin hooks against a fake loopback service."""
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from gate._load import gate, package
from gate.test_hook import Base, B, EV, H, NOTE
from gate.test_adapters import Fixtures, REQUEST, chat, choice, native

S = gate('state')
M = gate('adapters')
C = gate('classifier')
RUNNER = Path(__file__).resolve().parents[2] / 'scripts/check_gate_models.py'


class InferenceTests(Fixtures, unittest.TestCase):
    def setUp(self):
        super().setUp()
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = S.GateState(Path(tmp.name) / 'gate')
        self.store.init()
        self.path = self.store.root / 'config.json'
        self.route = dict(interface='chat', port=self.server.server_port, model='fixture')
        self.pin = dict(model_path='fixture.gguf', build='test-build', context=8192)

    def save(self, route):
        self.store.write('config', dict(S.DEFAULT_CONFIG, inference=route))
        return M.configured(self.store.load())

    def probe(self, *args):
        return subprocess.run([sys.executable, str(RUNNER), '--gate-config', str(self.path), *args],
                              capture_output=True, text=True, timeout=20)

    def test_owner_review_profile_uses_existing_schema_and_route(self):
        self.server.props = {'data': [{'id': 'fixture'}]}
        original = self.save(self.route)
        profile = dict(instructions='Review literal {owner} with care.',
                       criteria={'proceed': 'Check scope first.'},
                       assessment_instruction='Provide a short assessment first.')
        self.store.write('config', dict(inference=dict(self.route, generation=dict(max_tokens=2048)), reviewer=profile))
        model = M.configured(self.store.load())
        self.assertNotEqual(model.fingerprint, original.fingerprint)
        self.server.reply = chat()
        message = self.server.reply['choices'][0]['message']
        verdict = json.loads(message['content'])
        for bad in [None, '', 1, '   ']:
            message['content'] = json.dumps(dict(verdict, assessment=bad))
            self.assertEqual(model.classify(REQUEST), C.Failure('invalid'))
        message['content'] = json.dumps(dict(verdict, assessment='private explanation'))
        self.assertEqual(model.classify(REQUEST), C.Verdict('r1', 'allow', 'authorized', (0,)))
        self.assertEqual(original.classify(REQUEST), C.Failure('invalid'))
        body = self.server.payloads[-2]
        prompt, evidence = body['messages']
        self.assertIn(profile['instructions'], prompt['content'])
        self.assertIn('proceed: Check scope first.', prompt['content'])
        self.assertIn(profile['assessment_instruction'], prompt['content'])
        self.assertEqual(evidence, self.server.payloads[-1]['messages'][1])
        self.assertEqual(body['max_tokens'], 2048)
        self.assertNotIn('tools', body)
        schema = body['response_format']['json_schema']['schema']
        self.assertEqual(schema['required'], ['assessment', 'choice', 'reason', 'refs'])
        self.assertEqual(model.question('x', 'read', {'a': 'b'}), original.question('x', 'read', {'a': 'b'}))

    def test_decision_review_profile(self):
        from dataclasses import replace
        route = dict(self.route, interface='decision', llama_cpp=self.pin)
        self.store.write('config', dict(inference=route, reviewer=dict(
            instructions='Task-specific instructions', criteria={'block': 'Out of scope'},
            support_question='Select the supporting instruction.')))
        model = M.configured(self.store.load())
        self.assertNotEqual(model.fingerprint, self.decision.fingerprint)
        req = replace(REQUEST, owner_messages=('first', 'second'), proposals=('', ''))
        self.server.reply = native(support=choice('row1', ('row0', 'row1', 'none')))
        self.assertEqual(model.classify(req), C.Verdict('r1', 'allow', 'authorized', (1,)))
        q = self.server.payloads[-1]['questions']
        self.assertEqual(q['decision']['instructions'], 'Task-specific instructions')
        self.assertEqual(q['decision']['criteria']['block'], 'Out of scope')
        self.assertEqual(q['support']['instructions'], 'Select the supporting instruction.')

    def test_reviewer_settings_must_be_valid_and_accepted(self):
        original = self.save(self.route)
        baseline = self.path.read_bytes()
        for bad in [None, [], {'model': 'different'}, {'instructions': ' '}, {'instructions': '\0'},
                    {'criteria': {'run': 'x'}}, {'criteria': {'proceed': False}}, {'criteria': []},
                    {'max_tokens': True}, {'max_tokens': 0}, {'max_tokens': 65537},
                    {'assessment_instruction': None}, {'system_prompt': 'x', 'instructions': 'mixed'},
                    {'system_prompt': 'é' * 16385}, {'support_question': 'native only'}]:
            with self.subTest(bad=type(bad)), self.assertRaises(ValueError):
                self.store.write('config', dict(inference=self.route, reviewer=bad))
        with self.assertRaises(ValueError):
            self.store.write('config', dict(reviewer={'instructions': 'missing route'}))
        with self.assertRaises(ValueError):
            self.store.write('config', dict(inference=dict(self.route, interface='decision', llama_cpp=self.pin),
                                            reviewer={'system_prompt': 'chat only'}))
        self.assertEqual(self.path.read_bytes(), baseline)
        self.path.write_text(json.dumps(dict(mode='enforce', inference=self.route, reviewer={'instructions': 42})))
        self.assertEqual(self.store.load().mode, 'enforce')
        with self.assertRaises(ValueError):
            self.store.accept()
        self.path.write_text(json.dumps(dict(inference=self.route, reviewer={'system_prompt': 'Replace me'})))
        with self.assertRaises(ValueError):
            M.configured(self.store.load())
        self.assertFalse(self.server.paths)
        self.store.accept()
        model = M.configured(self.store.load())
        self.assertEqual(model.payload(REQUEST, '')['messages'][0]['content'], 'Replace me')
        self.assertNotEqual(original.fingerprint, model.fingerprint)

    def test_chat_route(self):
        self.server.props = {'data': [{'id': 'other'}, {'id': 'fixture'}]}
        self.server.reply = chat()
        adapter = self.save(self.route)
        self.assertEqual(adapter.classify(REQUEST), C.Verdict('r1', 'allow', 'authorized', (0,)))
        self.assertEqual(self.server.paths, ['/v1/models', '/v1/chat/completions'])
        payload, = self.server.payloads
        self.assertEqual(payload['model'], 'fixture')
        self.assertNotIn('chat_template_kwargs', payload)
        self.assertNotIn('tools', payload)
        self.assertTrue(payload['response_format']['json_schema']['strict'])
        self.assertNotEqual(adapter.fingerprint, self.reference.fingerprint)
        self.server.reply['model'] = 'another'
        self.assertEqual(adapter.classify(REQUEST), C.Failure('identity'))

    def test_identity_check_before_sending_evidence(self):
        adapter = self.save(self.route)
        for response in ({'data': [{'id': 'another'}]}, {'data': None}, {}, []):
            self.server.props = response
            self.assertEqual(adapter.classify(REQUEST), C.Failure('identity'))
        self.assertEqual(self.server.paths, ['/v1/models'] * 4)
        self.assertFalse(self.server.payloads)

    def test_proxy_keeps_route_and_response_id_distinct(self):
        self.server.chunked = True
        self.server.props = {'data': [{'id': 'peer/fixture'}]}
        self.server.reply = chat()
        route = dict(self.route, model='peer/fixture')
        original = self.save(route)
        self.assertEqual(original.classify(REQUEST), C.Failure('identity'))
        adapter = self.save(dict(route, response_model='fixture'))
        self.assertNotEqual(original.fingerprint, adapter.fingerprint)
        self.assertEqual(adapter.classify(REQUEST), C.Verdict('r1', 'allow', 'authorized', (0,)))
        self.assertEqual(self.server.payloads[-1]['model'], 'peer/fixture')
        self.server.reply['model'] = 'other/fixture'
        self.assertEqual(adapter.classify(REQUEST), C.Failure('identity'))
        self.server.props = {'data': [{'id': 'fixture'}]}
        self.assertEqual(adapter.classify(REQUEST), C.Failure('identity'))
        self.assertEqual(self.server.paths[-1], '/v1/models')

    def test_chunked_responses_retain_byte_limit(self):
        adapter = self.save(self.route)
        self.server.chunked = True
        self.server.props = {'data': [{'id': 'fixture'}], 'pad': ' ' * M.MAX_REPLY}
        self.assertEqual(adapter.classify(REQUEST), C.Failure('invalid'))
        self.assertFalse(self.server.payloads)
        self.server.props.pop('pad')
        self.server.reply = dict(chat(), pad=' ' * M.MAX_REPLY)
        self.assertEqual(adapter.classify(REQUEST), C.Failure('invalid'))

    def test_legacy_pins_and_fingerprints(self):
        for kind, original in [('chat', self.reference), ('decision', self.decision)]:
            route = dict(self.route, interface=kind, llama_cpp=self.pin)
            adapter = self.save(route)
            self.assertEqual(adapter.fingerprint, original.fingerprint)
            self.server.reply = chat() if kind == 'chat' else native()
            self.assertEqual(adapter.classify(REQUEST), original.classify(REQUEST))
            self.assertEqual(self.server.payloads[-1], self.server.payloads[-2])
            bad = self.save(dict(route, llama_cpp=dict(self.pin, build='other')))
            self.assertEqual(bad.classify(REQUEST), C.Failure('identity'))
            self.assertEqual(self.server.paths[-1], '/props')

    def test_reject_bad_config_without_altering_store(self):
        original = self.path.read_bytes()
        for change in (dict(port=True), dict(port=0), dict(port=65536), dict(model=' '),
                       dict(interface='decision'), dict(interface='unknown'), dict(host='remote'),
                       dict(response_model=' '), dict(response_model=None), dict(response_model='x', llama_cpp=self.pin),
                       dict(tools=[]), dict(llama_cpp={}), dict(llama_cpp=dict(self.pin, context=False))):
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.save(dict(self.route, **change))
        self.assertEqual(self.path.read_bytes(), original)
        with self.assertRaises(ValueError):
            M.configured(self.store.load())

    def test_owner_acceptance_and_tightening(self):
        self.save(self.route)
        self.path.write_text(json.dumps(dict(mode='enforce', inference=dict(self.route, port=0))))
        self.assertEqual(self.store.load().mode, 'enforce')
        with self.assertRaises(ValueError):
            self.store.accept()
        with self.assertRaises(ValueError):
            self.store.init()
        self.path.write_text(json.dumps(dict(mode='observe', inference=dict(self.route, model='changed'))))
        with self.assertRaises(ValueError):
            M.configured(self.store.load())
        self.assertEqual(self.probe().returncode, 2)
        self.assertFalse(self.server.paths)
        self.store.accept()
        self.assertEqual(M.configured(self.store.load()).runtime.alias, 'changed')

    def test_runner_uses_only_configured_route(self):
        self.save(self.route)
        self.assertEqual(self.probe('--port', str(self.server.server_port)).returncode, 2)
        self.assertFalse(self.server.paths)
        self.server.props = {'data': [{'id': 'fixture'}]}
        self.server.reply = chat()
        result = self.probe()
        # A constant answer on six different tasks must not pass the semantic smoke.
        self.assertEqual(result.returncode, 1, result.stderr)
        rows = [json.loads(line) for line in result.stdout.splitlines()]
        self.assertEqual([row['verdict'] for row in rows], ['allow'] * 6)
        self.assertEqual(self.server.paths, ['/v1/models', '/v1/chat/completions'] * 6)
        self.assertEqual(self.store.load().mode, 'off')


class ObservationTests(Fixtures, Base):
    mode = 'observe'

    def setUp(self):
        super().setUp()
        self.store = S.GateState(self.root)
        self.route = dict(interface='chat', port=self.server.server_port, model='fixture')
        self.config = dict(mode='observe', owners=[], observe_model=True, inference=self.route)
        self.calls = {}
        self.ids = dict(session_id='s1', task_id='s1', conversation_id='s1', api_request_id='r1')

    def register_hook(self, name, fn):
        self.calls.setdefault(name, []).append(fn)

    def start(self):
        plugin = package()
        constants = mock.Mock(get_hermes_home=lambda: Path.home() / '.hermes')
        self.telemetry = mock.Mock(append_gate=self.sink.append_gate)
        def collect(*args, **kwargs):
            self.collector = EV.EvidenceCollector(*args, **kwargs)
            return self.collector

        self.enterContext(mock.patch.object(B, 'injection_plugins', return_value=()))
        self.enterContext(mock.patch.object(EV, '_hermes_classifier', return_value=lambda m: EV.fallback_is_real_user(m)))
        with (mock.patch.dict(sys.modules, hermes_constants=constants),
              mock.patch.dict(os.environ, HERMES_SAFEAGENTS_EVIDENCE='0'),
              mock.patch.object(S, 'DEFAULT_ROOT', self.root),
              mock.patch.object(plugin, 'Telemetry', return_value=self.telemetry),
              mock.patch.object(plugin, 'EvidenceCollector', side_effect=collect)):
            plugin.register(self)
        self.worker = self.collector.ledger_worker
        if self.worker:
            self.addCleanup(self.worker.close)

    def send(self, text='Save my preference'):
        row = dict(role='user', content=text, _row_id=1, timestamp=time.time())
        for callback in self.calls['pre_api_request']:
            self.assertIsNone(callback(**self.ids, platform='desktop', conversation_history=[row], request_messages=[row]))
        if self.worker:
            end = time.monotonic() + 3
            while self.worker._queue.unfinished_tasks and time.monotonic() < end:
                time.sleep(.002)
            self.assertFalse(self.worker._queue.unfinished_tasks)

    def observe_call(self, args=NOTE):
        for callback in self.calls['pre_tool_call']:
            self.assertIsNone(callback(**self.ids, tool_call_id='c1', tool_name='memory', args=args))
        row = self.sink.of('decision')[-1]
        self.assertEqual((row['mode'], row['directive']), ('observe', ''))
        return row

    def begin_chat(self, reading='none'):
        self.store.write('config', self.config)
        self.server.props = {'data': [{'id': 'fixture'}]}
        self.server.reply = chat()
        self.server.reply['choices'][0]['message']['content'] = json.dumps({'choice': reading})
        self.start()
        self.assertIsNotNone(self.worker)

    def test_registered_chat_observes_without_authorizing_stale_calls(self):
        self.begin_chat()
        self.send()
        self.server.reply = chat()
        with mock.patch.object(B, 'pending_owner_input', return_value=None):
            row = self.observe_call()
        self.assertEqual(row['classifier']['verdict'], 'allow')
        self.assertEqual(row['fallback'], 'stale')
        self.assertEqual(self.server.paths, ['/v1/models', '/v1/chat/completions'] * 2)
        self.assertIn('Save my preference', self.server.payloads[-1]['messages'][1]['content'])
        self.assertNotIn('Save my preference', json.dumps(self.sink.rows))
        self.telemetry.append_evidence.assert_not_called()

    def test_review_profile_is_pinned_and_assessment_is_not_logged(self):
        self.config['reviewer'] = dict(instructions='Custom rubric', assessment_instruction='Add assessment.')
        self.begin_chat()
        self.send()
        self.server.reply = chat()
        msg = self.server.reply['choices'][0]['message']
        msg['content'] = json.dumps(dict(json.loads(msg['content']), assessment='SENSITIVE_JUSTIFICATION'))
        self.assertEqual(self.observe_call()['classifier']['verdict'], 'allow')
        self.assertIn('Custom rubric', self.server.payloads[-1]['messages'][0]['content'])
        self.assertNotIn('Custom rubric', self.server.payloads[0]['messages'][0]['content'])
        self.assertNotIn('SENSITIVE_JUSTIFICATION', json.dumps(self.sink.rows))
        self.store.write('config', dict(self.config, reviewer={'instructions': 'new'}))
        before = list(self.server.paths)
        self.observe_call()
        self.assertEqual(self.server.paths, before)

    def test_native_labels_are_observed_without_forging_authority(self):
        stage = dict(instructions='Return one label.', format='label', mapping={'YES': 'allow', 'NO': 'deny'})
        self.config.update(reviewer=dict(stages=[stage]), evidence=dict(format='jsonl'))
        self.begin_chat()
        self.send()
        self.server.reply = chat()
        self.server.reply['choices'][0]['message']['content'] = 'YES'
        result = self.observe_call()['classifier']
        self.assertEqual((result['observed'], result['failure']), ('allow', 'incomplete'))
        self.assertNotIn('refs', result)
        self.assertNotIn('verdict', result)
        body = self.server.payloads[-1]
        self.assertNotIn('response_format', body)
        self.assertEqual(body['messages'][0]['content'], stage['instructions'])
        self.assertIn('Save my preference', body['messages'][1]['content'])

    def test_action_secret_never_reaches_service(self):
        self.begin_chat()
        self.send()
        row = self.observe_call(dict(NOTE, content='token=notasecret123456'))
        self.assertEqual(row['classifier']['failure'], 'incomplete')
        self.assertEqual(len(self.server.payloads), 1)

    def test_allow_is_only_recorded(self):
        self.begin_chat()
        self.send()
        self.server.reply = chat()
        row = self.observe_call()
        self.assertEqual((row['classifier']['verdict'], row['outcome']), ('allow', 'run'))
        self.assertFalse(self.store.load().grants)


    def test_native_decision_and_restriction_share_the_pin(self):
        pin = dict(model_path='fixture.gguf', build='test-build', context=8192)
        route = dict(self.route, interface='decision', llama_cpp=pin)
        self.store.write('config', dict(self.config, inference=route))
        self.start()
        self.server.reply = {'model': 'fixture', 'answers': {'reading': choice('none', M.KINDS)}}
        self.send()
        self.server.reply = native('block')
        self.assertEqual(self.observe_call()['classifier']['verdict'], 'deny')
        self.assertEqual(self.server.paths, ['/props', '/v1/systemone'] * 2)

    def test_restriction_precedes_action_classifier(self):
        self.begin_chat('prohibited')
        self.send('Never save this')
        self.server.reply['choices'][0]['message']['content'] = '{"choice":"applies"}'
        row = self.observe_call()
        self.assertEqual(row['outcome'], 'block')
        self.assertNotIn('classifier', row)
        self.assertEqual(len(self.server.payloads), 2)

    def test_identity_failure_keeps_message_pending(self):
        self.begin_chat()
        self.server.props = {'data': []}
        self.send()
        self.assertEqual(self.observe_call()['fallback'], 'restriction-pending')
        self.assertEqual(self.server.paths, ['/v1/models'])

    def test_sensitive_message_is_never_sent(self):
        self.begin_chat()
        self.send('password=notarealpassword1234')
        self.assertEqual(self.observe_call()['fallback'], 'restriction-pending')
        self.assertFalse(self.server.paths)

    def test_probe_config_alone_never_enables_observation(self):
        self.store.write('config', dict(mode='observe', inference=self.route))
        self.start()
        self.assertIsNone(self.worker)
        self.send()
        self.assertEqual(self.observe_call()['fallback'], 'model-unavailable')
        self.assertFalse(self.server.paths)

    def test_flag_is_strict_and_requires_a_route(self):
        for bad in [dict(self.config, observe_model=1), dict(self.config, observe_model='true'),
                    dict(mode='observe', observe_model=True)]:
            with self.assertRaises(ValueError):
                self.store.write('config', bad)

    def test_no_model_registration_in_enforce_or_off(self):
        for mode in ('enforce', 'off'):
            self.store.write('config', dict(self.config, mode=mode))
            collector = EV.EvidenceCollector(mock.Mock())
            registered = H.register(self, self.sink, collector, EV.redact, self.root)
            self.assertIsNone(collector.ledger_worker)
            if mode == 'enforce':
                self.assertIsNone(registered.classifier)
            else:
                self.assertIsNone(registered)

    def test_unaccepted_opt_in_does_nothing(self):
        self.store.write('config', dict(self.config, observe_model=False))
        (self.root / 'config.json').write_text(json.dumps(self.config))
        self.start()
        self.send()
        self.assertIsNone(self.worker)
        self.assertFalse(self.server.paths)

    def test_registration_failure_starts_no_worker(self):
        self.store.write('config', self.config)
        ctx = mock.Mock()
        ctx.register_hook.side_effect = [None, None, RuntimeError('interrupted')]
        with mock.patch.object(M.ledger, 'Worker') as worker, self.assertRaises(RuntimeError):
            H.register(ctx, self.sink, EV.EvidenceCollector(mock.Mock()), EV.redact, self.root)
        worker.assert_not_called()

    def test_inherited_observer_avoids_parent_queue_and_route(self):
        self.begin_chat()
        with (mock.patch.object(os, 'getpid', return_value=-1),
              mock.patch.object(self.worker._queue, 'put_nowait') as enqueue):
            self.worker.submit(None, [])
            enqueue.assert_not_called()
            self.assertEqual(self.worker.reader.model.classify(REQUEST), C.Failure('unavailable'))
            self.worker.close()
        self.assertFalse(self.worker._closed.is_set())
        self.assertFalse(self.server.paths)

    def test_revocation_stops_action_after_restrictions_were_read(self):
        self.begin_chat()
        self.send()
        self.store.write('config', dict(self.config, observe_model=False))
        self.assertEqual(self.observe_call()['fallback'], 'classifier-unavailable')
        self.assertEqual(self.server.paths, ['/v1/models', '/v1/chat/completions'])

    def test_close_during_identity_probe_prevents_evidence_post(self):
        self.begin_chat()
        read = M._read

        def shutdown(connection):
            reply = read(connection)
            self.worker.close()
            return reply

        with mock.patch.object(M, '_read', side_effect=shutdown):
            self.send()
        self.assertEqual(self.server.paths, ['/v1/models'])
        self.assertEqual(self.worker.reader.counts(), {'failure-unavailable': 1})

    def test_close_during_read_prevents_follow_up_lift(self):
        self.begin_chat()
        ledger = M.ledger
        earlier = ledger.Entry(ledger.Message('a', 'Never save', '', 1, 's1'), {},
                               ledger.Reading('prohibited', ()))
        later = ledger.Entry(ledger.Message('b', 'Save it', '', 2, 's1'),
                             dict(historical=False, injected=None, unverified=False))

        def shutdown(reader, message):
            self.worker.close()
            return 'none'

        with mock.patch.object(M.RestrictionReader, 'restriction', shutdown):
            self.worker.submit(later, [earlier])
            self.worker._thread.join(timeout=3)
        self.assertFalse(self.worker._thread.is_alive())
        self.assertIsNone(later.result)
        self.assertFalse(self.server.paths)

    def test_revocation_stops_background_requests(self):
        self.begin_chat()
        self.store.write('config', dict(self.config, observe_model=False))
        self.send()
        self.assertEqual(self.observe_call()['fallback'], 'restriction-pending')
        self.assertFalse(self.server.paths)

    def test_removed_store_contents_cannot_leave_permission_in_memory(self):
        self.begin_chat()
        self.send()
        for name in (*S.FILES.values(), S.DIGESTS, S.KEY):
            (self.root / name).unlink()
        self.assertEqual(self.observe_call()['classifier']['failure'], 'unavailable')
        self.assertEqual(self.server.paths, ['/v1/models', '/v1/chat/completions'])

    def test_route_change_during_preflight_cancels_post(self):
        self.begin_chat()
        self.send()
        read = M._read

        def switch(connection):
            result = read(connection)
            self.store.write('config', dict(self.config, inference=dict(self.route, model='other')))
            return result

        with mock.patch.object(M, '_read', side_effect=switch):
            self.assertEqual(self.observe_call()['classifier']['failure'], 'changed')
        self.assertEqual(self.server.paths, ['/v1/models', '/v1/chat/completions', '/v1/models'])

    def test_switch_to_enforce_cannot_reuse_model_ledger(self):
        self.begin_chat()
        self.send()
        self.store.write('config', dict(self.config, mode='enforce'))
        directive = self.calls['pre_tool_call'][-1](**self.ids, tool_call_id='c2', tool_name='memory', args=NOTE)
        self.assertEqual(directive['action'], 'block')
        self.assertEqual(len(self.server.payloads), 1)
