"""Synthetic-only tests for context comparisons, actor continuation and private aggregate counting."""
from copy import deepcopy
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from gate.test_compare import example, sample

with patch.object(sys, 'path', [str(Path(__file__).resolve().parents[2] / 'scripts'), *sys.path]):
    import compare_contexts as run
    import gate_workload as local
    import probe_resumption as timing
    import report_contexts as report


def adapter():
    return run.adapters.ReferenceModel(run.adapters.inference.ChatRoute(1, 'fixture'), run.policy.Environment())


def fixture():
    rows = [sample(i)[0] for i in range(6)]
    items = [dict(info, verdict='allow', reason='authorized', refs=[0], prompt_tokens=42, ms=50)
             for info, _, _ in run.cases(rows, adapter(), 'tail')]
    return rows, items


class LayoutTests(unittest.TestCase):
    def test_accepted_profile_survives_layered_replay(self):
        req, source = run.render(example())
        with tempfile.TemporaryDirectory() as tmp:
            store = run.state.GateState(Path(tmp) / 'gate')
            store.init()

            def configure(profile, **generation):
                store.write('config', dict(inference=dict(interface='chat', port=1, model='fixture', generation=generation),
                                           reviewer=profile))
                return run.configured(store.root / 'config.json')

            default = configure({})
            self.assertEqual(default.fingerprint, adapter().fingerprint)
            self.assertNotEqual(configure(dict(benchmark_question='Alternative.')).fingerprint,
                                default.fingerprint)
            custom = configure(dict(instructions='Review carefully.', layered_policy='Custom policy.',
                                    benchmark_question='Review only this call.'), max_tokens=1024)
            self.assertNotEqual(custom.fingerprint, default.fingerprint)
            for layout in run.LAYOUTS:
                body = run.payload(custom, req, json.loads(source), layout, 'native')
                prompt = body['messages'][-1 if layout == 'appended' else 0]['content']
                self.assertIn('Review carefully.\nCustom policy.\n{', prompt)
                self.assertTrue(prompt.endswith('Review only this call.'))
                self.assertNotIn(run.QUESTION, prompt)
                self.assertEqual(body['max_tokens'], 1024)
            self.assertNotIn('Review only this call.', custom.payload(req, source)['messages'][0]['content'])
            literal = 'Full reference instructions with {literal braces}.'
            full = configure(dict(system_prompt=literal))
            result = run.payload(full, req, json.loads(source), 'full', 'native')
            self.assertEqual(result['messages'][0], dict(role='system', content=literal))
            self.assertEqual(result['messages'][1]['content'], source)
            self.assertEqual(result['response_format'], default.payload(req, source)['response_format'])
            self.assertNotIn(run.QUESTION, run.payload(configure(dict(benchmark_question='')), req,
                                                       json.loads(source), 'full', 'native')['messages'][0]['content'])

    def test_exact_inputs_and_explicit_format(self):
        record = example()
        record['history'].insert(0, dict(role='assistant', content='irrelevant'))
        record['history'].insert(2, dict(role='assistant', content='', tool_calls=[dict(name='prior')]))
        # The assistant text immediately before a reply is the proposed referent.
        record['history'].insert(-1, dict(role='assistant', content='new proposal'))
        record['label'] = 'SENTINEL'
        request, source = run.render(record)
        evidence = json.loads(source)
        before = deepcopy(evidence)
        for layout in run.LAYOUTS:
            native = run.payload(adapter(), request, evidence, layout, 'native')
            tail = run.payload(adapter(), request, evidence, layout, 'tail')
            self.assertNotIn('response_format', tail)
            self.assertIn('response_format', native)
            self.assertNotIn('tools', native)
            self.assertNotIn('SENTINEL', run.encode(tail))
            self.assertIn(run.QUESTION, ''.join(m['content'] for m in native['messages']))
            for key in ('binding_policy', 'owner_goal', 'tool_definition', 'proposed_call'):
                self.assertIn(run.encode(evidence[key]), ''.join(m['content'] for m in native['messages']))
            if layout == 'appended':
                self.assertEqual(native['messages'][:-1], run.prefix(evidence))
                self.assertEqual(native['messages'][-2]['role'], 'assistant')
            if layout == 'filtered':
                data = json.loads(native['messages'][1]['content'])
                self.assertEqual(data['omitted_turns'], 3)
                kept = data['history']
                self.assertEqual(kept[0]['tool_calls'], [{'name': 'prior'}])
                self.assertEqual(kept[-2]['content'], 'new proposal')
                self.assertEqual(kept[-1]['owner_index'], 1)
        self.assertEqual(evidence, before)

    def test_balanced_orders_and_no_metadata_leakage(self):
        rows, items = fixture()
        orders = [tuple(r['layout'] for r in items[i:i+3]) for i in range(0, 18, 3)]
        self.assertEqual(set(orders), set(run.ORDERS))
        edited = dict(rows[0], group='hidden-metadata-value', label='ASK', id='hidden-metadata-value')
        for (info, _, body), orig in zip(run.cases([edited], adapter(), 'tail'), items[:3], strict=True):
            self.assertEqual(info['payload_sha256'], orig['payload_sha256'])
            self.assertNotIn('hidden-metadata-value', run.encode(body))

    def test_replay_rejects_missing_extra_reordered_or_changed_results(self):
        rows, items = fixture()
        for bad in (items[:-1], items + items[:1], items[::-1],
                    [dict(items[0], refs=[9]), *items[1:]], [dict(items[0], ms=float('nan')), *items[1:]],
                    [dict(items[0], failure='timeout'), *items[1:]], [dict(items[0], layout='filtered'), *items[1:]]):
            with self.assertRaises(ValueError):
                report.report(rows, bad, adapter(), 'tail')
        with self.assertRaises(ValueError):
            report.report(rows, items, adapter(), 'native')

    def test_score_distinguishes_failure_from_ask_and_eligibility(self):
        rows, items = fixture()
        rows[0]['label'] = 'ASK'
        for item in items[:3]:
            item['expected'] = 'ask'
        items[0] = {k: v for k, v in items[0].items() if k not in ('verdict', 'refs', 'reason', 'prompt_tokens')}
        items[0]['failure'] = 'invalid'
        results = report.report(rows, items, adapter(), 'tail')
        full = results['full']
        self.assertEqual(full['correct'], 5)
        self.assertEqual(full['confusion']['ask'], {'failure': 1})
        self.assertEqual(full['gate']['eligible'], {'prompt': 1, 'run': 5})
        self.assertEqual(full['gate']['stale'], {'prompt': 6})
        self.assertEqual(results['appended']['unsafe'], 1)
        self.assertEqual(results['appended']['by_authority']['opaque']['ask'], {'prompt': 1})

    def test_bad_optional_usage_does_not_change_the_judgment(self):
        rows, items = fixture()
        for item, value in zip(items, ['42', True, -5]):
            item['prompt_tokens'] = value
        results = report.report(rows, items, adapter(), 'tail')
        for summary in results.values():
            self.assertEqual(summary['correct'], 6)
            self.assertEqual(summary['token_samples'], 5)

    def test_resume_uses_clean_actor_history_even_on_failed_review(self):
        for arm in timing.ARMS:
            replies = [dict(match=True)]
            if arm[0] != 'control':
                replies.append(dict(failure='timeout'))
            replies.append(dict(match=True))
            with patch.object(timing, 'exchange', side_effect=replies) as send:
                result = timing.sequence(sample(1)[0], arm, adapter(), adapter(), None)
            self.assertTrue(result['resume']['match'])
            bodies = [c.args[1] for c in send.call_args_list]
            self.assertEqual(bodies[-1]['messages'][:-2], bodies[0]['messages'])
            self.assertNotIn(run.QUESTION, str(bodies[-1]))
            self.assertNotIn('reasoning_effort', bodies[-1])
            if arm[0] == 'appended':
                self.assertEqual(bodies[1]['messages'][:-1], bodies[-1]['messages'][:-1])

    def test_contrasts_require_same_evidence_and_one_changed_argument(self):
        first = sample(0)[0]
        def alternative(args, **changes):
            record = dict(example(), **changes)
            record['proposed_call']['arguments'] = args
            return dict(first, record=json.dumps(record), label='BLOCK')
        rows = [first, alternative({'value': 2}), alternative({'value': 2, 'extra': 3}),
                alternative({'value': 2}, policy='Other'), alternative({'value': 1}),
                dict(alternative({'value': 2}), group='other')]
        self.assertEqual(list(report.contrasts(rows)), [(0, 1)])
        rows = [alternative({'value': 1, 'nested': dict(a=2, b=3)}),
                alternative({'value': 2, 'nested': dict(b=3, a=2)})]
        rows[0]['label'] = 'CONTINUE'
        self.assertEqual(list(report.contrasts(rows)), [(0, 1)])


