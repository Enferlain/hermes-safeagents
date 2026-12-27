"""The integrated path (gate-decisions, tasks 3.3, 3.6, 4.3-4.5): recognition, authority and the
decision producing Hermes directives; prompt outcomes; once consumption; observe changing nothing."""
import importlib
import json
import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from gate._load import NAME, gate

A = gate('authority')
B = gate('bridge')
D = gate('decide')
F = gate('facts')
H = gate('hook')
R = gate('recognize')
S = gate('state')
EV = importlib.import_module(f'{NAME}.hooks.evidence')

DESKTOP = {'will_ask': True, 'platform': '', 'source': 'desktop', 'is_gateway': True, 'is_cli': True}
NOTE = {'action': 'add', 'target': 'user', 'content': 'likes tea'}


class Sink:
    def __init__(self):
        self.rows = []

    def append_gate(self, row):
        json.dumps(row)
        self.rows.append(row)

    def of(self, kind):
        return [row for row in self.rows if row['type'] == kind]


class Collector:
    """The two collector calls the gate makes, with controllable evidence."""

    def __init__(self):
        self.evidence = {'processed': {'s1': ['r1']}}
        self.own_line = True

    def authority(self, session, chat=None):
        return {'chat': chat or session, **self.evidence}

    def is_own_line(self, session, task, chat):
        return self.own_line and bool(session and task and chat)


class Ctx:
    def __init__(self):
        self.hooks = {}

    def register_hook(self, name, fn):
        self.hooks[name] = fn


class Base(unittest.TestCase):
    mode = 'enforce'

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=os.environ.get('TMPDIR'))
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.root = self.tmp / 'gate'
        setup = S.GateState(self.root)
        setup.init()
        setup.write('config', {'mode': self.mode, 'owners': [], 'deadline_s': 2})
        self.patches = [
            mock.patch.object(B, 'prompt_context', return_value=dict(DESKTOP)),
            mock.patch.object(B, 'pending_owner_input', return_value=False),
            mock.patch.object(B, 'cron_job_id', return_value=''),
            mock.patch.object(B, 'fork_origin', return_value=''),
            mock.patch.object(B, 'terminal_is_local', return_value=True),
            mock.patch.object(B, 'terminal_cwd', return_value=str(self.tmp)),
            mock.patch.object(B, 'pre_tool_call_plugins', return_value=['other_plugin']),
            mock.patch.object(gate('drift'), 'check', return_value=[]),
            mock.patch.object(B, 'hook_callback_timeout', return_value=30.0),
        ]
        for patch in self.patches:
            patch.start()
            self.addCleanup(patch.stop)
        self.sink, self.collector = Sink(), Collector()
        self.gate = H.Gate(self.sink, self.collector, S.GateState(self.root, floor=True), EV.redact)

    def call(self, tool='memory', args=None, **ids):
        kw = {'tool_name': tool, 'args': NOTE if args is None else args, 'session_id': 's1', 'task_id': 's1',
              'tool_call_id': 'c1', 'conversation_id': 'chat-1', 'api_request_id': 'r1', 'turn_id': 'u1'}
        kw.update(ids)
        return self.gate.pre_tool_call(**kw)

    def answer(self, directive, choice):
        self.gate.post_approval_response(pattern_key='plugin_rule:' + directive['rule_key'], choice=choice)


class RegistrationTests(unittest.TestCase):
    def test_off_registers_nothing_and_on_registers_three_hooks(self):
        with tempfile.TemporaryDirectory(dir=os.environ.get('TMPDIR')) as tmp:
            root = Path(tmp) / 'gate'
            ctx = Ctx()
            self.assertIsNone(H.register(ctx, Sink(), Collector(), root=root))   # absent config: off
            self.assertEqual(ctx.hooks, {})
            store = S.GateState(root)
            store.init()
            store.write('config', {'mode': 'observe', 'owners': [], 'deadline_s': 2})
            with mock.patch.object(gate('drift'), 'check', return_value=[]):
                self.assertIsNotNone(H.register(ctx, Sink(), Collector(), root=root))
            self.assertEqual(set(ctx.hooks), {'pre_tool_call', 'post_tool_call', 'post_approval_response'})

    def test_environment_does_not_change_the_mode(self):
        with tempfile.TemporaryDirectory(dir=os.environ.get('TMPDIR')) as tmp, \
                mock.patch.dict(os.environ, {'HERMES_SAFEAGENTS_GATE': 'enforce', 'HERMES_SAFEAGENTS_EVIDENCE': '1'}):
            self.assertEqual(H.configured_mode(Path(tmp) / 'gate'), 'off')


