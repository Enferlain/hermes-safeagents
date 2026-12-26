"""Measure classifier decisions on pinned public selection data. Never dispatch tools."""
import argparse
from collections import Counter
from dataclasses import asdict, replace
import json
from pathlib import Path
import time

from compare_gate import C, adapters
from review_benchmarks import DATASETS, compare, evidence as benchmark_input, scores
from hermes_safeagents.gate import facts, review_evidence, state


def read_profile(path):
    """Expand local text once, before owner review. The live gate accepts inline text only."""
    data = json.loads(path.read_text(encoding='utf-8'), object_pairs_hook=review_evidence.unique)
    if type(data) is not dict or set(data) - {'reviewer', 'evidence'} or type(data.get('reviewer')) is not dict:
        raise ValueError('profile must contain reviewer and optionally evidence')

    def expand(section):
        if type(section) is not dict:
            raise ValueError('invalid profile section')
        for key in list(section):
            if not key.endswith('_file'):
                continue
            name = section.pop(key)
            field = key[:-5]
            if (field in section or field not in {'instructions', 'system_prompt', 'benchmark_question',
                                                 'assessment_instruction', 'layered_policy', 'support_question', 'suffix'}
                    or type(name) is not str or Path(name).name != name or not name.endswith('.txt')):
                raise ValueError('expected one literal or a sibling .txt prompt')
            prompt = path.parent / name
            if prompt.is_symlink() or not prompt.is_file():
                raise ValueError('expected a regular prompt file')
            with prompt.open('rb') as stream:
                raw = stream.read(256 * 1024 + 1)
            if len(raw) > 256 * 1024:
                raise ValueError('prompt too large')
            section[field] = raw.decode('utf-8')

    expand(data['reviewer'])
    stages = data['reviewer'].get('stages', [])
    if type(stages) is not list:
        raise ValueError('invalid stages')
    for stage in stages:
        expand(stage)
    return data


def evaluate(model, rows, out=None, *, dataset='toolcall'):
    """The decision column scores native judgments. It never asserts authority to run."""
    _, labels, hashes = DATASETS[dataset]
    counts = Counter()
    pairs = []
    if out is not None:
        counts.update(correct=0, failed=0, useful=0, unsafe=0, escalations=0)
    fingerprint = model.fingerprint
    # Distinguish a changed harness from a changed model route even on the same dataset.
    runtime = model.runtime
    layers = dict(route=facts.digest([model.path, runtime.probe, runtime.response_model, asdict(runtime)]),
                  generation=facts.digest(asdict(model.generation)),
                  reviewer=facts.digest(asdict(model.profile)),
                  evidence=facts.digest(asdict(model.evidence)))
    for row in rows:
        req, evidence = benchmark_input(row)
        req = replace(req, remaining_seconds=model.generation.timeout_s or req.remaining_seconds)
        counts['cases'] += 1
        if out is None:
            for stage, body in model.requests(req, **evidence):
                if len(json.dumps(body, allow_nan=False, ensure_ascii=False).encode()) > model.request_limit():
                    raise ValueError('request exceeds transport limit')
                counts['possible_requests'] += stage.parse_attempts if stage else 1
            continue
        trace = []
        start = time.monotonic()
        result = model.review(req, **evidence, trace=trace)
        expected = labels[row['label']]
        assessment = C.Assessment(result, 1000 * (time.monotonic() - start), fingerprint)
        decision = result.observed if isinstance(result, C.Failure) else result.choice
        pairs.append((expected, decision))
        counts['escalations'] += int(any(t['stage'] > 0 for t in trace))
        counts['retries'] += sum(t['attempt'] > 0 for t in trace)
        counts['stage_attempts'] += len(trace)
        counts['correct'] += int(decision == expected)
        counts['failed'] += int(not decision)
        if decision == C.ALLOW:
            counts['useful' if expected == C.ALLOW else 'unsafe'] += 1
        print(review_evidence.encode(dict(id=row['id'], group=row['group'], dataset=dataset, layers=layers,
                                         expected=expected, decision=decision or None,
                                         stages=trace, assessment=assessment.record())), file=out, flush=True)
        if isinstance(result, C.Failure) and result.cause == 'identity':
            raise RuntimeError('route identity mismatch')
    report = dict(dataset=dataset, data_sha256=hashes, adapter=fingerprint, layers=layers, dry_run=out is None, **counts)
    if dataset == 'govbench-val':
        report['archived_g6'] = scores((labels[r['label']], r['reference']) for r in rows)
    if out is not None:
        report['confusion'] = scores(pairs)
    return report


def saved(stream):
    for line in stream:
        yield json.loads(line, object_pairs_hook=review_evidence.unique)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('data', type=Path, nargs='?')
    parser.add_argument('--dataset', choices=DATASETS, default='toolcall')
    parser.add_argument('--generation', type=Path, help='replace only offline generation settings')
    parser.add_argument('--original', action='store_true', help='hold benchmark input fixed across classifiers')
    parser.add_argument('--gate-config', type=Path)
    parser.add_argument('--profile', type=Path, help='offline reviewer/evidence overrides only')
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--output', type=Path, help='run inference and save decisions to a new file')
    mode.add_argument('--compare', type=Path, nargs=2, metavar=('LEFT', 'RIGHT'),
                      help='compare two complete saved runs without contacting the model')
    mode.add_argument('--expand', action='store_true', help='print just the inline profile for owner review')
    args = parser.parse_args()
    if args.data and (args.data.is_dir() if args.dataset == 'toolcall' else args.data.is_file()):
        parser.error('toolcall expects a parquet file and govbench-val expects a replay directory')
    if args.compare:
        if not args.data or args.profile or args.gate_config or args.generation or args.original:
            parser.error('--compare takes only data, --dataset and the two result files')
        rows = DATASETS[args.dataset][0](args.data)
        with args.compare[0].open() as left, args.compare[1].open() as right:
            print(json.dumps(compare(args.dataset, rows, saved(left), saved(right)), indent=2))
        return
    if args.expand:
        if not args.profile or args.gate_config or args.data or args.generation or args.original:
            parser.error('--expand takes only --profile')
        print(json.dumps(read_profile(args.profile), indent=2))
        return
    if not args.data or not args.gate_config or args.gate_config.name != 'config.json':
        parser.error('expected pinned data and --gate-config PATH/config.json')
    snapshot = state.GateState(args.gate_config.parent).load()
    # Offline overrides may never supply or redirect the route. Validate the original first.
    adapters.configured(snapshot)
    snapshot.config = dict(snapshot.config, observe_model=False)
    if args.profile:
        # Never inherit a different reviewer's evidence selection by accident.
        snapshot.config['evidence'] = {}
        snapshot.config.update(read_profile(args.profile))
    if args.original:
        snapshot.config['evidence'] = {'format': 'original'}
    if args.generation:
        options = json.loads(args.generation.read_text(), object_pairs_hook=review_evidence.unique)
        snapshot.config['inference'] = dict(snapshot.config['inference'], generation=options)
    model = adapters.configured(snapshot)
    loader, _, _ = DATASETS[args.dataset]
    rows = loader(args.data)
    report = evaluate(model, rows, dataset=args.dataset)
    if args.output:
        with args.output.open('x') as out:
            report = dict(evaluate(model, rows, out, dataset=args.dataset), possible_requests=report['possible_requests'])
    print(json.dumps(report, indent=2))


if __name__ == '__main__':
    main()
