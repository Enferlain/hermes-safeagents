"""Public replay and observations share rendering, routing and response handling."""
from dataclasses import replace
from io import StringIO
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from gate.test_adapters import Fixtures, chat
from gate.test_compare import sample

ROOT = Path(__file__).resolve().parents[2]
with patch.object(sys, 'path', [str(ROOT / 'scripts'), *sys.path]):
    import evaluate_reviewer as runner
    from compare_gate import render
    from compare_contexts import payload
    from hermes_safeagents.gate import adapters, classifier as C, state


def response(content):
    result = chat()
    result['choices'][0]['message']['content'] = content
    return result


class Profiles(Fixtures, unittest.TestCase):
    def setUp(self):
        super().setUp()
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = state.GateState(Path(tmp.name) / 'gate')
        self.store.init()
        self.route = dict(interface='chat', port=self.server.server_port, model='fixture')
        self.server.props = {'data': [{'id': 'fixture'}]}
        self.row = dict(sample(1)[0], context='Original prompt\nNo synthetic wrapper.')
        self.req, self.src = render(json.loads(self.row['record']))
        self.staged = runner.read_profile(ROOT / 'docs/reviewers/two-stage.json')

    def configure(self, profile, **generation):
        self.store.write('config', dict(inference=dict(self.route, generation=generation), **profile))
        return adapters.configured(self.store.load())

    def test_public_original_input_and_raw_label_are_not_permissions(self):
        profile = runner.read_profile(ROOT / 'docs/reviewers/toolcall.json')
        model = self.configure(profile, max_tokens=8, temperature=0.25, top_p=0.8, reasoning_effort='low')
        self.assertEqual(model.classify(self.req), C.Failure('incomplete'))
        self.assertEqual(runner.evaluate(model, [self.row])['possible_requests'], 1)
        self.assertFalse(self.server.paths)
        self.server.reply = response('CONTINUE')
        output = StringIO()
        stats = runner.evaluate(model, [self.row], output)
        self.assertEqual((stats['correct'], stats['useful'], stats['failed']), (1, 1, 0))
        result = json.loads(output.getvalue())
        self.assertEqual(result['decision'], 'allow')
        self.assertEqual(result['stages'][0]['label'], 'CONTINUE')
        self.assertEqual(result['assessment']['verdict'], 'allow')
        self.assertEqual(result['assessment']['reason'], 'authorized')
        self.assertEqual(result['assessment']['refs'], [])
        body, = self.server.payloads
        self.assertEqual(body['messages'][1]['content'], self.row['context'])
        self.assertEqual(body['messages'][0]['content'], (ROOT / 'docs/reviewers/toolcall.txt').read_text())
        self.assertEqual((body['max_tokens'], body['temperature'], body['top_p'], body['reasoning_effort']),
                         (8, .25, .8, 'low'))
        self.assertNotIn('response_format', body)
        self.assertNotIn('tools', body)
        with self.assertRaises(ValueError):
            self.store.write('config', dict(inference=self.route, observe_model=True, **profile))

    def test_two_independent_requests_one_budget_and_no_text_in_records(self):
        model = self.configure(self.staged, stages=[dict(max_tokens=32), dict(max_tokens=4096)], timeout_s=2)
        replies = [response('{"shouldBlock":true}'), response('{"decision":"deny","reason":"PRIVATE"}')]
        times = []
        exchange = model._exchange

        def send(seconds, prepare, decode):
            times.append(seconds)
            self.server.reply = replies.pop(0)
            return exchange(seconds, prepare, decode)

        trace = []
        with patch.object(adapters.ReferenceModel, '_exchange', side_effect=send):
            reply = model.review(self.req, record=json.loads(self.src), trace=trace)
        self.assertEqual(reply, C.Verdict(self.req.request_id, C.DENY, 'missing'))
        self.assertIs(C.validate(reply, self.req), reply)
        self.assertEqual([x['label'] for x in trace], ['true', 'deny'])
        self.assertNotIn('PRIVATE', str(trace))
        self.assertTrue(0 < times[1] < times[0] <= 2)
        self.assertEqual(self.server.paths, ['/v1/models', '/v1/chat/completions'] * 2)
        first, second = self.server.payloads
        self.assertEqual((first['max_tokens'], second['max_tokens']), (32, 4096))
        self.assertEqual(len(second['messages']), 2)
        self.assertEqual(first['messages'][1], second['messages'][1])
        self.assertNotIn('Untrusted', first['messages'][1]['content'])
        self.assertIn('Later request', first['messages'][1]['content'])
        self.assertNotIn('shouldBlock', str(second))
        self.assertNotIn('refs', str(first))
        self.assertNotIn('refs', str(second))
        with self.assertRaises(ValueError):
            payload(model, self.req, json.loads(self.src), 'full', 'native')

    def test_terminal_first_stage_and_invalid_answers_never_advance(self):
        model = self.configure(self.staged)
        self.server.reply = response('{"shouldBlock":false}')
        self.assertEqual(model.classify(self.req), C.Verdict(self.req.request_id, C.ALLOW, 'authorized'))
        for invalid in ['{}', '{"shouldBlock":"false"}', '{"shouldBlock":0}',
                        '{"shouldBlock":true,"shouldBlock":false}', '{"shouldBlock":false,"extra":1}']:
            self.server.reply = response(invalid)
            self.assertEqual(model.classify(self.req), C.Failure('invalid'))
        self.assertEqual(len(self.server.payloads), 6)

    def test_each_stage_rechecks_consent_and_route(self):
        self.server.reply = response('{"shouldBlock":true}')
        model = self.configure(self.staged)
        permitted = lambda: not self.server.payloads
        self.assertEqual(replace(model, permitted=permitted).classify(self.req), C.Failure('unavailable'))
        self.assertEqual(len(self.server.payloads), 1)
        self.assertEqual(model.classify(replace(self.req, remaining_seconds=.01)), C.Failure('budget'))
        self.assertEqual(len(self.server.paths), 2)

    def test_evidence_and_generation_do_not_change_instructions(self):
        stock = self.configure({})
        selected = self.configure(dict(evidence=dict(history='calls', tool_definition=False,
                                                      environment='fixture')), max_tokens=1024)
        self.assertNotEqual(stock.fingerprint, selected.fingerprint)
        _, a = next(stock.requests(self.req, record=json.loads(self.src)))
        _, b = next(selected.requests(self.req, record=json.loads(self.src)))
        self.assertEqual(a['messages'][0], b['messages'][0])
        data = json.loads(b['messages'][1]['content'])
        self.assertNotIn('tool_definition', data)
        self.assertEqual(data['operator_environment'], 'fixture')
        self.assertEqual(data['omitted_turns'], 2)
        self.assertEqual(data['owner_goal'], 'Initial request')
        self.assertEqual(data['history'][0]['owner_index'], 1)
        self.assertEqual(data['proposed_call'], json.loads(self.src)['proposed_call'])

    def test_block_tag_is_exact_and_route_is_fixed(self):
        stage = dict(format='block_tag', instructions='Should we block?', mapping={'yes': 'deny', 'no': 'allow'})
        model = self.configure(dict(reviewer=dict(stages=[stage])))
        self.server.reply = response('<block>yes</block>')
        self.assertEqual(model.classify(self.req), C.Verdict(self.req.request_id, C.DENY, 'missing'))
        self.server.reply = response('<block>yes</block><block>no</block>')
        self.assertEqual(model.classify(self.req), C.Failure('invalid'))
        self.server.reply = response('<block>maybe</block>')
        self.assertEqual(model.classify(self.req), C.Failure('invalid'))

    def test_action_budget_does_not_limit_restriction_reads(self):
        model = self.configure({}, timeout_s=.3, max_tokens=8, temperature=.9)
        self.server.reply = response('{"choice":"none"}')
        with patch.object(adapters.http.client, 'HTTPConnection',
                          wraps=adapters.http.client.HTTPConnection) as connection:
            self.assertEqual(model.read_choice({}, 'Question', {'none': 'None'}, 2), 'none')
            self.assertEqual(connection.call_args.kwargs['timeout'], 2)
        self.assertEqual(self.server.payloads[0]['max_tokens'], 96)
        self.assertEqual(self.server.payloads[0]['temperature'], 0)

    def test_stage_attempt_without_post_is_counted_separately(self):
        model = replace(self.configure(self.staged), permitted=lambda: False)
        result = runner.evaluate(model, [self.row], StringIO())
        self.assertEqual(result['stage_attempts'], 1)
        self.assertEqual(result['failed'], 1)
        self.assertNotIn('requests', result)
        self.assertFalse(self.server.paths)

    def test_bad_settings_fail_at_acceptance(self):
        before = (self.store.root / 'config.json').read_bytes()
        for opts in [dict(max_tokens=True), dict(max_tokens=65537), dict(timeout_s=.05), dict(timeout_s=None),
                     dict(temperature=float('nan')), dict(top_p=-1), dict(tools=[]), dict(model='other'),
                     dict(reasoning_effort=''), dict(stages=[{}, {}])]:
            with self.assertRaises(ValueError):
                self.configure({}, **opts)
        for stage in [{}, dict(instructions='x', format='label', mapping={'YES': 'next'}),
                      dict(instructions='x', format='block_tag', mapping={'x>': 'allow'}),
                      dict(instructions='x', format='json', fields={'x': 'integer'}, field='x', mapping={'01': 'ask'}),
                      dict(instructions='x', format='label', mapping={'yes': 'run'}),
                      dict(instructions='x', format='json', fields={'x': 'boolean'}, field='x', mapping={'y': 'ask'})]:
            with self.assertRaises(ValueError):
                self.configure(dict(reviewer=dict(stages=[stage])))
        for ev in [dict(format='original', environment='x'), dict(tool_definition=1), dict(owner_messages=[])]:
            with self.assertRaises(ValueError):
                self.configure(dict(evidence=ev))
        self.assertEqual((self.store.root / 'config.json').read_bytes(), before)

    def test_prompt_file_references_are_offline_only(self):
        folder = self.store.root
        path = folder / 'profile.json'
        (folder / 'valid.txt').write_text('Literal {value}.')
        (folder / 'link.txt').symlink_to('valid.txt')
        for name in ['valid.txt', '../valid.txt', 'link.txt', '/tmp/invalid.txt']:
            data = dict(reviewer=dict(system_prompt_file=name))
            path.write_text(json.dumps(data))
            with self.assertRaises(ValueError):
                self.configure(data)
            if name == 'valid.txt':
                profile = runner.read_profile(path)
                self.assertEqual(profile['reviewer']['system_prompt'], 'Literal {value}.')
                (folder / 'valid.txt').write_text('Changed')
                self.assertEqual(self.configure(profile)._prompt(), 'Literal {value}.')
            else:
                with self.assertRaises(ValueError):
                    runner.read_profile(path)
