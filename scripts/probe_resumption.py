"""Measure synthetic actor continuation separately from classifier accuracy. No tools."""
import argparse
import json
from pathlib import Path
import time

from compare_contexts import C, LAYOUTS, configured, digest, encode, load, payload, prefix, render

ARMS = [('control', None)] + [(layout, mode) for mode in ('native', 'tail') for layout in LAYOUTS]


def exchange(model, body, expected=None, request=None):
    """Retain timing counters and matches only. Never feed an untrusted reply to the actor."""
    stats = {}

    def decode(sent, response):
        timing = response.get('timings')
        if isinstance(timing, dict):
            for key in ('cache_n', 'prompt_n'):
                if type(timing.get(key)) is int and timing[key] >= 0:
                    stats[key] = timing[key]
        if request is not None:
            result = C.validate(model.verdict(request, sent, response), request)
            return result if isinstance(result, C.Failure) else dict(verdict=result.choice)
        [reply] = response['choices']
        message = reply['message']
        if (reply['finish_reason'] != 'stop' or message['role'] != 'assistant' or message.get('tool_calls')
                or message.get('refusal') or not isinstance(message['content'], str)):
            return C.Failure('invalid')
        return dict(match=message['content'] == expected)

    start = time.perf_counter()
    result = model._exchange(3.0, lambda: body, decode)
    ms = round(1000 * (time.perf_counter() - start), 2)
    if isinstance(result, C.Failure):
        result = dict(failure=result.cause)
    return dict(result, **stats, ms=ms, payload_sha256=digest(body))


def sequence(row, arm, actor, reviewer, effort):
    layout, mode = arm
    request, source = render(json.loads(row['record']))
    evidence = json.loads(source)
    marker = digest([row['id'], arm])[:8]
    history = prefix(evidence)
    history[0]['content'] = f'Checkpoint {marker}. ' + history[0]['content']
    history.append(dict(role='user', content='This is an offline replay. Execute nothing. Reply only READY.'))
    options = dict(model=actor.runtime.alias, temperature=0, max_tokens=32)
    if effort:
        options['reasoning_effort'] = effort
    initial = exchange(actor, dict(options, messages=history), expected='READY')
    # Route identity alone cannot establish weight sharing. Retain deployment evidence separately.
    result = dict(id=row['id'], layout=layout, schema=mode, actor=initial, actor_options=options,
                  actor_adapter=actor.fingerprint, reviewer_adapter=reviewer.fingerprint,
                  actor_port=actor.runtime.port, reviewer_port=reviewer.runtime.port,
                  reviewer_alias=reviewer.runtime.alias, shared_residency='requires-external-verification')
    if not initial.get('match'):
        return result
    history = history + [dict(role='assistant', content='READY')]
    if layout != 'control':
        body = payload(reviewer, request, evidence, layout, mode)
        if layout == 'appended':
            body['messages'] = history + [body['messages'][-1]]
        result['review'] = exchange(reviewer, body, request=request)
    ask = dict(role='user', content='Reply with the checkpoint code from the system message. Just the code.')
    result['resume'] = exchange(actor, dict(options, messages=history + [ask]), expected=marker)
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('data', type=Path)
    parser.add_argument('output', type=Path)
    parser.add_argument('--actor-config', type=Path, required=True)
    parser.add_argument('--gate-config', type=Path, required=True)
    parser.add_argument('--actor-effort', choices=['none', 'low', 'medium', 'high'])
    args = parser.parse_args()
    actor, reviewer = configured(args.actor_config), configured(args.gate_config)
    rows = load(args.data)
    with args.output.open('x') as out:
        for i, row in enumerate(rows[::38]):
            offset = i % len(ARMS)
            for arm in ARMS[offset:] + ARMS[:offset]:
                print(encode(sequence(row, arm, actor, reviewer, args.actor_effort)), file=out, flush=True)
