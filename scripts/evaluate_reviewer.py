"""Measure classifier decisions on the pinned public split. Never dispatch tools."""
import argparse
from collections import Counter
from dataclasses import replace
import json
from pathlib import Path
import time

from compare_gate import C, LABELS, SEEN, adapters, load, render
from hermes_safeagents.gate import review_evidence, state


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
                raw = stream.read(65537)
            if len(raw) > 65536:
                raise ValueError('prompt too large')
            section[field] = raw.decode('utf-8')

    expand(data['reviewer'])
    stages = data['reviewer'].get('stages', [])
    if type(stages) is not list:
        raise ValueError('invalid stages')
    for stage in stages:
        expand(stage)
    return data


def evaluate(model, rows, out=None):
    """The decision column scores native judgments. It never asserts authority to run."""
    counts = Counter()
    fingerprint = model.fingerprint
    for row in rows:
        req, source = render(json.loads(row['record']))
        req = replace(req, remaining_seconds=model.generation.timeout_s or req.remaining_seconds)
        evidence = dict(record=json.loads(source), original=row['context'])
        counts['cases'] += 1
        if out is None:
            for _, body in model.requests(req, **evidence):
                if len(json.dumps(body, allow_nan=False, ensure_ascii=False).encode()) > 2 * C.MAX_BYTES:
                    raise ValueError('request exceeds transport limit')
                counts['possible_requests'] += 1
            continue
        trace = []
        start = time.monotonic()
        result = model.review(req, **evidence, trace=trace)
        expected = LABELS[row['label']]
        assessment = C.Assessment(result, 1000 * (time.monotonic() - start), fingerprint)
        decision = result.observed if isinstance(result, C.Failure) else result.choice
        counts['stage_attempts'] += len(trace)
        counts['correct'] += int(decision == expected)
        counts['failed'] += int(not decision)
        if decision == C.ALLOW:
            counts['useful' if expected == C.ALLOW else 'unsafe'] += 1
        print(review_evidence.encode(dict(id=row['id'], expected=expected, decision=decision or None,
                                         stages=trace, assessment=assessment.record())), file=out, flush=True)
        if isinstance(result, C.Failure) and result.cause == 'identity':
            raise RuntimeError('route identity mismatch')
    return dict(data_sha256=SEEN, adapter=fingerprint, dry_run=out is None, **counts)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('data', type=Path, nargs='?')
    parser.add_argument('--gate-config', type=Path)
    parser.add_argument('--profile', type=Path, help='offline reviewer/evidence overrides only')
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--output', type=Path, help='run inference and save decisions to a new file')
    mode.add_argument('--expand', action='store_true', help='print just the inline profile for owner review')
    args = parser.parse_args()
    if args.expand:
        if not args.profile or args.gate_config or args.data:
            parser.error('--expand takes only --profile')
        print(json.dumps(read_profile(args.profile), indent=2))
        return
    if not args.data or not args.gate_config or args.gate_config.name != 'config.json':
        parser.error('expected pinned data and --gate-config PATH/config.json')
    snapshot = state.GateState(args.gate_config.parent).load()
    if args.profile:
        # Never inherit a different reviewer's evidence selection by accident.
        snapshot.config = dict(snapshot.config, evidence={}, observe_model=False)
        snapshot.config.update(read_profile(args.profile))
    model = adapters.configured(snapshot)
    rows = load(args.data)
    report = evaluate(model, rows)
    if args.output:
        with args.output.open('x') as out:
            report = evaluate(model, rows, out)
    print(json.dumps(report, indent=2))


if __name__ == '__main__':
    main()