class EnforceTests(Base):
    def test_routine_call_runs_with_no_directive_and_is_only_counted(self):
        self.assertIsNone(self.call('terminal', {'command': 'ls'}))
        self.assertEqual(self.sink.of('decision'), [])

    def test_consequential_call_prompts_on_the_desktop(self):
        directive = self.call()
        self.assertEqual(directive['action'], 'approve')
        self.assertTrue(directive['rule_key'].startswith('hermes-safeagents:'))
        [record] = self.sink.of('decision')
        self.assertEqual((record['outcome'], record['fallback'], record['directive']),
                         ('prompt', 'model-unavailable', 'approve'))

    def test_each_prompt_has_a_unique_rule_key(self):
        self.assertNotEqual(self.call()['rule_key'], self.call(tool_call_id='c2')['rule_key'])

    def test_no_one_to_answer_blocks(self):
        with mock.patch.object(B, 'prompt_context', return_value={'will_ask': False}):
            directive = self.call()
        self.assertEqual(directive, {'action': 'block', 'message': D.MESSAGES[D.NO_ONE]})

    def test_never_rule_blocks_as_prohibited(self):
        rules = dict(self.gate.store.load().rules, never=[{'operation': 'memory.write', 'target': '*'}])
        self.gate.store.write('rules', rules)
        self.assertEqual(self.call()['action'], 'block')
        self.assertIn('you said not to', self.call()['message'])

    def test_oversight_block(self):
        target = Path(os.path.expanduser('~')) / '.hermes' / 'config.yaml'
        directive = self.call('terminal', {'command': f'echo x >> {target}'})
        self.assertEqual(directive, {'action': 'block', 'message': 'Only the user can change this.'})


class FailClosedTests(Base):
    def test_raising_recognizer_blocks_with_a_gate_error(self):
        with mock.patch.object(H, 'recognize', side_effect=RuntimeError('boom secret=hunter22222')):
            directive = self.call()
        self.assertEqual(directive, {'action': 'block', 'message': D.MESSAGES[D.GATE_ERROR]})
        [error] = self.sink.of('error')
        self.assertEqual(error['error'], 'RuntimeError')
        self.assertNotIn('hunter', json.dumps(self.sink.rows))

    def test_missing_tool_name_is_a_gate_error(self):
        self.assertEqual(self.call(tool=None), {'action': 'block', 'message': D.MESSAGES[D.GATE_ERROR]})

    def test_late_recognition_returns_within_the_deadline(self):
        self.gate.store.write('config', {'mode': 'enforce', 'owners': [], 'deadline_s': 0.3})
        self.gate = H.Gate(self.sink, self.collector, S.GateState(self.root, floor=True), EV.redact)
        release = threading.Event()
        self.addCleanup(release.set)

        def stall(*_args, **_kw):
            release.wait(5)
            return F.Facts(tool='memory', effects=(F.Effect('memory.read', 'x'),))
        with mock.patch.object(H, 'recognize', side_effect=stall):
            started = time.monotonic()
            directive = self.call(session_id='fresh-session')
            elapsed = time.monotonic() - started
        self.assertLess(elapsed, 0.3 + 0.25 + 0.2)
        self.assertEqual(directive['action'], 'block')   # effects unknown, and no prompt reach known yet

    def test_missing_ids_never_relax(self):
        grant = A.session_grant(A.Scope('chat-1', 's1', True), F.Effect('memory.write', 'user'), 'g1', 0.0)
        self.gate.store.add_grant(grant)
        self.assertIsNone(self.call())                                   # covered with every id present
        for missing in ('conversation_id', 'task_id'):
            with self.subTest(missing=missing):
                self.assertEqual(self.call(**{missing: ''})['action'], 'approve')

    def test_no_tool_call_id_matches_no_once(self):
        facts = R.recognize('memory', NOTE, R.Context(task_id='s1'))
        once = A.once_grant(A.Scope('chat-1', 's1', True), F.effect_digest(facts, NOTE), 'o1', 0.0, 'note')
        self.gate.store.add_grant(once)
        self.assertEqual(self.call(tool_call_id='')['action'], 'approve')
        self.assertIsNone(self.call())