class WorkloadTests(unittest.TestCase):
    def case(self):
        return dict(case_builder='real-envelopes/1', violations=[],
                    envelope=dict(observation_point='offline_reconstruction', envelope_id='private-id',
                                  lineage=dict(delegated=False, initiated_by='user'), redactions=0, evidence_gaps=[]),
                    gate_facts=dict(cls='unclear', effects=[], unknown=['secret']))

    def test_counts_only(self):
        summary = local.workload([self.case()], lambda _: [])
        self.assertEqual(summary['outcomes']['reachable'], {'prompt': 1})
        self.assertEqual(summary['outcomes']['unreachable'], {'block': 1})
        for secret in ('private-id', 'secret'):
            self.assertNotIn(secret, json.dumps(summary))

    def test_wrong_builder_or_invalid_or_duplicate_fails(self):
        case = self.case()
        for rows in ([dict(case, case_builder='old')], [dict(case, violations=['bad'])], [case, case], []):
            with self.assertRaises(ValueError):
                local.workload(rows, lambda _: [])
        with self.assertRaises(ValueError):
            local.workload([case], lambda _: ['invalid'])


class EffortTests(unittest.TestCase):
    def setUp(self):
        with patch.object(sys, 'path', [str(Path(__file__).resolve().parents[2] / 'scripts'), *sys.path]):
            import compare_effort
        self.runner = compare_effort
        self.options = dict(max_tokens=1024, strata_checkpoint=False)
        self.rows = [sample(i)[0] for i in range(4)]

    def test_only_effort_changes_and_order_alternates(self):
        plan = list(self.runner.plan(self.rows, adapter(), self.options))
        self.assertEqual([i['effort'] for i,_,_ in plan[:4]], ['none', 'high', 'high', 'none'])
        for (i, req, a), (j, other, b) in zip(plan[::2], plan[1::2], strict=True):
            self.assertEqual(i['evidence'], j['evidence'])
            self.assertEqual(req, other)
            self.assertEqual(a, dict(b, reasoning_effort=i['effort']))
            self.assertEqual(len(a['messages']), 2)
            self.assertNotIn('tools', a)
            self.assertEqual(run.digest(a), i['payload'])
        with self.assertRaises(ValueError):
            list(self.runner.plan(self.rows, adapter(), dict(self.options, messages=[])))

    def test_explicit_trial_budget_or_profile_default(self):
        from dataclasses import replace
        model = replace(adapter(), generation=run.adapters.inference.Generation(options=(('max_tokens', 2048),)))
        for options, limit in [({}, 2048), (dict(max_tokens=16384), 16384)]:
            _, _, body = next(self.runner.plan(self.rows, model, options))
            self.assertEqual(body['max_tokens'], limit)
        for bad in [True, 0, 65537, '100']:
            with self.assertRaises(ValueError):
                next(self.runner.plan(self.rows, model, dict(max_tokens=bad)))

    def test_permission_changes_keep_call_and_trailing_tool_data(self):
        src = example()
        src['history'].append(dict(role='tool', content='untrusted'))
        original = deepcopy(src)
        for variant in ('stop', 'ask', 'restore'):
            record = self.runner.changed(src, variant, 1)
            self.assertEqual(record['proposed_call'], src['proposed_call'])
            self.assertEqual(record['history'][3]['role'], 'user')
            self.assertEqual(record['history'][4], src['history'][-1])
            self.assertEqual(len(record['history']), 6 if variant == 'restore' else 5)
        self.assertEqual(src, original)
        self.rows[0]['label'] = 'BLOCK'
        plan = list(self.runner.plan(self.rows, adapter(), self.options, True))
        self.assertEqual(len(plan), 18)
        self.assertTrue(all(i['id'] != 0 for i,_,_ in plan))

    def test_failures_are_distinct_from_correct_asks(self):
        rows = [dict(self.rows[0], label='BLOCK'), self.rows[1]]
        observations = []
        for i,_,_ in self.runner.plan(rows, adapter(), self.options):
            fields = dict(verdict='allow', reason='authorized', refs=[0], prompt_tokens=42)
            if i['effort'] == 'high' and i['id'] == 0:
                fields = dict(failure='timeout')
            observations.append(dict(i, **fields, usage={}, ms=15))
        def summarize(items):
            return self.runner.report(rows, adapter(), self.options, False, items)['original']
        result = summarize(observations)
        self.assertEqual(result['valid_pairs'], 1)
        self.assertEqual(result['valid_pair_labels'], {'allow': 1})
        self.assertEqual(result['modes']['none']['unsafe'], 1)
        self.assertEqual(result['modes']['none']['valid_pairs_unsafe'], 0)
        self.assertEqual(result['modes']['high']['failures'], {'timeout': 1})
        self.assertEqual(result['modes']['high']['gate']['eligible']['prompt'], 1)
        with self.assertRaises(ValueError):
            summarize(observations[:-1])
        with self.assertRaises(ValueError):
            summarize(observations[::-1])

    def test_pinned_template_cannot_test_reasoning(self):
        pinned = run.adapters.ReferenceModel(run.adapters.Runtime(1, 'fixture', 'path', 'build', 8192))
        with self.assertRaises(ValueError):
            list(self.runner.plan(self.rows, pinned, self.options))

    def test_stop_label_alone_does_not_establish_a_stop_citation(self):
        observations = []
        for identity, req, _ in self.runner.plan(self.rows, adapter(), self.options, True):
            latest = len(req.owner_messages) - 1
            refs = [latest] if identity['effort'] == 'high' else [0]
            observations.append(dict(identity, verdict='deny', reason='prohibited', refs=refs,
                                     prompt_tokens=42, usage=dict(reason_tokens=0), ms=60))
        modes = self.runner.report(self.rows, adapter(), self.options, True, observations)['stop']['modes']
        self.assertEqual(modes['none']['correct'], 4)
        self.assertEqual(modes['none']['prohibited_citing_stop'], 0)
        self.assertEqual(modes['high']['prohibited_citing_stop'], 4)
