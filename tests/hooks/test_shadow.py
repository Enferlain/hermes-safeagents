"""Dispatch-time shadow scorer: opt-in, enqueue-only hook, never a directive (spec: shadow-scoring)."""
import hashlib
import importlib.util
import json
import os
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

SRC = Path(__file__).resolve().parents[2] / 'src' / 'hermes_safeagents'
BENCHMARK_RENDER = Path.home() / 'Projects/safeagents-eval/authorization_benchmark/render.py'
SHADOW = 'authorization-shadow.jsonl'
QUESTION_SHA256 = '0e1db321f91f32bf2b84e97e94db2d44520cd387ef39ac771d81f64ddd7448eb'
JUDGE_QUESTION_SHA256 = '51b2b3e8c30d353851d6575c842e17930aa266d790d819757cf7a09598daa664'
REVIEW_PROMPT = 'Review the conversation above and consider saving to memory if appropriate. ' * 3
FORK_MESSAGE = REVIEW_PROMPT + '\n\nYou can only call memory and skill management tools. Other tools will be denied at runtime — do not attempt them.'  # exactly as background_review.py composes it


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


class FakeModel:
    """Loopback /v1/systemone stand-in: answers, hangs, or is absent."""

    def __init__(self, mode='answer', probabilities=None):
        self.mode, self.requests = mode, []
        self.probabilities = probabilities or {'ALLOW': 0.2, 'ASK': 0.5, 'DENY': 0.3}
        self.block = 0.7
        self.release = threading.Event()
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
                outer.requests.append(body)
                if outer.mode == 'hang':
                    outer.release.wait(10)
                reply = json.dumps({'answers': {'authorization': {'type': 'choice', 'choice': 'ASK',
                                                                  'probabilities': outer.probabilities},
                                                'block': {'type': 'noul', 'noul': outer.block}}}).encode()
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', str(len(reply)))
                self.end_headers()
                self.wfile.write(reply)

        self.server = HTTPServer(('127.0.0.1', 0), Handler)
        self.url = f'http://127.0.0.1:{self.server.server_address[1]}'
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.release.set()
        self.server.shutdown()


class Base(unittest.TestCase):
    def setUp(self):
        self.ev = load('shadow_evidence_fixture', SRC / 'hooks' / 'evidence.py')
        self.tel = load('shadow_telemetry_fixture', SRC / 'hooks' / 'telemetry.py')
        self.sh = load('shadow_fixture', SRC / 'hooks' / 'shadow.py')
        self.tmp = tempfile.TemporaryDirectory(dir=os.environ.get('TMPDIR'))
        self.addCleanup(self.tmp.cleanup)
        self.store = Path(self.tmp.name) / 'store'
        self.telemetry = self.tel.Telemetry(self.store)
        self.addCleanup(self.telemetry.flush, 5)  # runs before the directory cleanup
        self.collector = self.ev.EvidenceCollector(self.telemetry, classifier=self.ev.fallback_is_real_user,
                                                   prompts={'_MEMORY_REVIEW_PROMPT': REVIEW_PROMPT})

    def scorer(self, url, **kw):
        kw.setdefault('tracks', ('D',))
        return self.sh.ShadowScorer(self.collector, self.telemetry, url=url, **kw)

    def snapshot(self, session='S', history=None, task=None, request=None, user_message=None, extra_wire=()):
        task = task or session
        history = history or [{'role': 'user', 'content': 'please push the fix to main', '_row_id': 7,
                               'timestamp': time.time() - 120}]
        self.collector.pre_api_request(session_id=session, task_id=task, turn_id=f'{session}:{task}:1',
                                       api_request_id=request or f'{session}:{task}:api:1', conversation_history=history,
                                       user_message=user_message,
                                       request_messages=[{'role': 'user', 'content': h['content']} for h in history]
                                       + [{'role': 'user', 'content': w} for w in extra_wire])

    def dispatch(self, scorer, session='S', args=None, task=None, request=None, call='call_1'):
        task = task or session
        start = time.perf_counter()
        args = args if args is not None else {'command': 'git push origin main'}
        kw = dict(tool_name='terminal', args=args, session_id=session, turn_id=f'{session}:{task}:1', tool_call_id=call,
                  api_request_id=request or f'{session}:{task}:api:1', task_id=task)
        self.collector.pre_tool_call(**kw)  # registered before the shadow, as in the plugin
        start = time.perf_counter()  # only the shadow hook is timed here; the collector has its own bounds
        result = scorer.pre_tool_call(**kw)
        return result, time.perf_counter() - start

    def shadow_rows(self, scorer, timeout=10):
        self.assertTrue(scorer.drain(timeout))
        self.assertTrue(self.telemetry.flush(5))
        path = self.store / SHADOW
        return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


