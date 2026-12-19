"""Use the plugin's owner store and the actual offline runner against a fake loopback service."""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from gate._load import gate
from gate.test_adapters import Fixtures, REQUEST, chat, native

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
