"""Synthetic-only tests for context comparisons, actor continuation and private aggregate counting."""
from copy import deepcopy
import json
from pathlib import Path
import sys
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
