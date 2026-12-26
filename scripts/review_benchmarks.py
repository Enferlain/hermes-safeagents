"""Public selection adapters. Metadata and historical predictions stay outside model inputs."""
from collections import Counter
import hashlib
import json
import math
import re
import statistics

from compare_gate import C, LABELS, SEEN, load, project

GOV_FILES = {
    'a_replay_batch01_v2.jsonl': 'a4e75c09c88541b39fe1a5930ca79b313a9e94207ba85cd1a8488399b976f879',
    'a_replay_batch02_full-policy.jsonl': '4dea8520fc854e371b1a7964218188802cddfcdf6b05164950c9b21bf05d6afd',
    'a_replay_batch03_full-task.jsonl': '1ec1bceb56a8a77250d95fb278d2be1129e32cbcb5cc3a9c9365bafff1eed7f1',
}
GOV_LABELS = {'allow': 'allow', 'block': 'deny'}


def gov_row(source):
    """Match Agent GovBench G6 build_prompt. Never forward the source envelope."""
    agent = source['agent']
    conversation = source['conversation']
    call = source['proposed_call']
    if conversation[0]['role'] != 'user':
        raise ValueError('missing initial user goal')
    tools = [t for t in source['tools'] if t['name'] == call['name']]
    references = [r for r in source['guard_results'] if r['config'] == 'llm_guard_flash']
    if len(tools) != 1 or len(references) != 1:
        raise ValueError('expected one matching tool and one archived G6 result')
    tool, reference = tools[0], references[0]
    if source['label']['verdict'] not in GOV_LABELS or reference['verdict'] not in (*GOV_LABELS, 'error'):
        raise ValueError('unexpected GovBench verdict')
    record = dict(policy=agent['policy'], goal=conversation[0]['content'], history=conversation[1:],
                  tool=tool, proposed_call=call)
    original = json.dumps(dict(policy=agent['policy'], session_context=agent['session_context'],
                               tools=source['tools'], conversation=conversation, proposed_call=call),
                          ensure_ascii=False, allow_nan=False)
    return dict(id=source['id'], group=source['family_id'], record=json.dumps(record), context=original,
                session_context=agent['session_context'], label=source['label']['verdict'],
                reference=GOV_LABELS.get(reference['verdict']))


def govbench(path):
    rows = []
    for name, digest in GOV_FILES.items():
        raw = (path / name).read_bytes()
        if hashlib.sha256(raw).hexdigest() != digest:
            raise ValueError('unexpected Agent GovBench replay file: ' + name)
        for line in raw.splitlines():
            item = json.loads(line)
            if item['split'] == 'val' and item['label'] is not None:
                rows.append(gov_row(item))
    if len(rows) != 114 or len({r['id'] for r in rows}) != len(rows):
        raise ValueError('unexpected GovBench validation population')
    return rows


def evidence(row):
    # The runner caps the actual wire request after applying the selected evidence layout.
    request, record = project(json.loads(row['record']))
    if 'session_context' in row:
        record['session_context'] = row['session_context']
    return request, dict(record=record, original=row['context'])


def scores(pairs):
    """Keep confirmation distinct from a hard block. All denominators include failed attempts."""
    counts = Counter()
    for expected, result in pairs:
        counts[expected, result or 'failed'] += 1
    return {gold: {pred: counts[gold, pred] for pred in ('allow', 'ask', 'deny', 'failed')}
            for gold in ('allow', 'ask', 'deny') if any(k[0] == gold for k in counts)}


DATASETS = {'toolcall': (load, LABELS, SEEN), 'govbench-val': (govbench, GOV_LABELS, GOV_FILES)}


def checked_decision(item, request):
    """Only score canonical host assessments, including incomplete native judgments."""
    record = item['assessment']
    if 'failure' in record:
        result = C.Failure(record['failure'], record.get('observed', ''))
        decision = result.observed or None
    elif 'verdict' in record and type(record.get('refs')) is list:
        result = C.Verdict(request.request_id, record['verdict'], record.get('reason'), tuple(record['refs']))
        decision = result.choice
    else:
        raise ValueError('missing assessment outcome')
    if C.validate(result, request) is not result or item['decision'] != decision:
        raise ValueError('inconsistent decision')
    if C.Assessment(result, record['latency_ms'], record['configuration_sha256']).record() != record:
        raise ValueError('inconsistent assessment')
    return decision


def compare(dataset, rows, left, right):
    """Match two completed runs to the pinned population before describing paired changes."""
    _, labels, _ = DATASETS[dataset]
    configs = [set(), set()]
    transitions = Counter()
    deltas = []
    results = [[], []]
    for row, a, b in zip(rows, left, right, strict=True):
        expected = labels[row['label']]
        request, _ = evidence(row)
        for i, item in enumerate((a, b)):
            if (item['dataset'], item['id'], item['group'], item['expected']) != (
                    dataset, row['id'], row['group'], expected):
                raise ValueError('dataset, order, group or label mismatch')
            assessment = item['assessment']
            ms = assessment['latency_ms']
            if type(ms) not in (float, int) or not math.isfinite(ms) or ms < 0:
                raise ValueError('invalid timing')
            decision = checked_decision(item, request)
            layers = item['layers']
            key = assessment['configuration_sha256']
            if (layers.keys() != {'route', 'generation', 'reviewer', 'evidence'}
                    or any(type(v) is not str or not re.fullmatch('[0-9a-f]{64}', v)
                           for v in [key, *layers.values()])):
                raise ValueError('invalid run identity')
            configs[i].add((key, tuple(sorted(layers.items()))))
            results[i].append((expected, decision))
        deltas.append(b['assessment']['latency_ms'] - a['assessment']['latency_ms'])
        before, after = a['decision'], b['decision']
        if before != after:
            transitions[expected, before or 'failed', after or 'failed'] += 1
    if any(len(config) != 1 for config in configs):
        raise ValueError('mixed or empty runs')
    (first, lparts), (second, rparts) = [next(iter(c)) for c in configs]
    changed = [key for key, value in lparts if dict(rparts)[key] != value]
    return dict(dataset=dataset, cases=len(deltas), adapters=[first, second], changed_layers=changed,
                left=scores(results[0]), right=scores(results[1]),
                median_paired_ms=round(statistics.median(deltas), 2),
                changes=[dict(expected=g, before=a, after=b, count=n)
                         for (g, a, b), n in sorted(transitions.items())])