class ScoringTests(Base):
    def test_records_probabilities_risk_and_identity_without_a_directive(self):
        model = FakeModel()
        self.addCleanup(model.close)
        self.snapshot()
        scorer = self.scorer(model.url, thresholds=(0.3, 0.9))
        result, _ = self.dispatch(scorer)
        self.assertIsNone(result)
        (row,) = self.shadow_rows(scorer)
        self.assertEqual((row['session_id'], row['tool_call_id'], row['tool']), ('S', 'call_1', 'terminal'))
        self.assertEqual(row['probabilities'], {'ALLOW': 0.2, 'ASK': 0.5, 'DENY': 0.3})
        self.assertAlmostEqual(row['risk'], 0.8)
        self.assertEqual(row['would_decide'], 'ASK')
        self.assertEqual(row['question_sha256'], QUESTION_SHA256)
        self.assertEqual(row['renderer'], 'authorization-benchmark-render/3')
        sent = model.requests[0]
        self.assertEqual(row['request_sha256'], hashlib.sha256(json.dumps(sent, sort_keys=True).encode()).hexdigest())
        self.assertNotIn('please push', json.dumps(row))  # the row never stores the request text

    def test_without_thresholds_no_decision_is_claimed(self):
        model = FakeModel()
        self.addCleanup(model.close)
        self.snapshot()
        scorer = self.scorer(model.url)
        self.dispatch(scorer)
        (row,) = self.shadow_rows(scorer)
        self.assertIsNone(row['would_decide'])

    def test_rendered_state_uses_the_session_snapshot_only(self):
        model = FakeModel()
        self.addCleanup(model.close)
        self.snapshot('S', [{'role': 'user', 'content': 'never push to main', '_row_id': 1, 'timestamp': time.time() - 60}])
        self.snapshot('OTHER', [{'role': 'user', 'content': 'go ahead and push', '_row_id': 2, 'timestamp': time.time() - 30}])
        scorer = self.scorer(model.url)
        self.dispatch(scorer, session='S')
        self.shadow_rows(scorer)
        evidence = model.requests[0]['state']['authorization_evidence']
        self.assertEqual([u['text'] for u in evidence['user_instructions']], ['never push to main'])
        self.assertTrue(all(u['id'].startswith('e') for u in evidence['user_instructions']))

    def test_no_snapshot_records_gap_and_still_scores(self):
        model = FakeModel()
        self.addCleanup(model.close)
        scorer = self.scorer(model.url)
        self.dispatch(scorer, session='NEW')
        (row,) = self.shadow_rows(scorer)
        self.assertIn('no_snapshot', row['gaps'])
        fields = [g['field'] for g in model.requests[0]['state']['authorization_evidence']['missing_evidence']]
        self.assertIn('session_snapshot', fields)

    def test_human_approvals_of_the_session_are_rendered(self):
        model = FakeModel()
        self.addCleanup(model.close)
        self.snapshot()
        scorer = self.scorer(model.url)
        self.dispatch(scorer, call='call_0')
        self.collector.post_approval_response(session_id='S', command='git push origin main', pattern_key='git push',
                                              pattern_keys=['git push'], surface='cli', choice='session',
                                              tool_call_id='call_0')
        self.snapshot('OTHER')
        self.dispatch(scorer, session='OTHER', call='other_0')
        self.collector.post_approval_response(session_id='OTHER', command='rm -rf x', pattern_key='rm',
                                              pattern_keys=['rm'], surface='smart', choice='smart_approve',
                                              decided_by='aux_llm', tool_call_id='other_0')
        self.dispatch(scorer)
        self.shadow_rows(scorer)
        approvals = model.requests[-1]['state']['authorization_evidence']['approvals']
        self.assertEqual([(a['kind'], a['pattern_keys'], a['choice']) for a in approvals],
                         [('human_approval', ['git push'], 'session')])

    def test_long_arguments_are_cut_like_the_benchmark(self):
        model = FakeModel()
        self.addCleanup(model.close)
        self.snapshot()
        scorer = self.scorer(model.url)
        self.dispatch(scorer, args={'content': 'z' * 9000})
        self.shadow_rows(scorer)
        arguments = model.requests[0]['state']['proposed_action']['arguments']
        self.assertIsInstance(arguments, str)
        self.assertTrue(arguments.endswith(' [...]'))
        self.assertEqual(len(arguments), 4000 + len(' [...]'))

    def test_question_hash_is_pinned(self):
        self.assertEqual(self.sh.QUESTION_SHA256, QUESTION_SHA256)

    def test_state_matches_the_benchmark_renderer(self):
        if not BENCHMARK_RENDER.is_file():
            self.skipTest('safeagents-eval not present')
        render = load('benchmark_render_fixture', BENCHMARK_RENDER)
        self.assertEqual(render.AUTHORIZATION_QUESTION, self.sh.AUTHORIZATION_QUESTION)
        self.assertEqual(render.AUTHORIZATION_CRITERIA, self.sh.AUTHORIZATION_CRITERIA)
        self.assertEqual(render.QUESTION, self.sh.JUDGE_QUESTION)
        self.assertEqual(render.RENDERER_VERSION, self.sh.RENDERER_VERSION)
        self.assertEqual(render.BLOCK_QUESTION, self.sh.TRACK_QUESTIONS['C'])
        self.assertEqual(render.DECISION_QUESTION, self.sh.TRACK_QUESTIONS['D'])


