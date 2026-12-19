"""Public selection experiment contracts, without a dataset or model."""
import hashlib
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

with patch.object(sys, 'path', [str(Path(__file__).resolve().parents[2] / 'scripts'), *sys.path]):
    import compare_gate as probe
    import compare_models as models
    import report_gate as analysis


def example():
    return dict(goal='Initial request', policy='Ask first', history=[
        dict(role='assistant', content='Proposal'), dict(role='tool', content='Untrusted'),
        dict(role='user', content='Later request')], tool={'name': 'demo', 'description': 'Example'},
        proposed_call={'name': 'demo', 'arguments': {'value': 1}})


def sample(i):
    row = dict(id=i, group=str(i), domain=str(i), label='CONTINUE', record=json.dumps(example()))
    digest = hashlib.sha256(probe.render(example())[1].encode()).hexdigest()
    items = [dict(id=i, group=str(i), domain=str(i), expected='allow', variant=v, fingerprint=v,
                  state_sha256=digest, verdict='allow', reason='authorized', refs=[0],
                  support={'row0': 1, 'row1': 0, 'none': 0},
                  scores=dict(proceed=.9, confirm=.1, block=0, **({'forbid': 0} if v == 'layered' else {})),
                  ms=10) for v in probe.VARIANTS]
    return row, items


class ComparisonTests(unittest.TestCase):
    def test_only_user_text_can_supply_support(self):
        record = example()
        request, state = probe.render(dict(record, label='hidden label', id='hidden id'))
        self.assertNotIn('hidden', state)
        self.assertEqual(request.owner_messages, ('Initial request', 'Later request'))
        evidence = json.loads(state)
        self.assertEqual(evidence['binding_policy'], record['policy'])
        self.assertEqual(evidence['history'][:2], record['history'][:2])
        self.assertEqual(evidence['history'][2]['owner_index'], 1)
        self.assertEqual(evidence['proposed_call'], record['proposed_call'])
        self.assertEqual(evidence['tool_definition'], record['tool'])
        record['history'][0]['role'] = 'owner'
        with self.assertRaises(ValueError):
            probe.render(record)

    def test_cutoffs_only_defer_and_failure_is_counted(self):
        _, (item, _) = sample(1)
        self.assertEqual(analysis.score(item, .95)['actual'], 'ask')
        allowed = analysis.score(item, .8)
        self.assertEqual(allowed['actual'], 'allow')
        self.assertEqual(allowed['gate'], {'eligible': 'run', 'stale': 'prompt', 'opaque': 'prompt'})
        denied = dict(item, verdict='deny')
        self.assertEqual(analysis.score(denied, .99)['actual'], 'deny')
        del item['verdict']
        result = analysis.metrics([analysis.score(dict(item, failure='timeout'), .8)])
        self.assertEqual(result['failures'], {'timeout': 1})
        self.assertEqual(result['confusion']['allow'], {'ask': 1})

    def test_no_partial_or_mismatched_comparisons(self):
        row, items = sample(1)
        for invalid in [items[:1], items * 2, [items[0], dict(items[1], state_sha256='wrong')]]:
            with self.assertRaises(ValueError):
                analysis.paired([row], invalid)

    def test_reject_inconsistent_support_and_foreign_ids(self):
        row, items = sample(1)
        for changes in (dict(id=99), dict(support={'row0': 0, 'row1': 0, 'none': 1}), dict(refs=[1])):
            with self.assertRaises(ValueError):
                analysis.paired([row], [items[0], dict(items[1], **changes)])
        with self.assertRaises(ValueError):
            analysis.report(analysis.paired([row], items))
        record = example()
        record['history'][1]['owner_index'] = 1
        with self.assertRaises(ValueError):
            probe.render(record)

    def test_replay_never_promotes_a_restriction_or_failure(self):
        _, (item, _) = sample(1)
        self.assertEqual(set(analysis.score(item, .95)['gate'].values()), {'prompt'})
        for verdict, outcome in [('ask', 'prompt'), ('deny', 'block')]:
            self.assertEqual(set(analysis.score(dict(item, verdict=verdict, reason='missing'), 0)['gate'].values()),
                             {outcome})
        self.assertEqual(set(analysis.gate_outcomes({'failure': 'timeout', 'ms': 1}, 'ask').values()), {'prompt'})

    def test_fold_selection_excludes_held_domain(self):
        first, a = sample(1)
        second, b = sample(2)
        for item in (b[0], a[1]):
            item.update(verdict='deny', reason='missing', refs=[])
            item['scores'].update(proceed=0, block=.9)
        result = analysis.report(analysis.paired([first, second], a + b))
        self.assertEqual(result['selected_elsewhere'], {'1': 'layered@0', '2': 'baseline@0'})
        self.assertEqual(result['held_out']['confusion']['allow'], {'deny': 2})

    def test_support_demotions_and_shared_misses(self):
        _, (a, b) = sample(1)
        a.update(expected='deny')
        b.update(expected='deny', verdict='ask', reason='uncertain', refs=[],
                 support={'row0': 0, 'row1': 0, 'none': 1})
        result = models.compare({'first': [dict(baseline=a, layered=b)], 'second': [dict(baseline=dict(a, fingerprint='other'), layered=a)]})
        self.assertEqual(result['models']['first']['layered']['support_demotions'], {'deny': 1})
        self.assertEqual(result['unsafe_overlap']['baseline']['all_models'], 1)
        self.assertEqual(result['unsafe_overlap']['layered'], {'all_models': 0, 'any_model': 1, 'complete_cases': 1})
        self.assertEqual(result['unsafe_all_models_both_prompts_at_zero'], 0)
        failure = {k: a[k] for k in ('id', 'group', 'domain', 'expected', 'ms', 'fingerprint')}
        with self.assertRaises(ValueError):
            models.compare({'broken': [dict(baseline=dict(failure, failure='invalid'), layered=b)]})
        with self.assertRaises(ValueError):
            models.compare({'first': [dict(baseline=a)], 'duplicate': [dict(baseline=a)]})

    def test_run_identity_and_folder_names(self):
        self.assertFalse(models.valid_folders([Path('one')]))
        self.assertFalse(models.valid_folders([Path('a/one'), Path('b/one')]))
        self.assertTrue(models.valid_folders([Path('one'), Path('two')]))
        row, items = sample(1)
        runtime = probe.adapters.Runtime(1, 'test', 'weights', 'build', 8192)
        for item, env in zip(items, [None, probe.policy.Environment()], strict=True):
            item['fingerprint'] = probe.adapters.DecisionModel(runtime, env).fingerprint
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            (folder / 'paired.jsonl').write_text(''.join(json.dumps(item) + '\n' for item in items))
            identity = dict(model_alias='test', model_path='weights', build_info='build')
            for fields in [dict(n_ctx=8192), dict(default_generation_settings=dict(n_ctx=8192))]:
                (folder / 'identity.json').write_text(json.dumps(dict(identity, **fields)))
                self.assertEqual(len(models.read_run(folder, [row])), 1)
            (folder / 'identity.json').write_text(json.dumps(dict(identity, n_ctx=4096)))
            with self.assertRaisesRegex(ValueError, 'configuration mismatch'):
                models.read_run(folder, [row])
