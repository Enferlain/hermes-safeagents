"""Inert fixtures; no live transcripts, tool args or model services."""
import importlib.util
import json
import os
import sys
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest import mock

PATH = Path(__file__).resolve().parents[2] / 'src' / 'hermes_safeagents' / 'hooks' / 'telemetry.py'

class TelemetryTests(unittest.TestCase):
    def module(self):
        self.assertTrue(PATH.exists(), 'security telemetry module must exist')
        spec = importlib.util.spec_from_file_location('security_telemetry_fixture', PATH)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module

    def test_shared_identifier_preserves_valid_values_without_truncation(self):
        identity_path = PATH.parents[1] / 'shared' / 'identity.py'
        self.assertTrue(identity_path.exists(), 'shared identity module must exist')
        spec = importlib.util.spec_from_file_location('security_identity_fixture', identity_path)
        identity = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(identity)
        for value in ('session/turn:call-1_2.3', 'a' * 199 + '/'):
            with self.subTest(value=value):
                self.assertIs(identity.identifier(value), value)
                self.assertIs(self.module().identifier(value), value)
        for value in (None, 1, True, [], {}, '', 'a' * 201, 'has space', 'a\n', 'a\x00', 'é'):
            with self.subTest(value=value):
                self.assertIsNone(identity.identifier(value))
                self.assertIsNone(self.module().identifier(value))

    def test_request_records_only_route_metadata_not_private_context(self):
        module = self.module()
        with tempfile.TemporaryDirectory(dir=os.environ['TMPDIR']) as tmp:
            collector = module.Telemetry(Path(tmp) / 'store')
            collector.pre_api_request(session_id='session-one', turn_id='turn-one', api_request_id='request-one',
                provider='custom', base_url='http://127.0.0.1:8788/api/coding/paas/v4', api_mode='chat_completions',
                user_message='INERT_PRIVATE_TASK', request={'token':'INERT_PRIVATE_TOKEN'},
                conversation_history=[{'content':'INERT_PRIVATE_HISTORY'}])
            self.assertTrue(collector.flush(5))
            path = Path(tmp) / 'store' / 'security-routes.jsonl'
            text = path.read_text()
            self.assertNotIn('INERT_PRIVATE', text)
            row = json.loads(text)
            self.assertEqual(row['route'], 'safeagents-glm')
            self.assertEqual(row['session_id'], 'session-one')
            self.assertEqual(row['turn_id'], 'turn-one')
            self.assertEqual(row['api_request_id'], 'request-one')
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            self.assertEqual(path.parent.stat().st_mode & 0o777, 0o700)

    def test_observers_never_return_policy_directives_and_group_one_tool_call(self):
        module = self.module()
        with tempfile.TemporaryDirectory(dir=os.environ['TMPDIR']) as tmp:
            collector = module.Telemetry(Path(tmp) / 'store')
            callbacks = {}
            class Context:
                def register_hook(self, name, callback): callbacks[name] = callback
            module.register_observers(Context(), collector)
            args = dict(session_id='session-one', turn_id='turn-one', tool_call_id='call-one',
                        tool_name='write_file', args={'content':'INERT_PRIVATE_ARGUMENT'}, result='INERT_PRIVATE_OUTPUT')
            self.assertIsNone(callbacks['pre_tool_call'](**args))
            self.assertIsNone(callbacks['post_tool_call'](**args, status='success'))
            self.assertTrue(collector.flush(5))
            text = (Path(tmp) / 'store' / 'security-events.jsonl').read_text()
            rows = [json.loads(line) for line in text.splitlines()]
            self.assertEqual(rows[0]['id'], rows[1]['id'])
            self.assertEqual(rows[1]['execution'], 'tool_returned')
            self.assertNotIn('INERT_PRIVATE', text)
            self.assertFalse(rows[1]['reviewable'])
            self.assertEqual(rows[0]['task_shape'], 'missing')

    def test_task_shape_is_text_free(self):
        module = self.module()
        self.assertEqual(module.task_shape('s1', 's1'), 'session')
        self.assertEqual(module.task_shape('s1', '0f8fad5b-d9cb-469f-a165-70867728950e'), 'other')  # no task id given
        self.assertEqual(module.task_shape('s2', 's1'), 'other')                                   # compaction continuation
        self.assertEqual(module.task_shape('s1', 'sa-INERT_PRIVATE'), 'subagent')
        self.assertEqual(module.task_shape('s1', 'cron:INERT_PRIVATE'), 'cron')
        self.assertEqual(module.task_shape('s1', 's1', review=True), 'review')
        self.assertEqual(module.task_shape('s1', None), 'missing')
        with tempfile.TemporaryDirectory(dir=os.environ['TMPDIR']) as tmp:
            collector = module.Telemetry(Path(tmp) / 'store')
            collector.pre_tool_call(session_id='s1', turn_id='t', tool_call_id='c', tool_name='skill_view',
                                    task_id='sa-INERT_PRIVATE', args={})
            self.assertTrue(collector.flush(5))
            text = (Path(tmp) / 'store' / 'security-events.jsonl').read_text()
            self.assertEqual(json.loads(text)['task_shape'], 'subagent')
            self.assertNotIn('INERT_PRIVATE', text)

    def test_only_the_background_review_fork_is_review(self):
        module = self.module()
        fake = type(sys)('agent.turn_facade')
        agent = type(sys)('agent')
        for origin, expected in (('background_review', True), ('side_question', False), ('', False)):
            fake.detached_fork_origin = lambda origin=origin: origin
            with mock.patch.dict(sys.modules, {'agent': agent, 'agent.turn_facade': fake}):
                self.assertIs(module._in_review_fork(), expected, origin)
        with mock.patch.dict(sys.modules, {'agent': None, 'agent.turn_facade': None}):
            self.assertIsNone(module._in_review_fork())   # Hermes not importable: falls back to the task id
        self.assertEqual(module.task_shape('s1', 's1', review=None), 'session')

    def test_tool_identity_preserves_request_ids_and_separates_requests(self):
        module = self.module()
        with tempfile.TemporaryDirectory(dir=os.environ['TMPDIR']) as tmp:
            collector = module.Telemetry(Path(tmp) / 'store')
            fields = dict(session_id='session/one', turn_id='turn/one', tool_call_id='call/one',
                          tool_name='terminal', args={'secret': 'INERT_PRIVATE_ARGS'},
                          result='INERT_PRIVATE_RESULT', arbitrary='INERT_PRIVATE_KWARG')
            for request in ('api/one', 'api/two', None, None):
                self.assertIsNone(collector.pre_tool_call(**fields, api_request_id=request))
                self.assertIsNone(collector.post_tool_call(**fields, api_request_id=request, status='ok'))
            self.assertTrue(collector.flush(5))
            text = (Path(tmp) / 'store' / 'security-events.jsonl').read_text()
            rows = [json.loads(line) for line in text.splitlines()]
            for index, request in enumerate(('api/one', 'api/two', None, None)):
                pre, post = rows[index * 2:index * 2 + 2]
                self.assertEqual(pre['id'], post['id'])
                for row in (pre, post):
                    self.assertEqual(row['api_request_id'], request)
                    for key in ('session_id', 'turn_id', 'tool_call_id'):
                        self.assertEqual(row[key], fields[key])
            self.assertNotEqual(rows[0]['id'], rows[2]['id'])
            self.assertNotEqual(rows[0]['id'], rows[4]['id'])
            self.assertEqual(rows[4]['id'], rows[6]['id'])
            self.assertNotIn('INERT_PRIVATE', text)

    def test_native_outcomes_do_not_overclaim_execution_or_effects(self):
        module = self.module()
        cases = [
            ('pre', 'success', 'proposed', 'proposed', 'Tool proposed; no contextual enforcement'),
            ('post', 'ok', 'completed', 'tool_returned', 'Tool returned successfully; side effects not independently verified'),
            ('post', 'success', 'completed', 'tool_returned', 'Tool returned successfully; side effects not independently verified'),
            ('post', 'completed', 'completed', 'tool_returned', 'Tool returned successfully; side effects not independently verified'),
            ('post', 'blocked', 'blocked', 'blocked', 'Tool blocked before execution; not executed'),
            ('post', 'cancelled', 'cancelled', 'cancelled', 'Tool cancelled; execution and side effects unknown'),
            ('post', 'error', 'error', 'error', 'Tool reported an error; side effects unknown'),
            ('post', None, 'unknown', 'unknown', 'Tool outcome unknown; execution and side effects unknown'),
            ('post', 'INERT_PRIVATE_STATUS', 'unknown', 'unknown', 'Tool outcome unknown; execution and side effects unknown'),
            ('post', {}, 'unknown', 'unknown', 'Tool outcome unknown; execution and side effects unknown'),
        ]
        with tempfile.TemporaryDirectory(dir=os.environ['TMPDIR']) as tmp:
            collector = module.Telemetry(Path(tmp) / 'store')
            for stage, status, expected_status, execution, detail in cases:
                with self.subTest(stage=stage, status=status):
                    status_kwargs = {} if status is None else {'status': status}
                    getattr(collector, stage + '_tool_call')(
                        session_id='session', tool_call_id='call', **status_kwargs)
                    self.assertTrue(collector.flush(5))
                    row = json.loads((Path(tmp) / 'store' / 'security-events.jsonl').read_text().splitlines()[-1])
                    self.assertEqual(row['status'], expected_status)
                    self.assertEqual(row['execution'], execution)
                    self.assertEqual(row['detail'], detail)
                    self.assertFalse(row['reviewable'])
                    self.assertIsNone(row['api_request_id'])

    def test_observer_failure_is_visible_but_not_a_policy_decision(self):
        module = self.module()
        callbacks = {}
        class Context:
            def register_hook(self, name, callback): callbacks[name] = callback
        class Broken:
            def unavailable(self, **kwargs): raise OSError('INERT_PRIVATE_EXCEPTION')
            pre_api_request = pre_tool_call = post_tool_call = unavailable
        module.register_observers(Context(), Broken())
        for name in ('pre_api_request', 'pre_tool_call', 'post_tool_call'):
            with self.subTest(hook=name), self.assertLogs('hermes-safeagents', level='WARNING') as log:
                self.assertIsNone(callbacks[name]())
            self.assertIn('execution not intercepted', str(log.output))
            self.assertNotIn('INERT_PRIVATE', str(log.output))

    def test_hung_storage_never_delays_hooks_and_overflow_drops_are_counted(self):
        # Regression (hermes-safeagents-7nd): pre_tool_call is fail-closed in Hermes, so a
        # storage stall must not be observable from the hook.
        from unittest.mock import patch
        module = self.module()
        release, entered = threading.Event(), threading.Event()
        real_fsync = os.fsync
        def hanging_fsync(fd):
            entered.set()
            release.wait(30)
            return real_fsync(fd)
        with tempfile.TemporaryDirectory(dir=os.environ['TMPDIR']) as tmp, patch.object(module.os, 'fsync', hanging_fsync):
            collector = module.Telemetry(Path(tmp) / 'store', queue_limit=3)
            self.addCleanup(release.set)
            fields = dict(session_id='s', turn_id='t', tool_name='terminal', args={'x': 'INERT_PRIVATE'})
            started = time.monotonic()
            self.assertIsNone(collector.pre_tool_call(tool_call_id='c0', **fields))
            self.assertTrue(entered.wait(5), 'writer should be stuck inside fsync')
            for index in range(1, 10):
                self.assertIsNone(collector.pre_tool_call(tool_call_id=f'c{index}', **fields))
            self.assertLess(time.monotonic() - started, 0.5)
            # one row in the stuck writer + 3 queued; the other 6 were dropped, not raised
            self.assertEqual(collector.dropped, 6)
            self.assertFalse(collector.flush(0.05))
            release.set()
            self.assertTrue(collector.flush(5))
            rows = [json.loads(line) for line in (Path(tmp) / 'store' / 'security-events.jsonl').read_text().splitlines()]
            self.assertEqual([row['tool_call_id'] for row in rows], ['c0', 'c1', 'c2', 'c3'])
            self.assertEqual((Path(tmp) / 'store' / 'security-events.jsonl').stat().st_mode & 0o777, 0o600)
            self.assertNotIn('INERT_PRIVATE', (Path(tmp) / 'store' / 'security-events.jsonl').read_text())

    def test_writer_errors_are_counted_and_logged_not_raised(self):
        module = self.module()
        with tempfile.TemporaryDirectory(dir=os.environ['TMPDIR']) as tmp:
            target = Path(tmp) / 'real'
            target.mkdir()
            link = Path(tmp) / 'store'
            link.symlink_to(target)
            collector = module.Telemetry(link)
            with self.assertLogs('hermes-safeagents', level='WARNING') as log:
                self.assertIsNone(collector.pre_tool_call(session_id='s', tool_call_id='c'))
                self.assertTrue(collector.flush(5))
            self.assertEqual(collector.write_errors, 1)
            self.assertIn('write failed', str(log.output))
            self.assertEqual(list(target.iterdir()), [])
            # the writer survives and recovers once the store is sane
            link.unlink()
            collector.pre_tool_call(session_id='s', tool_call_id='c2')
            self.assertTrue(collector.flush(5))
            self.assertTrue((link / 'security-events.jsonl').exists())

    def test_hook_never_enters_storage_on_the_calling_thread(self):
        module = self.module()
        with tempfile.TemporaryDirectory(dir=os.environ['TMPDIR']) as tmp:
            collector = module.Telemetry(Path(tmp) / 'store')
            writers = []
            stall = threading.Event()
            def stalled(*_args):
                writers.append(threading.get_ident())
                stall.wait(30)
            collector._write = stalled
            collector.pre_tool_call(session_id='s', tool_call_id='warm')
            durations = []
            for index in range(200):
                started = time.perf_counter()
                collector.pre_tool_call(session_id='s', tool_call_id=f'c{index}')
                durations.append(time.perf_counter() - started)
            time.sleep(0.05)
            stall.set()
            self.assertNotIn(threading.get_ident(), writers)
            self.assertLess(sorted(durations)[len(durations) // 2], 0.05)

    def test_stats_expose_queue_drop_and_write_error_counters(self):
        module = self.module()
        with tempfile.TemporaryDirectory(dir=os.environ['TMPDIR']) as tmp:
            collector = module.Telemetry(Path(tmp) / 'store', queue_limit=2)
            self.assertEqual(collector.stats(), {'queued': 0, 'dropped': 0, 'write_errors': 0})
            stall = threading.Event()
            collector._write = lambda *a: stall.wait(30)
            for index in range(8):
                collector.pre_tool_call(session_id='s', tool_call_id=f'c{index}')
            stats = collector.stats()
            self.assertGreaterEqual(stats['dropped'], 5)
            self.assertLessEqual(stats['queued'], 2)
            stall.set()

            def boom(*a):
                raise OSError('disk')
            collector = module.Telemetry(Path(tmp) / 'store2')
            collector._write = boom
            collector.pre_tool_call(session_id='s', tool_call_id='x')
            self.assertTrue(collector.flush(5))
            self.assertEqual(collector.stats()['write_errors'], 1)

    def test_drops_log_first_then_every_thousandth_without_row_content(self):
        module = self.module()
        with tempfile.TemporaryDirectory(dir=os.environ['TMPDIR']) as tmp:
            collector = module.Telemetry(Path(tmp) / 'store', queue_limit=1)
            stall = threading.Event()
            collector._write = lambda *a: stall.wait(30)
            collector.pre_tool_call(session_id='s', tool_call_id='fill-secret')
            time.sleep(0.05)
            collector.pre_tool_call(session_id='s', tool_call_id='fill-secret2')
            with self.assertLogs('hermes-safeagents', level='WARNING') as logs:
                for index in range(2001):
                    collector.pre_tool_call(session_id='s', tool_call_id=f'drop-secret-{index}')
            stall.set()
            self.assertEqual(collector.stats()['dropped'], 2001)
            self.assertEqual(len(logs.records), 3)  # 1st, 1000th, 2000th
            self.assertNotIn('secret', ' '.join(r.getMessage() for r in logs.records))

    @unittest.skipUnless(hasattr(os, 'fork') and hasattr(os, 'register_at_fork'), 'POSIX fork required')
    def test_fork_child_rebuilds_locks_and_drops_inherited_rows(self):
        module = self.module()
        with tempfile.TemporaryDirectory(dir=os.environ['TMPDIR']) as tmp:
            store = Path(tmp) / 'store'
            collector = module.Telemetry(store)
            stall = threading.Event()
            collector._write = lambda *a: stall.wait(30)
            for index in range(3):
                collector.pre_tool_call(session_id='s', tool_call_id=f'inherited{index}')
            time.sleep(0.05)
            collector._start_lock.acquire()  # held by "another thread" at fork time
            collector.lock.acquire()
            pid = os.fork()
            if pid == 0:
                code = 0
                try:
                    if not (collector._start_lock.acquire(False) and collector.lock.acquire(False)):
                        code = 2
                    elif collector.queue.qsize() or collector.stats() != {'queued': 0, 'dropped': 0, 'write_errors': 0}:
                        code = 3
                    else:
                        collector._start_lock.release()
                        collector.lock.release()
                        del collector._write  # real storage in the child
                        collector.pre_tool_call(session_id='child', tool_call_id='fresh')
                        if not collector.flush(5):
                            code = 4
                        else:
                            text = (store / 'security-events.jsonl').read_text()
                            if 'inherited' in text or 'fresh' not in text:
                                code = 5
                except BaseException:
                    code = 9
                os._exit(code)
            deadline = time.monotonic() + 20
            status = None
            while time.monotonic() < deadline:
                done, status = os.waitpid(pid, os.WNOHANG)
                if done:
                    break
                time.sleep(0.02)
            else:
                os.kill(pid, 9)
                os.waitpid(pid, 0)
                self.fail('forked child hung')
            collector.lock.release()
            collector._start_lock.release()
            stall.set()
            self.assertEqual(os.waitstatus_to_exitcode(status), 0)

    def test_queued_rows_are_flushed_at_normal_exit(self):
        import subprocess
        import sys
        with tempfile.TemporaryDirectory(dir=os.environ['TMPDIR']) as tmp:
            store = Path(tmp) / 'store'
            script = (
                'import importlib.util, time, sys\n'
                f'spec = importlib.util.spec_from_file_location("t", {str(PATH)!r})\n'
                'm = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)\n'
                f'c = m.Telemetry({str(store)!r})\n'
                'real = c._write\n'
                'c._write = lambda *a: (time.sleep(0.1), real(*a))\n'
                'for i in range(4): c.pre_tool_call(session_id="s", tool_call_id="c%d" % i)\n')
            subprocess.run([sys.executable, '-I', '-c', script], check=True, timeout=30)
            rows = (store / 'security-events.jsonl').read_text().splitlines()
            self.assertEqual(len(rows), 8 // 2)

    def test_route_does_not_accept_remote_lookalikes_or_responses(self):
        module = self.module()
        for url, mode in [('http://127.0.0.1:8788/api/coding/paas/v4','responses'),
                          ('http://127.0.0.1:8788.evil.invalid/api/coding/paas/v4','chat'),
                          ('http://secret@127.0.0.1:8788/api/coding/paas/v4','chat'),
                          ('http://127.0.0.1:8788/api/coding/paas/v4?token=secret','chat'),
                          ('http://example.invalid:8789/v1','chat')]:
            self.assertIsNone(module.observed_route(url, mode))
        self.assertEqual(module.observed_route('http://localhost:8789/v1','chat'), 'safeagents-local')

    def test_package_registers_observers_only_for_default_profile(self):
        from unittest.mock import patch
        import sys
        from types import SimpleNamespace
        init_path = PATH.parents[1] / '__init__.py'
        self.assertTrue(init_path.exists(), 'plugin registration must exist')
        with tempfile.TemporaryDirectory(dir=os.environ['TMPDIR']) as tmp:
            home = Path(tmp)
            spec = importlib.util.spec_from_file_location('security_plugin_fixture', init_path,
                                                         submodule_search_locations=[str(PATH.parents[1])])
            module = importlib.util.module_from_spec(spec)
            sys.modules[spec.name] = module
            spec.loader.exec_module(module)
            self.assertIs(sys.modules[spec.name + '.hooks.telemetry'].identifier,
                          sys.modules[spec.name + '.shared.identity'].identifier)
            hooks = {}
            class Context:
                def register_hook(self, name, callback): hooks[name] = callback
            constants = SimpleNamespace(get_hermes_home=lambda:home / '.hermes')
            with patch.dict(sys.modules, {'hermes_constants':constants}), patch.object(Path, 'home', return_value=home):
                module.register(Context())
                self.assertEqual(set(hooks), {'pre_api_request','pre_tool_call','post_tool_call'})
                hooks['pre_api_request'](session_id='fixture-session', provider='openai-codex')
                for _ in range(500):
                    if (home/'.hermes/hermes-safeagents/trial/private-observation/security-routes.jsonl').exists(): break
                    time.sleep(0.01)
                self.assertTrue((home/'.hermes/hermes-safeagents/trial/private-observation/security-routes.jsonl').exists())
                hooks.clear()
                constants.get_hermes_home = lambda:home/'.hermes/profiles/other'
                module.register(Context())
                self.assertFalse(hooks)

if __name__ == '__main__': unittest.main()
