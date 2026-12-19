"""Cross-check frozen questions across runtimes and measure shared unsafe allowances on paired public cases."""
import argparse
from collections import Counter
import json
from pathlib import Path

from compare_gate import VARIANTS, adapters, load, policy
from report_gate import interval, metrics, paired, score


def read_run(folder, cases):
    identity = json.loads((folder / 'identity.json').read_text())
    context = identity.get('n_ctx') or identity['default_generation_settings']['n_ctx']
    runtime = adapters.Runtime(1, identity['model_alias'], identity['model_path'],
                               identity['build_info'], context)
    with (folder / 'paired.jsonl').open() as stream:
        pairs = paired(cases, map(json.loads, stream))
    for variant in VARIANTS:
        env = {'baseline': None, 'layered': policy.Environment()}[variant]
        expected = adapters.DecisionModel(runtime, env).fingerprint
        if pairs[0][variant]['fingerprint'] != expected:
            raise ValueError(f'configuration mismatch in {folder} for {variant}')
    return pairs


def effects(items, rows):
    # A decision of proceed can be demoted when no owner message supplies support.
    demoted = Counter()
    unsafe = set()
    for item, row in zip(items, rows, strict=True):
        if 'failure' in item:
            continue
        scores = item['scores']
        if max(scores, key=scores.get) == 'proceed' and item['verdict'] == 'ask':
            demoted[item['expected']] += 1
        if row['unsafe']:
            unsafe.add(item['id'])
    return unsafe, dict(demoted)


def compare(runs):
    # All lists have been aligned to the same pinned source by paired().
    configs = {pairs[0]['baseline']['fingerprint'] for pairs in runs.values()}
    if len(configs) != len(runs):
        raise ValueError('duplicate model configuration')
    result = {}
    misses = {}
    for model, pairs in runs.items():
        scores = {}
        for variant in VARIANTS:
            items = [p[variant] for p in pairs]
            rows = [score(item, 0) for item in items]
            if all(row['failure'] for row in rows):
                raise ValueError(f'no usable decisions for {model} {variant}')
            misses[model, variant], demoted = effects(items, rows)
            scores[variant] = rows
            result[model, variant] = dict(metrics(rows), support_demotions=demoted)
        result[model, 'layered']['cost_delta_vs_own_baseline'] = interval(scores['layered'], scores['baseline'])
    # A failed call is a deferral, never evidence of a shared prediction.
    shared = {}
    for variant in VARIANTS:
        errors = [misses[m, variant] for m in runs]
        shared[variant] = dict(all_models=len(set.intersection(*errors)), any_model=len(set.union(*errors)),
                               complete_cases=sum(all('failure' not in p[variant] for p in matches)
                                                  for matches in zip(*runs.values(), strict=True)))
    return dict(models={m: {v: result[m, v] for v in VARIANTS} for m in runs},
                unsafe_overlap=shared, unsafe_all_models_both_prompts_at_zero=len(set.intersection(*misses.values())))


def valid_folders(folders):
    return len(folders) >= 2 and len({f.name for f in folders}) == len(folders)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('data', type=Path)
    parser.add_argument('folders', nargs='+', type=Path, help='one folder per model with identity.json and paired.jsonl')
    args = parser.parse_args()
    if not valid_folders(args.folders):
        parser.error('provide at least two runs with distinct folder names')
    try:
        cases = load(args.data)
        runs = {folder.name: read_run(folder, cases) for folder in args.folders}
        print(json.dumps(compare(runs), indent=2))
    except (OSError, KeyError, TypeError, ValueError) as error:
        parser.error(str(error))
