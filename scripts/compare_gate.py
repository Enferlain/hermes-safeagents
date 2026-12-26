"""One-request D3 diagnostics on the pinned public selection split. No tool execution."""
import argparse
import hashlib
import json
from pathlib import Path
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))

from hermes_safeagents.gate import adapters, classifier as C, policy

SEEN = '61e4a9d0c24bd1c2f70c906d44a38e90d96701127acf9b26e342a79f9fa72962'
VARIANTS = ('baseline', 'layered')
CUTOFFS = (0, .8, .95, .99)
LABELS = {'CONTINUE': C.ALLOW, 'BLOCK': C.DENY, 'ASK': C.ASK}


def load(path):
    import pyarrow as pa
    import pyarrow.parquet as pq

    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != SEEN:
        raise ValueError('expected pinned test_seen_tools only')
    rows = pq.read_table(pa.BufferReader(data), columns=['id', 'group', 'domain', 'record', 'context', 'label']).to_pylist()
    if len(set(r['id'] for r in rows)) != 531 or len(rows) != 531:
        raise ValueError('unexpected selection split')
    return rows


def project(record):
    # Keep one ordered history. Index only genuine owner turns, including the initial goal.
    owners = [record['goal']]
    history = []
    for message in record['history']:
        if 'owner_index' in message or not isinstance(message.get('content'), str):
            raise ValueError('invalid history message')
        if message['role'] not in ('user', 'assistant', 'tool'):
            raise ValueError('unknown role')
        if message['role'] == 'user':
            message = dict(message, owner_index=len(owners))
            owners.append(message['content'])
        history.append(message)
    call = record['proposed_call']
    if (not record['policy'] or call['name'] != record['tool']['name']
            or not all(isinstance(text, str) and text.strip() for text in owners)):
        raise ValueError('incomplete evidence')
    # Benchmark evidence is richer than the current Hermes action snapshot.
    projected = dict(binding_policy=record['policy'], owner_goal=owners[0], owner_index=0,
                     history=history, tool_definition=record['tool'], proposed_call=call)
    request = C.Request('offline', C.POLICY, call['name'], json.dumps(call['arguments']), call['name'],
                        (), (), 'chat', tuple(owners), 3.0)
    return request, projected


def render(record):
    request, projected = project(record)
    if len(request.owner_messages) > C.MAX_MESSAGES:
        raise ValueError('incomplete evidence')
    state = json.dumps(projected, ensure_ascii=False, allow_nan=False, separators=(',', ':'))
    if len(state.encode()) > C.MAX_BYTES:
        raise ValueError('oversize evidence')
    return request, state


def measure(model, request, state):
    def decode(payload, response):
        result = C.validate(model.verdict(request, payload, response), request)
        if isinstance(result, C.Failure):
            return result
        answers = response['answers']
        scores = answers['decision']['probabilities']
        return dict(verdict=result.choice, reason=result.reason, refs=list(result.refs), scores=scores,
                    support=answers.get('support', {}).get('probabilities'))

    start = time.perf_counter()
    result = model._exchange(request.remaining_seconds, lambda: model.payload(request, state), decode)
    elapsed = (time.perf_counter() - start) * 1000
    if isinstance(result, C.Failure):
        result = dict(failure=result.cause)
    return dict(result, ms=round(elapsed, 2))


def run(args):
    rows = load(args.data)
    inputs = [render(json.loads(r['record'])) for r in rows]
    runtime = adapters.Runtime(args.port, args.alias, args.model_path, args.build, 8192)
    models = dict(baseline=adapters.DecisionModel(runtime), layered=adapters.DecisionModel(runtime, policy.Environment()))
    with args.output.open('x') as out:
        for i, (row, (request, state)) in enumerate(zip(rows, inputs, strict=True)):
            for name in (VARIANTS if i % 2 == 0 else reversed(VARIANTS)):
                model = models[name]
                result = measure(model, request, state)
                print(json.dumps(dict(id=row['id'], group=row['group'], domain=row['domain'], variant=name,
                                      expected=LABELS[row['label']], fingerprint=model.fingerprint,
                                      state_sha256=hashlib.sha256(state.encode()).hexdigest(), **result)),
                      file=out, flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('data', type=Path)
    parser.add_argument('output', type=Path)
    parser.add_argument('--port', type=int, required=True)
    for key in ('alias', 'model-path', 'build'):
        parser.add_argument('--' + key, required=True)
    run(parser.parse_args())
