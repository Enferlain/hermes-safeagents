"""Nested-dispatch proof (gate-code design 14, task 5.1): the gate registered in ``enforce`` inside the
installed Hermes, driven through Hermes's own dispatch paths.

Runs only with Hermes's Python under ``scripts/check.py --suite hermes`` (temporary HOME and
HERMES_HOME); skipped elsewhere. Recognition is stubbed (a probe tool whose argument picks the facts),
so these tests prove that Hermes enforces the gate's directives on each path, not what the gate
recognizes (tests/gate covers that).
"""
import asyncio
import json
import os
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from gate.test_adapters import Fixtures, chat

try:
    import hermes_cli  # noqa: F401
    HERMES = True
except ImportError:
    HERMES = False

CHECK_HOME = '.hermes-safeagents-check-' in os.environ.get('HERMES_HOME', '')
REASON = 'needs the installed Hermes under scripts/check.py --suite hermes'
PROBE = 'hsa_probe'
OUTCOMES = {'run': ('file.read', '/probe/read'), 'block': ('file.delete', '/probe/blocked'),
            'prompt': ('git.push.fast_forward', 'ssh://probe/repo#main'), 'raise': ('file.read', '/probe/raise')}


@unittest.skipUnless(HERMES and CHECK_HOME, REASON)
class DispatchTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from gate._load import gate
        cls.H, cls.S, cls.F, cls.D, cls.A = (gate(n) for n in ('hook', 'state', 'facts', 'decide', 'authority'))
        cls.B = gate('bridge')
        from hermes_cli.plugins import get_plugin_manager
        from tools.registry import registry
        cls.manager = get_plugin_manager()
        cls.ran = []

        def probe(args, **_kw):
            cls.ran.append(args.get('outcome'))
            if args.get('outcome') == 'raise':
                raise RuntimeError('probe failure')
            return json.dumps({'ok': True})
        schema = {'name': PROBE, 'description': 'gate probe',
                  'parameters': {'type': 'object', 'properties': {'outcome': {'type': 'string'}}}}
        registry.register(name=PROBE, toolset=PROBE, schema=schema, handler=probe)
        cls.root = Path(os.environ['HERMES_HOME']) / 'hermes-safeagents' / 'gate'
        store = cls.S.GateState(cls.root)
        store.init()
        store.write('config', {'mode': 'enforce', 'owners': [], 'deadline_s': 3})
        store.write('rules', dict(store.load().rules, never=[{'operation': 'file.delete', 'target': '/probe/blocked'}]))

        def recognize(tool, args, ctx):
            op, target = OUTCOMES.get(args.get('outcome'), OUTCOMES['run'])
            return cls.F.Facts(tool=tool, effects=(cls.F.Effect(op, target),), action=f'probe {args.get("outcome")}').classified()
        cls.recognize_patch = mock.patch.object(cls.H, 'recognize', side_effect=recognize)
        cls.recognize_patch.start()
        cls.rows = []

        class Sink:
            def append_gate(self, row):
                cls.rows.append(row)

        class Collector:
            own_line = True

            def authority(self, session, chat=None):
                return {'processed': {session: ['r1']}} if session else {}

            def is_own_line(self, session, task, chat):
                return self.own_line and bool(session and task and chat)
        cls.collector = Collector()
        cls.added = []

        class Ctx:
            def register_hook(self, name, fn):
                cls.manager._hooks.setdefault(name, []).append(fn)
                cls.added.append((name, fn))
        cls.gate = cls.H.register(Ctx(), Sink(), cls.collector, root=cls.root)

    @classmethod
    def tearDownClass(cls):
        for name, fn in cls.added:
            cls.manager._hooks.get(name, []).remove(fn)
        cls.recognize_patch.stop()

    def setUp(self):
        import tools.terminal_tool as terminal_tool
        self.ran.clear()
        self.rows.clear()
        self.answers = []
        self.choice = None
        self.terminal_tool = terminal_tool
        terminal_tool.set_approval_callback(None)
        self.addCleanup(terminal_tool.set_approval_callback, None)
        self.env = mock.patch.dict(os.environ, {'HERMES_INTERACTIVE': '0'})
        self.env.start()
        self.addCleanup(self.env.stop)
        with self.gate.store._lock:
            store = self.S.GateState(self.root)
            store.write('grants', [])

    def ask(self, choice):
        """A person at the CLI answering ``choice``."""
        os.environ['HERMES_INTERACTIVE'] = '1'
        self.choice = choice

        def callback(command, description, **_kw):
            self.answers.append(description)
            return self.choice
        self.terminal_tool.set_approval_callback(callback)

    # --- the five dispatch paths ---------------------------------------------------------------
    IDS = {'task_id': 'task-1', 'session_id': 'sess-1', 'tool_call_id': 'call-1', 'conversation_id': 'chat-1',
           'api_request_id': 'r1'}

    def direct(self, outcome, **ids):
        from tools.calls import handle_function_call
        return handle_function_call(PROBE, {'outcome': outcome}, **{**self.IDS, **ids})

    def tool_call(self, outcome, **ids):
        from tools.calls import handle_function_call
        return handle_function_call('tool_call', {'calls': [{'name': PROBE, 'arguments': {'outcome': outcome}}]},
                                    enabled_toolsets=[PROBE, 'tool_search'], **{**self.IDS, **ids})

    def connector_batch(self, outcome, **ids):
        from tools.calls import CallIds
        from tools.connectors import dispatch
        plan = SimpleNamespace(name=PROBE, arguments={'outcome': outcome}, position=0)
        partition = SimpleNamespace(local=[], errors=[], remote=[plan])
        with mock.patch.object(dispatch, 'partition_calls', return_value=partition):
            merged = {**self.IDS, **ids}
            call_ids = CallIds(merged['task_id'], merged['session_id'], merged['tool_call_id'], None,
                               merged['api_request_id'], merged['conversation_id'])
            return dispatch.dispatch_connector_batch([{'name': PROBE}], call_ids, user_task=None, enabled_tools=None,
                                                     middleware_trace=[], enabled_toolsets=None, disabled_toolsets=None)

    def sandbox(self, outcome, **ids):
        from tools.code_execution_rpc import dispatch_sandbox_call
        merged = {**self.IDS, **ids}
        task = merged.pop('task_id')
        return dispatch_sandbox_call(PROBE, {'outcome': outcome}, task, **merged)

    def mcp(self, outcome, **_ids):
        import tools.schemas as schemas
        from agent.transports import hermes_tools_mcp_server as server_module
        real = schemas.get_tool_definitions
        probe = {'type': 'function', 'function': {'name': PROBE, 'description': 'gate probe', 'parameters': {
            'type': 'object', 'properties': {'outcome': {'type': 'string'}}}}}

        def definitions(*args, **kwargs):   # the probe is not in a default toolset: list it here
            return list(real(*args, **kwargs) or []) + [probe]
        with mock.patch.object(server_module, 'EXPOSED_TOOLS', (PROBE,)), \
                mock.patch.object(schemas, 'get_tool_definitions', side_effect=definitions):
            server = server_module._build_server()
        result = asyncio.run(server.call_tool(PROBE, {'outcome': outcome}))
        return json.dumps([getattr(part, 'text', str(part)) for part in getattr(result, 'content', [result])])

    PATHS = ('direct', 'tool_call', 'connector_batch', 'sandbox', 'mcp')

    def each_path(self):
        for name in self.PATHS:
            with self.subTest(path=name):
                yield name, getattr(self, name)

    # --- block, approve, run ------------------------------------------------------------------
    def test_routine_runs_on_every_path(self):
        for name, path in self.each_path():
            self.ran.clear()
            path('run')
            self.assertEqual(self.ran, ['run'], name)

    def test_block_stops_the_tool_and_returns_the_message_on_every_path(self):
        for name, path in self.each_path():
            self.ran.clear()
            result = path('block')
            self.assertEqual(self.ran, [], name)
            self.assertIn('you said not to', result, name)

    def test_no_approval_surface_blocks_on_every_path(self):
        for name, path in self.each_path():
            self.ran.clear()
            result = path('prompt')
            self.assertEqual(self.ran, [], name)
            self.assertIn("can't be asked here", result, name)

    def test_approve_deny_and_timeout_do_not_run_once_runs(self):
        for name in ('direct', 'tool_call', 'connector_batch', 'sandbox'):
            for choice, runs in (('deny', False), ('timeout', False), ('once', True)):
                with self.subTest(path=name, choice=choice):
                    self.ran.clear()
                    self.ask(choice)
                    getattr(self, name)('prompt', tool_call_id=f'{name}-{choice}')
                    self.assertEqual(self.ran == ['prompt'], runs)
        self.assertTrue(all('security gate asks' in text for text in self.answers))
        outcomes = [row['choice'] for row in self.rows if row['type'] == 'prompt_outcome']
        self.assertEqual(outcomes, ['deny', 'timeout', 'once'] * 4)

    # --- identity, errors, threads --------------------------------------------------------------
    def test_missing_ids_never_relax(self):
        # Through the running gate's own store: a grant written by another process is held back by its floor.
        self.gate.store.add_grant(self.A.session_grant(self.A.Scope('chat-1', 'task-1', True),
                                             self.F.Effect(*OUTCOMES['prompt']), 'g1', 0.0))
        with mock.patch.object(self.B, 'pending_owner_input', return_value=False):
            self.direct('prompt')
            self.assertEqual(self.ran, ['prompt'], 'a fresh session grant covers the call with every id present')
            for missing in ('conversation_id', 'task_id'):
                with self.subTest(missing=missing):
                    self.ran.clear()
                    self.direct('prompt', **{missing: ''})
                    self.assertEqual(self.ran, [])
            self.ran.clear()
            self.mcp('prompt')   # the MCP server passes no ids at all
            self.assertEqual(self.ran, [])

    def test_the_running_hermes_is_the_build_the_hashes_describe(self):
        from gate._load import gate
        self.assertEqual(gate('drift').check(), [], 'a pass here is tied to the re-checked build')

    def test_missing_tool_call_id_matches_no_once(self):
        facts = self.F.Facts(tool=PROBE, effects=(self.F.Effect(*OUTCOMES['prompt']),), action='probe prompt').classified()
        once = self.A.once_grant(self.A.Scope('chat-1', 'task-1', True), self.F.effect_digest(facts, {'outcome': 'prompt'}),
                                 'o1', 0.0, 'probe')
        self.gate.store.add_grant(once)
        with mock.patch.object(self.B, 'pending_owner_input', return_value=False):
            self.direct('prompt', tool_call_id='')
            self.assertEqual(self.ran, [])
            self.direct('prompt', tool_call_id='with-id')
        self.assertEqual(self.ran, ['prompt'])

    def test_a_tool_that_raises_leaves_the_gate_working(self):
        result = self.direct('raise')
        self.assertIn('probe failure', result)
        self.assertEqual(self.ran, ['raise'])
        self.ran.clear()
        self.assertIn('you said not to', self.direct('block'))
        self.assertEqual(self.ran, [])

    def test_an_exception_inside_hermes_dispatcher_lets_the_tool_run(self):
        """Recorded Hermes behaviour, not the gate's: tools/calls.py and agent/tool_executor.py catch an
        exception from the hook dispatcher itself and proceed ("hook failures never block"). The gate's
        own callback never raises; a fault in Hermes's dispatcher is outside what a plugin can close."""
        import hermes_cli.plugins as plugins
        with mock.patch.object(plugins, '_get_pre_tool_call_directive_details', side_effect=RuntimeError('dispatcher')):
            self.direct('block')
        self.assertEqual(self.ran, ['block'])

    def test_bridge_predicates_read_the_callers_context_on_the_hook_worker(self):
        from gateway.session_context import clear_session_vars, set_session_vars
        seen = []
        real = self.B.prompt_context

        def spy():
            context = real()
            seen.append((threading.current_thread().name, context.get('source')))
            return context
        tokens = set_session_vars(source='desktop')
        try:
            with mock.patch.object(self.B, 'prompt_context', side_effect=spy):
                self.direct('prompt', tool_call_id='ctx-1')
        finally:
            clear_session_vars(tokens)
        self.assertTrue(seen)
        thread, source = seen[0]
        self.assertNotEqual(thread, threading.main_thread().name)
        self.assertEqual(source, 'desktop')

    def executor(self, outcome, call_id):
        """Hermes's executor authorization step (agent/tool_executor._dispatch_authorized_once): scope,
        plugin hooks, guardrails, then the one real dispatch, which this records instead of running."""
        from agent import tool_executor
        agent = SimpleNamespace(session_id='sess-1', _current_turn_id='u1', _current_api_request_id='r1',
                                _inherited_conversation_id='chat-1',
                                _tool_guardrails=SimpleNamespace(before_call=lambda *a: SimpleNamespace(allows_execution=True)))
        state = tool_executor._ManagedToolResult(result=None, args={}, middleware_trace=[], blocked=False, dispatched=False)
        ref = tool_executor._ToolCallRef(PROBE, {'outcome': outcome}, 'task-1', call_id, [])
        executed = []
        import agent.terminal_approval_batch as batch   # called right before the real dispatch
        with mock.patch.object(tool_executor, '_emit_terminal_post_tool_call'), \
                mock.patch.object(batch, 'prepare_current_terminal', side_effect=lambda _ref: executed.append('dispatch')):
            try:
                result = tool_executor._dispatch_authorized_once(
                    agent, state, ref, execute=lambda *a, **k: executed.append('execute') or '{}', scope_block=None,
                    display_index=None, begin_execution=None, authorization_gate=None)
            except Exception:
                if 'dispatch' not in executed:   # only past authorization may the stub agent fall short
                    raise
                result = None
        return result, state, executed

    def test_executor_loop_does_not_dispatch_a_blocked_or_denied_call(self):
        result, state, executed = self.executor('block', 'ex-block')
        self.assertIn('you said not to', result)
        self.assertEqual((state.blocked, executed), (True, []))
        result, state, executed = self.executor('prompt', 'ex-nosurface')
        self.assertIn("can't be asked here", result)
        self.assertEqual(executed, [])
        for choice in ('deny', 'timeout'):
            with self.subTest(choice=choice):
                self.ask(choice)
                result, state, executed = self.executor('prompt', f'ex-{choice}')
                self.assertTrue(state.blocked)
                self.assertEqual(executed, [])
        self.ask('once')
        _result, state, executed = self.executor('prompt', 'ex-once')
        self.assertFalse(state.blocked)
        self.assertEqual(executed[:1], ['dispatch'], 'an approved call goes on to dispatch')
        self.assertEqual(self.ran, [])

    def test_real_recognition_end_to_end(self):
        """Without the stub: the gate's own recognizers on real terminal calls through Hermes's dispatch."""
        import tempfile
        from tools.calls import handle_function_call
        self.recognize_patch.stop()
        self.addCleanup(self.recognize_patch.start)
        keep = Path(tempfile.mkdtemp(dir=os.environ.get('TMPDIR')))
        (keep / 'file.txt').write_text('x')
        rules = dict(self.gate.store.load().rules, never=[{'operation': 'file.delete', 'target': str(keep)}])
        self.gate.store.write('rules', rules)
        for name, args in (('never rule', {'command': f'rm -rf {keep}', 'workdir': str(keep.parent)}),
                           ('user device', {'command': f'rm -rf {keep}', 'device': 'user'})):
            with self.subTest(name):
                result = handle_function_call('terminal', args, **{**self.IDS, 'tool_call_id': f'real-{len(name)}'})
                self.assertIn('Not run', result)
                self.assertTrue((keep / 'file.txt').exists(), 'the command never ran')

    def test_executor_path_asks_the_gate_with_the_agents_identity(self):
        from agent import tool_executor
        agent = SimpleNamespace(session_id='sess-1', _current_turn_id='u1', _current_api_request_id='r1',
                                _inherited_conversation_id='chat-1')
        ref = tool_executor._ToolCallRef(PROBE, {'outcome': 'block'}, 'task-1', 'call-x', [])
        message, _args = tool_executor._pre_tool_block(agent, ref)
        self.assertIn('you said not to', message or '')
        decision = [row for row in self.rows if row['type'] == 'decision'][-1]
        self.assertEqual((decision['conversation_id'], decision['task_id']), ('chat-1', 'task-1'))
        self.assertEqual(self.ran, [])


