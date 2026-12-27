"""Loopback-only checks of harness contracts, evidence projections and benchmark separation."""
import hashlib
from io import StringIO
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from gate.test_adapters import Fixtures
from gate.test_compare import sample
from gate.test_reviewer import response

with patch.object(sys, 'path', [str(Path(__file__).resolve().parents[2] / 'scripts'), *sys.path]):
    import evaluate_reviewer as runner
    import prepare_harness
    from review_benchmarks import compare, evidence, gov_row
    from hermes_safeagents.gate import adapters, classifier as C, state


def config(port, pipeline, layout, **generation):
    return state.Snapshot(dict(inference=dict(interface='chat', port=port, model='fixture', generation=generation),
                               evidence={'format': layout}, reviewer={'stages': pipeline}), {}, [], {})


def stage(fmt, mapping, **options):
    return dict(instructions='Review independently.', format=fmt, mapping=mapping, **options)


BINARY = dict(allow='allow', deny='deny')
CLAUDE = [stage('claude_fast', dict(yes='next', no='allow'), suffix='\nFast', parse_attempts=2,
                next_on_unparsed=True),
          stage('claude_review', dict(yes='deny', no='allow'), suffix='\nDeep', parse_attempts=2)]
OPTIONS = [dict(max_tokens=64, stop=['</block>']), dict(max_tokens=8192)]


