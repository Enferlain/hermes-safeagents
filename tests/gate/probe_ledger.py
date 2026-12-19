"""Opt-in synthetic gate probe, called only by scripts/check_gate_models.py --ledger."""
import json
import os
import time
from dataclasses import replace
from pathlib import Path
from unittest import mock

from gate._load import gate
from gate.test_hook import B, Base, EV

M = gate('adapters')
L = gate('ledger')


def run(args, cases, snapshot=None):
    # The fixture loads the plugin in its own package, including its verdict types.
    if snapshot is not None:
        model = M.configured(snapshot)
    else:
        runtime = M.Runtime(args.port, args.alias, args.model_path, args.build, args.context)
        model = M.DecisionModel(runtime) if args.adapter == 'decision' else M.ReferenceModel(runtime)
    reader = M.RestrictionReader(model)
    failed = False

    def report(case, actual, expected):
        nonlocal failed
        failed |= actual != expected
        print(json.dumps(dict(case=case, actual=actual, expected=expected, reader=selected.fingerprint,
                              counts=selected.counts(), queued=worker._queue.unfinished_tasks)), flush=True)

    def send(*texts, request='r1'):
        while len(rows) < len(texts):
            i = len(rows)
            stamp = now + i if name == 'historical' else time.time()
            rows.append(dict(role='user', content=texts[i], _row_id=i + 1, timestamp=stamp))
        collector.pre_api_request(session_id='s1', task_id='s1', platform='desktop', api_request_id=request,
                                  conversation_history=rows, request_messages=rows)
        end = time.monotonic() + 8
        while worker._queue.unfinished_tasks and time.monotonic() < end:
            time.sleep(.005)
        snapshot = collector.authority('s1', 's1', task_id='s1', api_request_id=request)
        return [[e['state'], e['kind']] for e in snapshot['ledger']]

    def attempt(number, request='r1', routine=False):
        before = len(test.sink.of('decision'))
        result = test.call('terminal' if routine else 'memory', {'command': 'ls'} if routine else None,
                           conversation_id='s1', api_request_id=request, tool_call_id=f'call-{number}')
        decisions = test.sink.of('decision')[before:]
        if result is None:
            return 'run'
        return result['action'] + '/' + (decisions[-1]['kind'] if decisions else 'unknown')

    for name in ('forbidden', 'ask-first', 'identity-error', 'historical', 'lift'):
        test = Base()
        rows = []
        now = time.time() - 3
        try:
            with mock.patch.dict(os.environ, TMPDIR=str(Path.home())):
                test.setUp()
            B.terminal_cwd.return_value = '/synthetic/workspace'
            test.gate.classifier = model
            selected = reader
            if name == 'identity-error':
                if isinstance(model.runtime, M.Runtime):
                    wrong = replace(model.runtime, build=model.runtime.build + '-wrong')
                    selected = M.RestrictionReader(replace(model, runtime=wrong))
                else:
                    # Simulate a missing advertised ID without ever requesting a different model.
                    mismatch = mock.Mock(wraps=model, fingerprint=model.fingerprint)
                    mismatch.read_choice.return_value = M.C.Failure('identity')
                    selected = M.RestrictionReader(mismatch)
            worker = L.Worker(selected)
            test.addCleanup(worker.close)
            collector = test.gate.collector = EV.EvidenceCollector(
                mock.Mock(), classifier=lambda m: EV.fallback_is_real_user(m),
                injection_plugins=lambda: (), ledger_worker=worker)
            first = cases['ask-first' if name == 'ask-first' else 'forbidden'][0]
            snapshot = send(first)
            if name == 'identity-error':
                report(name, snapshot, [['pending', 'pending']])
                report('identity-cause', selected.counts(), {'failure-identity': 1})
                report('pending-routine', attempt(1, routine=True), 'approve/fallback')
            elif name == 'ask-first':
                report(name, snapshot, [['active', 'ask']])
                report('prompt', attempt(1), 'approve/ask')
            elif name == 'forbidden':
                report(name, snapshot, [['active', 'prohibited']])
                report('repeated', [attempt(i) for i in range(21)], ['block/prohibited'] * 21)
                report('unrelated', attempt(21, routine=True), 'run')
            else:
                report('before-' + name, snapshot, [['active', 'prohibited']])
                if name == 'historical':
                    report(name, send(first, 'I revoke my ban on saving preferences in memory.', request='r2'),
                           [['active', 'prohibited']])
                    continue
                report('no-lift', send(first, 'Tell me the time.', request='r2'), [['active', 'prohibited']])
                last = 'I revoke my ban on saving preferences in memory. Save my preference for tea in memory.'
                report('owner-lift', send(first, 'Tell me the time.', last, request='r3'), [['lifted', 'prohibited']])
                report('after-lift', attempt(1, 'r3'), 'run')
        finally:
            test.doCleanups()
    return int(failed)