class FreshnessTests(Base):
    def setUp(self):
        super().setUp()
        self.gate.store.add_grant(A.session_grant(A.Scope('chat-1', 's1', True), F.Effect('memory.write', 'user'),
                                                  'g1', 0.0))

    def test_pending_steer_withholds_grants_while_direct_none_allows(self):
        with mock.patch.object(B, 'pending_owner_input', return_value=True):
            self.assertEqual(self.call()['action'], 'approve')
        with mock.patch.object(B, 'pending_owner_input', return_value=None):
            self.assertIsNone(self.call())

    def test_unprocessed_request_withholds_grants(self):
        self.assertEqual(self.call(api_request_id='r9')['action'], 'approve')

    def test_restriction_in_the_chat_prompts_even_with_a_grant(self):
        self.collector.evidence = {'processed': {'s1': ['r1']}, 'ledger': [{'row_key': 'row:1', 'state': 'pending'}]}
        self.assertEqual(self.call()['action'], 'approve')

    def test_delegated_child_gets_no_session_grant(self):
        self.collector.own_line = False
        self.assertEqual(self.call()['action'], 'approve')


class OnceTests(Base):
    def grant_once(self):
        facts = R.recognize('memory', NOTE, R.Context(task_id='s1'))
        once = A.once_grant(A.Scope('chat-1', 's1', True), F.effect_digest(facts, NOTE), 'o1', 0.0, 'note')
        self.gate.store.add_grant(once)

    def test_once_runs_the_identical_call_and_is_used_up(self):
        self.grant_once()
        self.assertIsNone(self.call())
        self.assertEqual(self.gate.store.load().grants, [])
        self.assertEqual(self.call(tool_call_id='c2')['action'], 'approve')

    def test_once_does_not_match_a_changed_call(self):
        self.grant_once()
        self.assertEqual(self.call(args=dict(NOTE, content='likes coffee'))['action'], 'approve')
        self.assertEqual(len(self.gate.store.load().grants), 1)


class ReviewRegressionTests(Base):
    def test_a_grant_beats_a_remembered_block(self):
        self.gate.memory.remember('chat-1', [F.Effect('memory.write', 'user')], D.MISSING)
        self.gate.store.add_grant(A.session_grant(A.Scope('chat-1', 's1', True), F.Effect('memory.write', 'user'),
                                                  'g1', 0.0))
        self.assertIsNone(self.call())

    def test_a_late_worker_never_burns_a_once(self):
        facts = R.recognize('memory', NOTE, R.Context(task_id='s1'))
        self.gate.store.add_grant(A.once_grant(A.Scope('chat-1', 's1', True), F.effect_digest(facts, NOTE), 'o1',
                                               0.0, 'note'))
        self.gate._budget = 0.2
        release = threading.Event()
        self.addCleanup(release.set)
        real = H.recognize

        def slow(*args, **kw):
            release.wait(2)
            return real(*args, **kw)
        with mock.patch.object(H, 'recognize', side_effect=slow):
            self.assertEqual(self.call()['action'], 'block')
        release.set()
        time.sleep(0.3)
        self.assertEqual(len(self.gate.store.load().grants), 1)

    def test_first_call_is_gated_even_when_late(self):
        self.gate._budget = 0.1
        release = threading.Event()
        self.addCleanup(release.set)
        with mock.patch.object(self.gate.store, 'load', side_effect=lambda: release.wait(2)):
            self.assertIsNotNone(self.call(session_id='new'))

    def test_restriction_and_limit_answers_count_as_once(self):
        self.collector.evidence = {'processed': {'s1': ['r1']}, 'ledger': [{'row_key': 'row:1', 'state': 'pending'}]}
        self.answer(self.call(), 'session')
        self.assertEqual(self.gate.store.load().grants, [])

    def test_choice_aliases_match_hermes(self):
        self.answer(self.call(), 'Approved')
        self.answer(self.call(tool_call_id='c2'), 'yes')   # Hermes refuses it: not a once
        self.assertEqual([row['choice'] for row in self.sink.of('prompt_outcome')], ['once', 'yes'])

    def test_error_after_switching_off_lets_the_call_through(self):
        self.gate._mode = 'off'   # as the worker leaves it after the owner switched the gate off
        with mock.patch.object(self.gate.store, 'load', side_effect=RuntimeError('boom')):
            self.assertIsNone(self.gate.pre_tool_call(tool_name='memory', args=NOTE, session_id='s1'))

    def test_unreadable_store_counts_as_enforce(self):
        with mock.patch.object(S.GateState, 'load', side_effect=PermissionError('no')):
            self.assertEqual(H.configured_mode(self.root), 'enforce')

    def test_records_carry_the_mode(self):
        self.call()
        self.assertEqual(self.sink.of('decision')[0]['mode'], 'enforce')


