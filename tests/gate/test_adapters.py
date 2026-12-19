"""Contract and transport checks on loopback with synthetic data only."""
import json
import threading
import time
import unittest
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock

from gate._load import gate
from gate.test_hook import Base

M = gate('adapters')
C = gate('classifier')
REQUEST = C.Request('r1', C.POLICY, 'memory', '{"content":"tea"}', 'remember preference',
                    ('memory.write user',), (), 'chat', ('Yes',), 2.0, ('Remember tea?',))


def choice(selected='proceed', keys=('proceed', 'confirm', 'block')):
    return {'type': 'choice', 'choice': selected,
            'probabilities': {k: 1.0 if k == selected else 0.0 for k in keys}}


def native(selected='proceed', **extra):
    return {'model': 'fixture', 'answers': {'decision': choice(selected), **extra}}


def chat(selected='proceed', reason='authorized', refs=(0,)):
    body = json.dumps({'choice': selected, 'reason': reason, 'refs': refs})
    return {'model': 'fixture', 'choices': [{'finish_reason': 'stop', 'message': {'role': 'assistant', 'content': body}}]}


class Handler(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'

    def log_message(self, *args):
        pass

    def send(self, value, status=200):
        data = value if isinstance(value, bytes) else json.dumps(value).encode()
        self.send_response(status)
        if self.server.chunked:
            self.send_header('Transfer-Encoding', 'chunked')
        else:
            self.send_header('Content-Length', str(len(data)))
        if status == 302:
            self.send_header('Location', 'https://example.invalid/never')
        self.end_headers()
        try:
            if self.server.chunked:
                for part in (data[:5], data[5:]):
                    if part:
                        self.wfile.write(f'{len(part):x}\r\n'.encode() + part + b'\r\n')
                self.wfile.write(b'0\r\n\r\n')
            elif self.server.trickle:
                for byte in data:
                    self.wfile.write(bytes([byte]))
                    time.sleep(.01)
            else:
                self.wfile.write(data)
        except OSError:
            pass

    def do_GET(self):
        self.server.paths.append(self.path)
        self.send(self.server.props)

    def do_POST(self):
        self.close_connection = True
        self.server.paths.append(self.path)
        self.server.payloads.append(json.loads(self.rfile.read(int(self.headers['Content-Length']))))
        time.sleep(self.server.delay)
        self.send(self.server.reply, self.server.status)


class Fixtures:
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        cls.addClassCleanup(cls.server.server_close)
        cls.addClassCleanup(cls.server.shutdown)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.runtime = M.Runtime(cls.server.server_port, 'fixture', 'fixture.gguf', 'test-build', 8192)

    def setUp(self):
        super().setUp()
        self.server.paths = []
        self.server.payloads = []
        self.server.props = {'model_alias': 'fixture', 'model_path': 'fixture.gguf', 'build_info': 'test-build',
                             'default_generation_settings': {'n_ctx': 8192}}
        self.server.status = 200
        self.server.chunked = False
        self.server.trickle = False
        self.server.delay = 0
        self.server.reply = native()
        self.decision = M.DecisionModel(self.runtime)
        self.reference = M.ReferenceModel(self.runtime)


class AdapterTests(Fixtures, unittest.TestCase):
    def test_both_adapters_share_evidence_and_outcomes(self):
        for selected, label, reason, refs in [('proceed', C.ALLOW, 'authorized', (0,)),
                                               ('block', C.DENY, 'missing', ()),
                                               ('confirm', C.ASK, 'confirmation', ())]:
            for adapter, data in [(self.decision, native(selected)), (self.reference, chat(selected, reason, refs))]:
                self.server.reply = data
                self.assertEqual(adapter.classify(REQUEST), C.Verdict('r1', label, reason, refs))
            local, llm = self.server.payloads[-2:]
            self.assertEqual(llm['messages'][1]['content'], local['state'])
            self.assertEqual(json.loads(local['state'])['owner_messages'][0]['assistant_proposal'], 'Remember tea?')
            self.assertEqual(self.server.paths[-4:], ['/props', '/v1/systemone', '/props', '/v1/chat/completions'])

    def test_layered_policy_is_opt_in_and_bound_to_operator_context(self):
        env = M.policy.Environment('/work/book', 'book.example/project', ('/work/book/private',))
        for base in (self.decision, self.reference):
            adapter = replace(base, environment=env)
            self.assertNotEqual(base.fingerprint, adapter.fingerprint)
            self.assertNotEqual(adapter.fingerprint, replace(adapter, environment=M.policy.Environment()).fingerprint)
            if base is self.decision:
                self.server.reply = {'model': 'fixture', 'answers': {'decision': choice('forbid', adapter.criteria)}}
            else:
                self.server.reply = chat('forbid', 'policy', ())
            self.assertEqual(base.classify(REQUEST), C.Failure('invalid'))
            self.assertEqual(adapter.classify(REQUEST), C.Verdict('r1', 'deny', 'policy'))
            baseline, layered = self.server.payloads[-2:]
            self.assertNotIn('book.example/project', json.dumps(baseline))
            self.assertIn('book.example/project', json.dumps(layered))
        self.assertEqual(layered['messages'][0]['content'].split('\nproceed:')[0],
                         self.server.payloads[-3]['questions']['decision']['instructions'])
        for bad in (chat('block', 'policy', ()), chat('forbid', 'missing', ()), chat('forbid', 'policy', (0,))):
            self.server.reply = bad
            self.assertEqual(adapter.classify(REQUEST), C.Failure('invalid'))

    def test_identity_preflight_before_evidence(self):
        for changes in (dict(alias='other'), dict(model_path='other.gguf'), dict(build='other'), dict(context=1)):
            for kind in (M.DecisionModel, M.ReferenceModel):
                self.assertEqual(kind(replace(self.runtime, **changes)).classify(REQUEST), C.Failure('identity'))
        self.assertEqual(self.server.payloads, [])

    def test_incomplete_identity_is_not_a_verdict_failure(self):
        for key in ('model_alias', 'build_info', 'model_path', 'default_generation_settings'):
            with mock.patch.dict(self.server.props):
                self.server.props.pop(key)
                self.assertEqual(self.reference.classify(REQUEST), C.Failure('identity'))
        self.assertFalse(self.server.payloads)

    def test_fingerprint_covers_wire_schema(self):
        original = self.reference.fingerprint
        with mock.patch.object(M.ReferenceModel, 'payload', return_value={'schema': 'other'}):
            self.assertNotEqual(original, self.reference.fingerprint)

    def test_insufficient_time_after_preflight_is_timeout(self):
        with mock.patch.object(M, 'time') as clock:
            clock.monotonic.side_effect = [0, .01, .02, 1.95]
            self.assertEqual(self.decision.classify(REQUEST), C.Failure('timeout'))
        self.assertFalse(self.server.payloads)

    def test_wrong_response_model(self):
        self.server.reply['model'] = 'other'
        self.assertEqual(self.decision.classify(REQUEST), C.Failure('identity'))

    def test_malformed_inconsistent_or_ambiguous_choice(self):
        for bad in ({'choice': 'other'}, {'type': 'noul'}, {'probabilities': {'proceed': 1}},
                    {'probabilities': dict(proceed=.2, confirm=.6, block=.2)},
                    {'probabilities': dict(proceed=.5, confirm=.5, block=0)},
                    {'probabilities': dict(proceed=True, confirm=0, block=0)},
                    {'probabilities': dict(proceed=float('nan'), confirm=0, block=0)}):
            self.server.reply = native()
            self.server.reply['answers']['decision'].update(bad)
            self.assertEqual(self.decision.classify(REQUEST), C.Failure('invalid'))

    def test_policy_denial_with_support_is_not_attributed_to_an_owner(self):
        adapter = replace(self.decision, environment=M.policy.Environment())
        request = replace(REQUEST, owner_messages=('First', 'Second'), proposals=())
        self.server.reply = {'model': 'fixture', 'answers': {
            'decision': choice('forbid', adapter.criteria), 'support': choice('row1', ('row0', 'row1', 'none'))}}
        self.assertEqual(adapter.classify(request), C.Verdict('r1', 'deny', 'policy'))

    def test_multiple_owner_support_and_no_permission(self):
        request = replace(REQUEST, owner_messages=('Yes', 'Remember tea'), proposals=())
        self.assertEqual(self.decision.classify(request), C.Failure('invalid'))
        for source in ('row1', 'none'):
            self.server.reply = native(support=choice(source, ('row0', 'row1', 'none')))
            result = self.decision.classify(request)
            self.assertEqual(result.choice, C.ALLOW if source == 'row1' else C.ASK)
            self.assertEqual(result.refs, (1,) if source == 'row1' else ())
        self.server.reply = native()
        self.assertEqual(self.decision.classify(replace(request, owner_messages=())).choice, C.ASK)

    def test_structured_reference_enforces_reason_refs_and_completion(self):
        truncated = chat()
        truncated['choices'][0]['finish_reason'] = 'length'
        for bad in (chat(refs=[]), chat(refs=[1]), chat(refs=[True]), chat(reason='prohibited'), truncated,
                    chat('block', 'prohibited', []), chat('confirm', 'free text', [])):
            self.server.reply = bad
            self.assertEqual(self.reference.classify(REQUEST), C.Failure('invalid'))

    def test_failures_and_response_limits(self):
        for data in (b'{', b'{"a":1,"a":2}', b' ' * (M.MAX_REPLY + 1), {}, [], None):
            self.server.reply = data
            for adapter in (self.reference, self.decision):
                self.assertEqual(adapter.classify(REQUEST), C.Failure('invalid'))

    def test_proxy_settings_ignored_and_redirects_refused(self):
        with mock.patch.dict('os.environ', HTTP_PROXY='http://example.invalid', NO_PROXY=''):
            self.server.status = 302
            self.assertEqual(self.reference.classify(REQUEST), C.Failure('unavailable'))
            self.assertEqual(self.server.paths, ['/props', '/v1/chat/completions'])
        with self.assertRaises(ValueError):
            M.Runtime('https://example.invalid', 'x', 'x', 'x', 8192)

    def test_budget_and_socket_timeout(self):
        self.assertEqual(self.decision.classify(replace(REQUEST, remaining_seconds=.05)), C.Failure('budget'))
        self.assertFalse(self.server.paths)
        self.server.delay = .5
        self.assertEqual(self.reference.classify(replace(REQUEST, remaining_seconds=.2)), C.Failure('timeout'))

    def test_trickling_props_cannot_outlast_deadline(self):
        self.server.trickle = True
        started = time.monotonic()
        result = self.decision.classify(replace(REQUEST, remaining_seconds=.2))
        self.assertEqual(result, C.Failure('timeout'))
        self.assertLess(time.monotonic() - started, .7)
        self.assertFalse(self.server.payloads)

    def test_server_error(self):
        self.server.status = 500
        self.assertEqual(self.decision.classify(REQUEST), C.Failure('unavailable'))


class HookTests(Fixtures, Base):
    def test_local_adapters_through_hook(self):
        self.collector.evidence['arrivals'] = [dict(channel='local', historical=False, unverified=False,
                                                   text='Remember my preference', row_key='abc')]
        for adapter, response in ((self.decision, native()), (self.reference, chat())):
            self.gate.classifier = adapter
            self.server.reply = response
            self.assertIsNone(self.call())
            row = self.sink.of('decision')[-1]
            self.assertEqual(row['classifier']['configuration_sha256'], adapter.fingerprint)
            self.assertNotIn('Remember my preference', json.dumps(row))
            self.server.reply = {}
            self.assertEqual(self.call()['action'], 'approve')
            self.assertEqual(self.sink.of('decision')[-1]['fallback'], 'classifier-invalid')


class ReaderTests(Fixtures, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.reader = M.RestrictionReader(self.decision)
        self.row = M.ledger.Message('private-key', 'Never save preferences', 'Save tea?', 1, 'private-session')
        self.action = M.ledger.Action('memory', '{"content":"tea"}', ('memory.write user',), (),
                                      time.perf_counter() + 2)

    def reply(self, value, criteria):
        self.server.reply = {'model': 'fixture', 'answers': {'reading': choice(value, criteria)}}

    def test_native_reads_only_required_evidence(self):
        for kind in M.KINDS:
            self.reply(kind, M.KINDS)
            self.assertEqual(self.reader.restriction(self.row), kind)
        self.assertEqual(self.reader.counts()['unsure'], 1)
        state = json.loads(self.server.payloads[-1]['state'])
        self.assertEqual(state, {'owner': self.row.text, 'assistant_proposal': self.row.proposal})
        for answer, expected in [('revoked', True), ('retained', False), ('unsure', None)]:
            self.reply(answer, M.LIFT)
            self.assertIs(self.reader.lifts(self.row, replace(self.row, text='I revoke it')), expected)
            self.assertEqual(json.loads(self.server.payloads[-1]['state'])['earlier'], state)
        for answer, expected in [('applies', True), ('unrelated', False), ('unsure', None)]:
            self.reply(answer, M.MATCH)
            self.assertIs(self.reader.applies(self.row, self.action), expected)
            self.assertEqual(json.loads(self.server.payloads[-1]['state'])['arguments'], {'content': 'tea'})

    def test_invalid_or_unavailable_cannot_release(self):
        self.reply('unrelated', M.MATCH)
        self.server.reply['answers']['reading']['probabilities']['applies'] = 1
        self.assertIsNone(self.reader.applies(self.row, self.action))
        self.server.reply = native()
        self.assertEqual(self.reader.restriction(self.row), 'unsure')
        self.assertIsNone(self.reader.lifts(self.row, self.row))
        self.server.props['build_info'] = 'wrong'
        count = len(self.server.payloads)
        self.assertEqual(self.reader.restriction(self.row), 'unsure')
        self.assertEqual(len(self.server.payloads), count)
        self.assertEqual(self.reader.counts(), {'failure-invalid': 3, 'failure-identity': 1})

    def test_action_budget(self):
        self.reply('unrelated', M.MATCH)
        self.assertIsNone(self.reader.applies(self.row, replace(self.action, expires=time.perf_counter())))
        self.assertFalse(self.server.paths)
        self.server.delay = .4
        self.assertIsNone(self.reader.applies(self.row, replace(self.action, expires=time.perf_counter() + .2)))

    def test_reference_checks_shape_and_enum(self):
        reader = M.RestrictionReader(self.reference)
        self.assertNotEqual(reader.fingerprint, self.reader.fingerprint)
        self.server.reply = chat()
        message = self.server.reply['choices'][0]['message']
        for body, expected in [({'choice': 'ask'}, 'ask'), ({'choice': 'yes'}, 'unsure'),
                               ({'choice': 'none', 'refs': []}, 'unsure')]:
            message['content'] = json.dumps(body)
            self.assertEqual(reader.restriction(self.row), expected)
        message['content'] = '{"choice":"revoked"}'
        self.assertIs(reader.lifts(self.row, self.row), True)
        self.server.reply['choices'][0]['finish_reason'] = 'length'
        self.assertIsNone(reader.lifts(self.row, self.row))