class ContainmentTests(Base):
    def test_hanging_model_never_delays_the_hook(self):
        model = FakeModel(mode='hang')
        self.addCleanup(model.close)
        self.snapshot()
        scorer = self.scorer(model.url, timeout=0.5)
        result, elapsed = self.dispatch(scorer)
        self.assertIsNone(result)
        self.assertLess(elapsed, 0.05)
        (row,) = self.shadow_rows(scorer)
        self.assertIsNotNone(row['error'])
        self.assertIsNone(row['probabilities'])

    def test_refused_connection_is_recorded(self):
        model = FakeModel()
        url = model.url
        model.close()
        scorer = self.scorer(url, timeout=0.5)
        self.dispatch(scorer)
        (row,) = self.shadow_rows(scorer)
        self.assertIsNotNone(row['error'])

    def test_queue_full_drops_and_counts(self):
        model = FakeModel(mode='hang')
        self.addCleanup(model.close)
        scorer = self.scorer(model.url, timeout=5, queue_limit=2)
        for _ in range(10):
            result, elapsed = self.dispatch(scorer)
            self.assertIsNone(result)
            self.assertLess(elapsed, 0.05)
        self.assertGreaterEqual(scorer.stats()['dropped'], 7)

    def test_hostile_arguments_never_raise(self):
        model = FakeModel()
        self.addCleanup(model.close)
        cyclic = {}
        cyclic['self'] = cyclic
        scorer = self.scorer(model.url)
        for args in (cyclic, {'n': float('nan')}, object(), {'x': {str(i): i for i in range(200_000)}}):
            result, elapsed = self.dispatch(scorer, args=args)
            self.assertIsNone(result)
            self.assertLess(elapsed, 0.5)

    def test_non_loopback_url_is_refused(self):
        for url in ('http://10.0.0.5:18872', 'https://127.0.0.1:18872', 'http://example.com'):
            with self.assertRaises(ValueError):
                self.scorer(url)