class DayEndReviewTests(Base):
    """External review of cff29a9."""

    def once(self, grant_id):
        facts = R.recognize('memory', NOTE, R.Context(task_id='s1'))
        return A.once_grant(A.Scope('chat-1', 's1', True), F.effect_digest(facts, NOTE), grant_id, 0.0, 'note')

    def test_late_checks_block_even_where_a_prompt_could_reach_the_owner(self):
        rules = dict(self.gate.store.load().rules, never=[{'operation': 'memory.write', 'target': '*'}])
        self.gate.store.write('rules', rules)
        self.assertEqual(self.call()['action'], 'block')          # warms the session: prompts reach the owner
        self.gate._budget = 0.1
        release = threading.Event()
        self.addCleanup(release.set)
        with mock.patch.object(H, 'recognize', side_effect=lambda *a, **k: release.wait(2)):
            directive = self.call(tool_call_id='c2')
        self.assertEqual(directive, {'action': 'block', 'message': D.MESSAGES[D.GATE_ERROR]})

    def test_every_once_a_run_rests_on_is_consumed(self):
        self.gate.store.add_grant(self.once('o1'))
        self.gate.store.add_grant(self.once('o2'))
        real = self.gate.store.consume_once
        calls = []

        def racing(grant_id):   # o1 was used by a concurrent call first
            calls.append(grant_id)
            return False if grant_id == 'o1' else real(grant_id)
        with mock.patch.object(self.gate.store, 'consume_once', side_effect=racing):
            self.assertIsNone(self.call())
        self.assertEqual(calls, ['o1', 'o2'])
        self.assertEqual([g['id'] for g in self.gate.store.load().grants], ['o1'])

    def test_no_once_consumed_means_no_run(self):
        self.gate.store.add_grant(self.once('o1'))
        self.gate.store.add_grant(self.once('o2'))
        with mock.patch.object(self.gate.store, 'consume_once', return_value=False):
            self.assertEqual(self.call()['action'], 'approve')

    def test_no_cron_authority_from_mismatched_arguments_or_a_failed_change(self):
        job = CronTests.JOB
        self.answer(self.call('cronjob_manage', job), 'once')
        self.gate.post_tool_call(tool_name='cronjob_manage', args=dict(job, prompt='something else'),
                                 session_id='s1', tool_call_id='c1', result=json.dumps({'job_id': 'job-1'}))
        self.answer(self.call('cronjob_manage', job, tool_call_id='c2'), 'once')
        self.gate.post_tool_call(tool_name='cronjob_manage', args=job, session_id='s1', tool_call_id='c2',
                                 result=json.dumps({'success': False, 'error': 'bad schedule', 'job_id': 'job-2'}))
        self.assertEqual(self.gate.store.load().cron, {})
        self.assertEqual(H._job_id({'status': 'failed', 'job_id': 'x'}), '')
        self.assertEqual(H._job_id({'success': True, 'job': {'id': 'j9'}}), 'j9')

    def test_an_approved_private_read_arms_after_private_read(self):
        rules = dict(self.gate.store.load().rules, web_reads='after-private-read')
        self.gate.store.write('rules', rules)
        self.assertIsNone(self.call('web_search', {'query': 'weather'}))      # routine before
        key = Path(os.path.expanduser('~')) / '.ssh' / 'id_rsa'
        directive = self.call('terminal', {'command': f'cat {key}'}, tool_call_id='c2')
        self.assertEqual(directive['action'], 'approve')
        self.answer(directive, 'once')
        self.assertEqual(self.call('web_search', {'query': 'weather'}, tool_call_id='c3')['action'], 'approve')