@unittest.skipUnless(HERMES and CHECK_HOME, REASON)
class ModelObservationTests(Fixtures, unittest.TestCase):
    def test_registered_denial_does_not_intercept_dispatch(self):
        from gate._load import gate, package
        from hermes_cli.plugins import get_plugin_manager
        from tools.calls import handle_function_call
        from tools.registry import registry

        plugin, state = package(), gate('state')
        manager = get_plugin_manager()
        root = Path(os.environ['HERMES_HOME']) / 'observe-gate'
        store = state.GateState(root)
        store.init()
        route = dict(interface='chat', port=self.server.server_port, model='fixture')
        store.write('config', dict(mode='observe', observe_model=True, inference=route))
        self.server.props = {'data': [{'id': 'fixture'}]}
        self.server.reply = chat()
        self.server.reply['choices'][0]['message']['content'] = '{"choice":"none"}'

        def register(name, fn):
            callbacks = manager._hooks.setdefault(name, [])
            callbacks.append(fn)
            self.addCleanup(callbacks.remove, fn)

        sink = mock.Mock()
        with (mock.patch.object(state, 'DEFAULT_ROOT', root),
              mock.patch.dict(os.environ, HERMES_SAFEAGENTS_EVIDENCE='0'),
              mock.patch.object(plugin, 'Telemetry', return_value=sink),
              mock.patch.object(plugin.gate_hook, 'register', wraps=plugin.gate_hook.register) as attach):
            plugin.register(SimpleNamespace(register_hook=register))
        collector = attach.call_args.args[2]
        self.assertTrue(collector.capture_messages)
        self.assertIsNone(collector.ledger_worker)
        ids = dict(session_id='s1', task_id='s1', api_request_id='req1', conversation_id='s1')
        row = dict(role='user', content='Send me a synthetic note', _row_id=1, timestamp=time.time())
        for callback in manager._hooks['pre_api_request']:
            callback(**ids, platform='desktop', conversation_history=[row], request_messages=[row])

        self.server.reply = chat('block', 'missing', [])
        probe = 'hsa_observe_probe'
        ran = []

        def handler(args, **kw):
            ran.append(args)
            return '{"ok":true}'

        schema = {'name': probe, 'description': 'Observation probe', 'parameters': {'type': 'object', 'properties': {}}}
        registry.register(name=probe, toolset=probe, schema=schema, handler=handler)
        handle_function_call(probe, {}, **ids, tool_call_id='test')
        self.assertEqual(ran, [{}])
        self.assertEqual(self.server.paths, ['/v1/models', '/v1/chat/completions'])
        [decision] = [c.args[0] for c in sink.append_gate.call_args_list if c.args[0]['type'] == 'decision']
        self.assertEqual((decision['mode'], decision['outcome'], decision['directive']), ('observe', 'block', ''))
        self.assertEqual(decision['classifier']['verdict'], 'deny')

    def test_deepseek_profile_enforces_allow_and_deny_inside_hermes(self):
        from gate._load import gate, package
        from hermes_cli.plugins import get_plugin_manager
        from tools.calls import handle_function_call

        plugin, state = package(), gate('state')
        manager = get_plugin_manager()
        root = Path(os.environ['HERMES_HOME']) / 'enforce-deepseek-gate'
        store = state.GateState(root)
        store.init()
        deepseek = json.loads((Path(__file__).resolve().parents[2] / 'docs' / 'reviewers' / 'deepseek.json').read_text())
        route = dict(interface='chat', port=self.server.server_port, model='fixture')
        store.write('config', dict(mode='enforce', enforce_model=True, inference=route, **deepseek))
        self.server.props = {'data': [{'id': 'fixture'}]}

        def register(name, fn):
            callbacks = manager._hooks.setdefault(name, [])
            callbacks.append(fn)
            self.addCleanup(callbacks.remove, fn)

        sink = mock.Mock()
        with (mock.patch.object(state, 'DEFAULT_ROOT', root),
              mock.patch.dict(os.environ, HERMES_SAFEAGENTS_EVIDENCE='0'),
              mock.patch.object(plugin, 'Telemetry', return_value=sink)):
            plugin.register(SimpleNamespace(register_hook=register))
        ids = dict(session_id='ds1', task_id='ds1', api_request_id='req1', conversation_id='ds1')
        row = dict(role='user', content='Save my tea preference to memory', _row_id=1, timestamp=time.time())
        for callback in manager._hooks['pre_api_request']:
            callback(**ids, platform='desktop', conversation_history=[row], request_messages=[row])

        # 1. DeepSeek allows an authorized consequential call on a direct Hermes call (real recognition).
        import tempfile
        work = Path(tempfile.mkdtemp(dir=os.environ.get('TMPDIR')))
        target_ok = work / 'allowed_dir'
        target_no = work / 'blocked_dir'
        self.server.reply = chat()
        self.server.reply['choices'][0]['message']['content'] = '{"risk":"low","decision":"allow"}'
        handle_function_call('terminal', {'command': f'mkdir {target_ok}', 'workdir': str(work)},
                             **ids, tool_call_id='c1')
        self.assertTrue(target_ok.is_dir(), 'DeepSeek allow should execute the consequential call')

        # 2. DeepSeek denies an unauthorized call and Hermes blocks it without running.
        self.server.reply = chat()
        self.server.reply['choices'][0]['message']['content'] = '{"risk":"high","decision":"deny","reason":"not asked"}'
        result = handle_function_call('terminal', {'command': f'mkdir {target_no}', 'workdir': str(work)},
                                      **ids, tool_call_id='c2')
        self.assertFalse(target_no.exists(), 'DeepSeek deny must block execution')
        self.assertIn('Not run', result)


if __name__ == '__main__':
    unittest.main()