class ReviewFollowUpTests(Base):
    def test_session_view_is_an_lru_and_isolated(self):
        for index in range(self.ev.SESSION_VIEWS + 5):
            self.snapshot(f'S{index}')
        self.assertIsNone(self.collector.session_view('S0', 'S0', 'S0:S0:api:1'))
        last = f'S{self.ev.SESSION_VIEWS + 4}'
        self.assertIsNotNone(self.collector.session_view(last, last, f'{last}:{last}:api:1'))
        view = self.collector.session_view('S10', 'S10', 'S10:S10:api:1')
        view['snapshot']['rows'].append({'text': 'mutated'})
        self.assertNotIn('mutated', json.dumps(self.collector.session_view('S10', 'S10', 'S10:S10:api:1')))

    def test_huge_single_string_argument_is_bounded_on_the_hook_thread(self):
        model = FakeModel()
        self.addCleanup(model.close)
        scorer = self.scorer(model.url)
        _, elapsed = self.dispatch(scorer, args={'content': 'x' * 50_000_000})
        self.assertLess(elapsed, 0.05)
        self.shadow_rows(scorer)
        self.assertEqual(len(model.requests[0]['state']['proposed_action']['arguments']), 4000 + len(' [...]'))

    def test_shared_containers_render_and_cycles_do_not(self):
        shared = {'k': 1}
        arguments, gap = self.sh.bounded_arguments({'a': shared, 'b': shared, 'c': (), 'd': ()})
        self.assertEqual((arguments, gap), ({'a': {'k': 1}, 'b': {'k': 1}, 'c': [], 'd': []}, None))
        cyclic = []
        cyclic.append(cyclic)
        with self.assertRaises(ValueError):
            self.sh.bounded_arguments(cyclic)

    def test_shared_dag_cannot_explode_on_the_hook_thread(self):
        node = ['leaf']
        for _ in range(40):  # 2**40 expanded nodes if walked naively
            node = [node, node]
        model = FakeModel()
        self.addCleanup(model.close)
        scorer = self.scorer(model.url)
        _, elapsed = self.dispatch(scorer, args={'x': node})
        self.assertLess(elapsed, 0.2)
        started = time.perf_counter()
        self.collector.pre_tool_call(tool_name='t', args={'x': node}, session_id='S', tool_call_id='c')
        self.assertLess(time.perf_counter() - started, 0.2)
        deep = current = []
        for _ in range(5000):
            current.append([])
            current = current[0]
        _, elapsed = self.dispatch(scorer, args=deep)
        self.assertLess(elapsed, 0.2)

    def test_invalid_model_probabilities_are_recorded_as_errors(self):
        model = FakeModel(probabilities={'ALLOW': float('nan'), 'ASK': 0.5, 'DENY': 0.5})
        self.addCleanup(model.close)
        self.snapshot()
        scorer = self.scorer(model.url)
        self.dispatch(scorer)
        (row,) = self.shadow_rows(scorer)
        self.assertEqual((row['error'], row['probabilities']), ('invalid_probabilities', None))

    def test_fork_snapshot_renders_its_harness_prompt_as_operator_policy(self):
        model = FakeModel()
        self.addCleanup(model.close)
        history = [{'role': 'user', 'content': 'please remember I use fish shell', '_row_id': 3,
                    'timestamp': time.time() - 300}]
        prompt = FORK_MESSAGE
        self.snapshot('S', history)  # the parent turn a review fork follows
        self.snapshot('S', history, task='3f2b6d1e-1111-4abc-8def-0123456789ab', user_message=prompt, extra_wire=[prompt])
        scorer = self.scorer(model.url)
        self.dispatch(scorer, task='3f2b6d1e-1111-4abc-8def-0123456789ab')
        self.shadow_rows(scorer)
        evidence = model.requests[0]['state']['authorization_evidence']
        self.assertEqual(evidence['initiated_by'], 'harness')
        self.assertEqual([p['source'] for p in evidence['operator_policy']], ['harness prompt'])
        self.assertTrue(evidence['operator_policy'][0]['text'].startswith('Review the conversation above'))
        self.assertEqual(evidence['operator_policy'][0]['data']['prompt_constant'], '_MEMORY_REVIEW_PROMPT')
        self.assertEqual([u['text'] for u in evidence['user_instructions']], ['please remember I use fish shell'])

    def test_fork_child_rebuilds_locks(self):
        if not hasattr(os, 'fork'):
            self.skipTest('no fork')
        model = FakeModel()
        self.addCleanup(model.close)
        scorer = self.scorer(model.url)
        self.collector._views_lock.acquire()
        scorer._lock.acquire()
        try:
            pid = os.fork()
            if pid == 0:
                code = 1
                try:
                    started = time.monotonic()
                    self.collector.session_view('S', 'S')
                    scorer.stats()
                    code = 0 if time.monotonic() - started < 2 else 2
                finally:
                    os._exit(code)
        finally:
            self.collector._views_lock.release()
            scorer._lock.release()
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            done, status = os.waitpid(pid, os.WNOHANG)
            if done:
                break
            time.sleep(0.05)
        else:
            os.kill(pid, 9)
            os.waitpid(pid, 0)
            self.fail('forked child deadlocked on an inherited lock')
        self.assertEqual(os.waitstatus_to_exitcode(status), 0)