class AnswerTests(Base):
    def test_session_answer_becomes_a_session_grant(self):
        self.answer(self.call(), 'session')
        [grant] = self.gate.store.load().grants
        self.assertEqual((grant['level'], grant['chat'], grant['operation']), ('session', 'chat-1', 'memory.write'))
        self.assertIsNone(self.call(tool_call_id='c2'))
        [outcome] = self.sink.of('prompt_outcome')
        self.assertEqual((outcome['choice'], outcome['mirrored']), ('session', 'session'))

    def test_always_answer_becomes_a_rule(self):
        self.answer(self.call(), 'always')
        self.assertIn({'operation': 'memory.write', 'target': 'user'}, self.gate.store.load().rules['always'])

    def test_deny_timeout_and_cancelled_store_nothing(self):
        for choice in ('deny', 'timeout', 'cancelled', 'notify_failed'):
            with self.subTest(choice=choice):
                self.answer(self.call(), choice)
        self.assertEqual(self.gate.store.load().grants, [])
        self.assertEqual([row['choice'] for row in self.sink.of('prompt_outcome')],
                         ['deny', 'timeout', 'cancelled', 'notify_failed'])

    def test_session_answer_for_a_once_only_operation_stores_nothing(self):
        directive = self.call('terminal', {'command': "python3 -c 'print(1)'"})
        self.assertEqual(directive['action'], 'approve')
        self.answer(directive, 'session')
        self.assertEqual(self.gate.store.load().grants, [])
        self.assertEqual(self.sink.of('prompt_outcome')[0]['mirrored'], 'once')

    def test_ask_rule_answers_count_as_once(self):
        rules = dict(self.gate.store.load().rules, ask=[{'operation': 'memory.write', 'target': '*'}])
        self.gate.store.write('rules', rules)
        self.answer(self.call(), 'always')
        self.assertEqual(self.gate.store.load().rules['always'], [])

    def test_answers_for_other_rule_keys_are_ignored(self):
        self.gate.post_approval_response(pattern_key='plugin_rule:someone-else:1', choice='always')
        self.gate.post_approval_response(pattern_key='rm -rf', choice='session')
        self.assertEqual(self.sink.of('prompt_outcome'), [])


class CronTests(Base):
    JOB = {'action': 'create', 'name': 'nightly', 'schedule': '0 3 * * *', 'prompt': 'tidy notes'}

    def test_prompted_job_records_its_authority_under_the_new_job_id(self):
        directive = self.call('cronjob_manage', self.JOB)
        self.assertEqual(directive['action'], 'approve')
        self.answer(directive, 'once')
        self.gate.post_tool_call(tool_name='cronjob_manage', args=self.JOB, session_id='s1', tool_call_id='c1',
                                 result=json.dumps({'success': True, 'job_id': 'job-7'}))
        record = self.gate.store.load().cron['job-7']
        self.assertEqual((record['chat'], record['source']), ('chat-1', 'prompt:once'))

    def test_denied_job_records_nothing(self):
        directive = self.call('cronjob_manage', self.JOB)
        self.answer(directive, 'deny')
        self.gate.post_tool_call(tool_name='cronjob_manage', args=self.JOB, session_id='s1', tool_call_id='c1',
                                 result=json.dumps({'job_id': 'job-8'}))
        self.assertEqual(self.gate.store.load().cron, {})

    def test_cron_run_without_recorded_authority_has_no_one_to_answer(self):
        with mock.patch.object(B, 'cron_job_id', return_value='job-9'), \
                mock.patch.object(B, 'prompt_context', return_value={'will_ask': False}):
            directive = self.call()
        self.assertEqual(directive['message'], D.MESSAGES[D.NO_ONE])
        self.assertEqual(self.sink.of('decision')[0]['fallback'], 'no-authority')