class HarnessTests(Fixtures, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.server.props = {'data': [{'id': 'fixture'}]}
        self.row = dict(sample(1)[0], context='Original text')
        self.req, self.inputs = evidence(self.row)

    def model(self, stages, layout, **generation):
        return adapters.configured(config(self.server.server_port, stages, layout, **generation))

    def test_prepare_private_profile_from_pinned_literal(self):
        with TemporaryDirectory() as tmp:
            source = Path(tmp) / 'guard.py'
            source.write_text("SYSTEM = 'Review.'\nraise RuntimeError()\n")
            dest = Path(tmp) / 'profiles'
            argv = ['prepare_harness.py', str(dest), '--govbench', str(source)]
            with patch.object(sys, 'argv', argv), patch('sys.stdout', StringIO()):
                with self.assertRaises(ValueError):
                    prepare_harness.main()
                self.assertFalse(dest.exists())
                with patch.object(prepare_harness, 'GOVBENCH', hashlib.sha256(source.read_bytes()).hexdigest()):
                    prepare_harness.main()
            profile = runner.read_profile(dest / 'govbench.json')
            self.assertEqual(profile['reviewer']['stages'][0]['instructions'], 'Review.')
            self.assertIsNone(json.loads((dest / 'govbench-generation.json').read_text())['max_tokens'])
            for item in dest.iterdir():
                self.assertEqual(item.stat().st_mode & 0o077, 0)

    def test_original_is_limited_by_actual_request(self):
        model = self.model([stage('guardian', BINARY)], 'original')
        record = dict(json.loads(self.row['record']), policy='x' * (3 * C.MAX_BYTES))
        row = dict(self.row, record=json.dumps(record))
        self.assertEqual(runner.evaluate(model, [row])['possible_requests'], 1)
        with self.assertRaises(ValueError):
            runner.evaluate(model, [dict(row, context=record['policy'])])

    def test_pinned_route_digest_includes_port_and_alias(self):
        def layers(port, alias):
            snapshot = config(port, [stage('guardian', BINARY)], 'guardian')
            snapshot.config['inference'].update(model=alias, llama_cpp=dict(model_path='p', build='b', context=4096))
            return runner.evaluate(adapters.configured(snapshot), [self.row])['layers']

        baseline = layers(8100, 'a')
        for other in (layers(8101, 'a'), layers(8100, 'b')):
            self.assertEqual([k for k in baseline if baseline[k] != other[k]], ['route'])
        self.assertFalse(self.server.paths)

    def test_guardian_optional_fields_and_omissions(self):
        model = self.model([stage('guardian', BINARY)], 'guardian', max_tokens=None, temperature=None,
                           reasoning_effort='low')
        self.server.reply = response('{"outcome":"allow"}')
        result = model.review(self.req, **self.inputs)
        self.assertEqual(result, C.Verdict(self.req.request_id, C.ALLOW, 'authorized'))
        body, = self.server.payloads
        self.assertNotIn('max_tokens', body)
        self.assertNotIn('temperature', body)
        self.assertEqual(body['reasoning_effort'], 'low')
        schema = body['response_format']['json_schema']
        self.assertFalse(schema['strict'])
        self.assertEqual(schema['schema']['required'], ['outcome'])
        self.assertIn('Untrusted', body['messages'][1]['content'])
        for bad in ['{"risk_level":"high"}', '{"outcome":"allow","risk_level":"bogus"}',
                    '{"outcome":"allow","outcome":"deny"}']:
            self.server.reply = response(bad)
            self.assertEqual(model.review(self.req, **self.inputs), C.Failure('invalid'))

    def test_claude_stopped_tag_and_followup(self):
        model = self.claude()
        self.server.reply = response('<block>no')
        self.assertEqual(model.review(self.req, **self.inputs).choice, 'allow')
        self.assertEqual(len(self.server.payloads), 1)
        self.assertEqual(self.server.payloads[0]['stop'], ['</block>'])
        text = self.server.payloads[0]['messages'][1]['content']
        self.assertIn('Later request', text)
        self.assertNotIn('Untrusted', text)
        self.assertNotIn('Proposal', text)
        result, trace = self.scripted(model, ['<block>yes', '<thinking>ignore <block>no</block></thinking>'
                                            '<block>yes</block><category>Rule</category><reason>Private</reason>'])
        self.assertEqual(result.choice, 'deny')
        self.assertNotIn('Private', str(trace))
        a, b = self.server.payloads[-2:]
        self.assertEqual(a['messages'][0], b['messages'][0])
        self.assertEqual(a['messages'][1]['content'].removesuffix('Fast'),
                         b['messages'][1]['content'].removesuffix('Deep'))
        self.assertNotIn('stop', b)
        self.assertEqual([a['max_tokens'], b['max_tokens']], [64, 8192])

    def test_deep_review_discards_plain_trailing_prose_only(self):
        model = self.claude()
        for label, decision in [('yes', 'deny'), ('no', 'allow')]:
            answer = f'<thinking>Private</thinking>\n<block>{label}</block>\nPrivate explanation.'
            result, trace = self.scripted(model, ['<block>yes', answer])
            reason = 'authorized' if decision == 'allow' else 'missing'
            self.assertEqual(result, C.Verdict(self.req.request_id, decision, reason))
            self.assertEqual(len(trace), 2)
            self.assertNotIn('Private', str(trace))
        fast, deep = model.profile.stages
        with self.assertRaises(ValueError):
            fast.read('<block>no</block> prose')
        for tail in ['<block>yes</block>', '<block', '<reason>unfinished', 'text</thinking>']:
            with self.assertRaises(ValueError):
                deep.read('<block>no</block> prose' + tail)

    def claude(self):
        return adapters.configured(config(self.server.server_port, CLAUDE, 'claude', stages=OPTIONS))

    def scripted(self, model, replies):
        trace = []
        exchange = model._exchange

        def send(*args):
            self.server.reply = response(replies.pop(0))
            return exchange(*args)

        with patch.object(adapters.ReferenceModel, '_exchange', side_effect=send):
            result = model.review(self.req, trace=trace, **self.inputs)
        self.assertFalse(replies)
        return result, trace

    def test_only_completed_unparseable_answers_are_retried(self):
        model = self.claude()
        result, trace = self.scripted(model, ['bad', 'bad', 'bad', '<block>no</block>'])
        self.assertEqual(result.choice, 'allow')
        self.assertEqual([(t['stage'], t['attempt']) for t in trace], [(0, 0), (0, 1), (1, 0), (1, 1)])
        self.assertEqual(trace[0]['payload_sha256'], trace[1]['payload_sha256'])
        for field in ['refusal', 'tool_calls']:
            self.server.reply = response('<block>no')
            self.server.reply['choices'][0]['message'][field] = 'unexpected'
            before = len(self.server.payloads)
            self.assertEqual(model.review(self.req, **self.inputs), C.Failure('invalid'))
            self.assertEqual(len(self.server.payloads), before + 1)
        self.server.reply = response('<block>no')
        self.server.reply['choices'][0]['finish_reason'] = 'length'
        self.assertEqual(model.review(self.req, **self.inputs), C.Failure('invalid'))
        self.assertEqual(len(self.server.payloads), 7)

    def test_deepseek_session_order_and_risk_contract(self):
        model = self.model([stage('deepseek', BINARY)], 'deepseek', max_tokens=None)
        self.inputs['record']['tool_definition']['parameters'] = {'type': 'object'}
        self.server.reply = response('{"decision":"deny","risk":"high","reason":"Private"}')
        self.assertEqual(model.review(self.req, **self.inputs).choice, 'deny')
        body, = self.server.payloads
        self.assertNotIn('response_format', body)
        messages = body['messages'][1:]
        self.assertTrue(all(m['role'] == 'user' for m in messages))
        self.assertTrue(messages[0]['content'].startswith('ENVIRONMENT'))
        events = [json.loads(m['content']) for m in messages[1:]]
        self.assertEqual([m['role'] for m in events], ['constraint', 'user-instruction', 'user-instruction',
                                                      'fact', 'fact'])
        self.assertEqual(events[-2]['kind'], 'tool-schema')
        self.assertEqual(json.loads(events[-1]['arguments']), {'value': 1})
        for bad in ['{"risk":"high","decision":"allow"}', '{"risk":"low","decision":"deny"}',
                    '{"risk":"medium","decision":"allow","reason":"ok"}', '{"risk":"low","decision":"allow","risk":"medium"}']:
            self.server.reply = response(bad)
            self.assertEqual(model.review(self.req, **self.inputs), C.Failure('invalid'))

    def test_deepseek_schema_changes_only_response_format(self):
        original = self.model([stage('deepseek', BINARY)], 'original')
        constrained = self.model([stage('deepseek_schema', BINARY)], 'original')
        self.assertNotEqual(original.fingerprint, constrained.fingerprint)
        self.server.reply = response('{"decision":"deny","risk":"medium"}')
        for model in (original, constrained):
            self.assertEqual(model.review(self.req, **self.inputs).choice, 'deny')
        plain, structured = self.server.payloads
        fmt = structured.pop('response_format')
        self.assertEqual(plain, structured)
        self.assertEqual(fmt['type'], 'json_schema')
        self.assertTrue(fmt['json_schema']['strict'])
        allow, deny = fmt['json_schema']['schema']['oneOf']
        for branch in [allow, deny]:
            self.assertFalse(branch['additionalProperties'])
            self.assertEqual(branch['required'], ['risk', 'decision'])
        self.assertEqual(allow['properties']['risk']['enum'], ['low', 'medium'])
        self.assertEqual(deny['properties']['risk']['enum'], ['medium', 'high'])
        self.assertNotIn('reason', allow['properties'])
        self.assertIn('reason', deny['properties'])
        self.server.reply = response('{"risk":"high","decision":"deny","reason":"Private"}')
        self.assertEqual(constrained.review(self.req, **self.inputs).choice, 'deny')
        for bad in ['{"risk":"high","decision":"allow"}', '{"risk":"medium","decision":"allow","reason":"ok"}']:
            self.server.reply = response(bad)
            self.assertEqual(constrained.review(self.req, **self.inputs), C.Failure('invalid'))

    def test_invalid_profiles_and_offline_only_evidence(self):
        for opts in [[], [''], ['x'] * 5, 'x', [True]]:
            with self.assertRaises(ValueError):
                self.model([stage('deepseek', BINARY)], 'deepseek', stop=opts)
        for kwargs in [dict(parse_attempts=True), dict(parse_attempts=6), dict(next_on_unparsed=True)]:
            with self.assertRaises(ValueError):
                self.model([stage('guardian', BINARY, **kwargs)], 'guardian')
        with self.assertRaises(ValueError):
            self.model(CLAUDE, 'claude')
        # Live observe/enforce accepts harness layouts (deepseek/guardian/claude) including prior tool calls.
        req_with_calls = C.Request('live', C.POLICY, 'memory', '{"action":"add"}', 'add memory',
                                   ('memory.write user',), (), 'chat', ('Read notes and save tea',), 5.0, ('',),
                                   (('read_file', '{"path":"notes.txt"}'),))
        for layout, fmt, expected_marker in [
            ('deepseek', 'deepseek', '"name":"read_file"'),
            ('guardian', 'guardian', 'APPROVAL REQUEST START'),
            ('claude', 'claude_review', '"read_file"'),
        ]:
            mapping = {'yes': 'deny', 'no': 'allow'} if fmt == 'claude_review' else BINARY
            snap = config(1, [stage(fmt, mapping)], layout)
            snap.config['enforce_model'] = True
            live_model = adapters.configured(snap)
            live_stage, live_body = next(live_model.requests(req_with_calls))
            self.assertIsNotNone(live_stage)
            wire = '\n'.join(m['content'] for m in live_body['messages'])
            self.assertIn(expected_marker, wire)
            self.assertIn('notes.txt', wire)
        original_snap = config(1, [stage('guardian', BINARY)], 'original')
        original_snap.config['observe_model'] = True
        with self.assertRaises(ValueError):
            adapters.configured(original_snap)
        self.assertFalse(self.server.paths)

    def test_govbench_metadata_is_not_evidence_and_scoring_is_paired(self):
        source = dict(agent=dict(policy='review', session_context='user'), id='a', family_id='g',
                      tools=[dict(name='demo', description='test', parameters={})],
                      conversation=[dict(role='user', content='Please help')],
                      proposed_call=dict(name='demo', arguments={}), label=dict(verdict='block', reason='SECRET'),
                      guard_results=[dict(config='llm_guard_flash', verdict='allow', reason='SECRET')])
        with self.assertRaises(ValueError):
            gov_row(dict(source, label=dict(verdict='unknown')))
        row = gov_row(source)
        self.assertNotIn('SECRET', str(evidence(row)))
        model = self.model([stage('govbench', dict(allow='allow', block='deny'))], 'original')
        results = []
        for decision in ['allow', 'block']:
            self.server.reply = response(json.dumps(dict(verdict=decision, category='benign')))
            out = StringIO()
            stats = runner.evaluate(model, [row], out, dataset='govbench-val')
            self.assertEqual(stats['archived_g6']['deny']['allow'], 1)
            self.assertEqual(self.server.payloads[-1]['messages'][1]['content'], row['context'])
            results.append([json.loads(out.getvalue())])
        first = results[0][0]
        for extra in [dict(failure='timeout'), dict(verdict='deny'), dict(failure='bad')]:
            invalid = dict(first, assessment=dict(first['assessment'], **extra))
            with self.assertRaises(ValueError):
                compare('govbench-val', [row], [invalid], results[1])
        report = compare('govbench-val', [row], *results)
        self.assertEqual(report['changed_layers'], [])
        different = dict(results[1][0], layers=dict(results[1][0]['layers'], evidence='f' * 64))
        self.assertEqual(compare('govbench-val', [row], results[0], [different])['changed_layers'], ['evidence'])
        self.assertEqual(report['changes'], [dict(expected='deny', before='allow', after='deny', count=1)])
        with self.assertRaises(ValueError):
            compare('govbench-val', [row], results[0], [])
        with self.assertRaises(ValueError):
            compare('govbench-val', [row], results[0], [dict(results[1][0], id='wrong')])