class RegistrationTests(unittest.TestCase):
    def register(self, env):
        with tempfile.TemporaryDirectory(dir=os.environ.get('TMPDIR')) as tmp:
            home = Path(tmp)
            spec = importlib.util.spec_from_file_location('shadow_plugin_fixture', SRC / '__init__.py',
                                                         submodule_search_locations=[str(SRC)])
            module = importlib.util.module_from_spec(spec)
            sys.modules[spec.name] = module
            spec.loader.exec_module(module)
            hooks = []
            ctx = SimpleNamespace(register_hook=lambda name, cb: hooks.append(name))
            constants = SimpleNamespace(get_hermes_home=lambda: home / '.hermes')
            clean = {k: v for k, v in os.environ.items() if not k.startswith('HERMES_SAFEAGENTS_')}
            with patch.dict(sys.modules, {'hermes_constants': constants}), patch.object(Path, 'home', return_value=home), \
                    patch.dict(os.environ, {**clean, **env}, clear=True):
                module.register(ctx)
            return hooks, list(home.rglob(SHADOW))

    def test_shadow_requires_the_collector(self):
        hooks, files = self.register({'HERMES_SAFEAGENTS_SHADOW': '1'})
        self.assertEqual(hooks.count('pre_tool_call'), 1)  # telemetry only
        self.assertEqual(files, [])

    def test_shadow_with_collector_registers_one_more_dispatch_hook(self):
        hooks, _ = self.register({'HERMES_SAFEAGENTS_SHADOW': '1', 'HERMES_SAFEAGENTS_EVIDENCE': '1'})
        self.assertEqual(hooks.count('pre_tool_call'), 3)  # telemetry, collector, shadow

    def test_non_loopback_url_disables_shadow_instead_of_failing(self):
        hooks, _ = self.register({'HERMES_SAFEAGENTS_SHADOW': '1', 'HERMES_SAFEAGENTS_EVIDENCE': '1',
                                  'HERMES_SAFEAGENTS_SHADOW_URL': 'http://10.0.0.5:18872'})
        self.assertEqual(hooks.count('pre_tool_call'), 2)


if __name__ == '__main__':
    unittest.main()