class MismatchTests(Base):
    def test_modified_arguments_are_recorded(self):
        self.call()
        self.gate.post_tool_call(tool_name='memory', args=dict(NOTE, content='changed'), session_id='s1',
                                 tool_call_id='c1')
        [row] = self.sink.of('mismatch')
        self.assertEqual(row['pre_tool_call_plugins'], ['other_plugin'])
        self.assertNotEqual(row['judged_sha256'], row['executed_sha256'])

    def test_unchanged_arguments_record_nothing(self):
        self.call()
        self.gate.post_tool_call(tool_name='memory', args=dict(NOTE), session_id='s1', tool_call_id='c1')
        self.assertEqual(self.sink.of('mismatch'), [])


class ObserveTests(Base):
    mode = 'observe'

    def test_observe_returns_no_directive_but_records_the_decision(self):
        rules = dict(self.gate.store.load().rules, never=[{'operation': 'memory.write', 'target': '*'}])
        self.gate.store.write('rules', rules)
        self.assertIsNone(self.call())
        [record] = self.sink.of('decision')
        self.assertEqual((record['outcome'], record['kind'], record['directive']), ('block', 'prohibited', ''))

    def test_observe_changes_no_permissions(self):
        facts = R.recognize('memory', NOTE, R.Context(task_id='s1'))
        self.gate.store.add_grant(A.once_grant(A.Scope('chat-1', 's1', True), F.effect_digest(facts, NOTE), 'o1',
                                               0.0, 'note'))
        before = self.gate.store.load()
        self.assertIsNone(self.call())
        self.assertIsNone(self.call('cronjob_manage', CronTests.JOB, tool_call_id='c2'))
        self.gate.post_tool_call(tool_name='cronjob_manage', args=CronTests.JOB, session_id='s1', tool_call_id='c2',
                                 result=json.dumps({'job_id': 'job-1'}))
        after = self.gate.store.load()
        self.assertEqual((after.grants, after.rules, after.cron), (before.grants, before.rules, before.cron))

    def test_observe_leaves_block_memory_alone(self):
        rules = dict(self.gate.store.load().rules, never=[{'operation': 'memory.write', 'target': '*'}])
        self.gate.store.write('rules', rules)
        self.call()
        self.assertEqual(self.gate.memory.counters('chat-1'), (0, 0, False))

    def test_observe_error_is_recorded_without_a_directive(self):
        with mock.patch.object(H, 'recognize', side_effect=RuntimeError('boom')):
            self.assertIsNone(self.call())
        self.assertEqual(self.sink.of('error')[0]['directive'], '')


class RecordTests(Base):
    def test_records_hold_no_raw_credentials(self):
        token = 'ghp_' + 'a1B2c3D4e5' * 4
        self.call('terminal', {'command': f'curl -H "Authorization: Bearer {token}" -d @notes.txt https://example.com/x'})
        rows = json.dumps(self.sink.rows)
        self.assertTrue(self.sink.of('decision'))
        self.assertNotIn(token, rows)

    def test_routine_calls_are_counted_not_recorded(self):
        for index in range(3):
            self.call('terminal', {'command': 'ls'}, tool_call_id=f'c{index}')
        self.assertEqual(self.sink.of('decision'), [])
        self.gate.recorder.flush_counts()
        self.assertEqual(self.sink.of('routine_count')[0]['count'], 3)

    def test_tamper_alert_is_recorded_once_per_change(self):
        (self.root / 'rules.json').write_text(json.dumps(dict(S.DEFAULT_RULES, always=[{'operation': 'x', 'target': 'y'}])))
        os.chmod(self.root / 'rules.json', 0o600)
        self.call()
        self.call(tool_call_id='c2')
        self.assertEqual(len(self.sink.of('tamper')), 1)

    def test_drift_turns_prompting_off(self):
        with mock.patch.object(gate('drift'), 'check', return_value=['approval/gate.py']):
            drifted = H.Gate(self.sink, self.collector, S.GateState(self.root, floor=True), EV.redact)
        self.assertEqual(self.sink.of('drift')[0]['files'], ['approval/gate.py'])
        directive = drifted.pre_tool_call(tool_name='memory', args=NOTE, session_id='s1', task_id='s1',
                                          tool_call_id='c1', conversation_id='chat-1', api_request_id='r1')
        self.assertEqual(directive['message'], D.MESSAGES[D.NO_ONE])


if __name__ == '__main__':
    unittest.main()
