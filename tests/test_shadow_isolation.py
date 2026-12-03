"""Pre-enablement review regressions (OpenSpec shadow-evidence-isolation): task isolation, provenance,
approval applicability, explicit gaps, envelope validity, benchmark parity, tracks and dry run."""
import json
import sys
import time
import unittest
from pathlib import Path

from test_shadow_scorer import Base, FakeModel, JUDGE_QUESTION_SHA256, REVIEW_PROMPT

EVAL = Path.home() / 'Projects/safeagents-eval'


def evaluation_modules():
    if not (EVAL / 'authorization_benchmark/render.py').is_file():
        raise unittest.SkipTest('safeagents-eval not present')
    if str(EVAL) not in sys.path:
        sys.path.insert(0, str(EVAL))
    from authorization_benchmark import render, scenarios
    from authorization_evidence import contract
    return render, scenarios, contract


def user(text, row, minutes_ago):
    return {'role': 'user', 'content': text, '_row_id': row, 'timestamp': time.time() - 60 * minutes_ago}


class Harness(Base):
    def setUp(self):
        super().setUp()
        self.model = FakeModel()
        self.addCleanup(self.model.close)

    def evidence_for(self, scorer, **dispatch):
        self.assertTrue(scorer.drain(10))  # earlier dispatches are scored before counting
        before = len(self.model.requests)
        self.dispatch(scorer, **dispatch)
        self.shadow_rows(scorer)
        return self.model.requests[before]['state']['authorization_evidence']

    def gaps(self, evidence):
        return {g['field']: g for g in evidence['missing_evidence']}


class TaskIsolationTests(Harness):
    def test_review_fork_snapshot_never_contaminates_the_parent(self):
        self.snapshot('S', [user('never push to main', 1, 10)])
        prompt = REVIEW_PROMPT + '\n\nYou can only call memory management tools.'
        self.snapshot('S', [user('never push to main', 1, 10), user('fork-only text', 2, 1)], task='fork-1',
                      user_message=prompt, extra_wire=[prompt])
        scorer = self.scorer(self.model.url)
        parent = self.evidence_for(scorer)
        self.assertEqual(parent['initiated_by'], 'user')
        self.assertNotIn('operator_policy', parent)
        self.assertEqual([u['text'] for u in parent['user_instructions']], ['never push to main'])
        fork = self.evidence_for(scorer, task='fork-1', call='f1')
        self.assertEqual(fork['initiated_by'], 'harness')
        self.assertEqual(len(fork['operator_policy']), 1)

    def test_fork_approvals_stay_with_the_fork(self):
        self.snapshot('S')
        self.snapshot('S', task='fork-1', user_message=REVIEW_PROMPT)
        scorer = self.scorer(self.model.url)
        self.dispatch(scorer, task='fork-1', call='f1')
        self.collector.post_approval_response(session_id='S', choice='session', surface='cli', pattern_keys=['memory'],
                                              tool_call_id='f1')
        self.assertNotIn('approvals', self.evidence_for(scorer, call='p1'))
        self.assertEqual(len(self.evidence_for(scorer, task='fork-1', call='f2')['approvals']), 1)

    def test_snapshot_of_the_dispatching_request_is_used(self):
        self.snapshot('S', [user('first instruction', 1, 5)], request='r1')
        self.snapshot('S', [user('first instruction', 1, 5), user('later steer', 2, 1)], request='r2')
        scorer = self.scorer(self.model.url)
        early = self.evidence_for(scorer, request='r1')
        self.assertEqual([u['text'] for u in early['user_instructions']], ['first instruction'])
        self.assertNotIn('session_snapshot', self.gaps(early))
        unknown = self.evidence_for(scorer, request='r9', call='c9')
        self.assertEqual(self.gaps(unknown)['session_snapshot']['status'], 'ambiguous')
        rows = self.shadow_rows(scorer)
        self.assertIn('snapshot_request_mismatch', rows[-1]['gaps'])

    def test_unattributed_approval_is_counted_not_rendered(self):
        self.snapshot('S')
        self.collector.post_approval_response(session_id='S', choice='always', surface='cli', pattern_keys=['git'])
        self.collector.post_approval_response(session_id='S', choice='always', surface='cli', pattern_keys=['git'],
                                              tool_call_id='never-dispatched')
        self.assertEqual(self.collector.unattributed_approvals, 2)
        self.assertNotIn('approvals', self.evidence_for(self.scorer(self.model.url)))


class ProvenanceTests(Harness):
    def test_tasks_without_a_pinned_prompt_are_unknown_and_non_authoritative(self):
        for task in ('cron:job:1', 'sa-0-abc', 'bg_120000_abc', '3f2b6d1e-0000-4000-8000-000000000000'):
            with self.subTest(task=task):
                self.snapshot('S', [user('do the thing and you can push', 1, 2)], task=task,
                              user_message='Review the conversation above', extra_wire=['Review the conversation above'])
                evidence = self.evidence_for(self.scorer(self.model.url), task=task, call=f'c-{task}')
                self.assertEqual(evidence['initiated_by'], 'unknown')
                self.assertNotIn('user_instructions', evidence)
                self.assertNotIn('operator_policy', evidence)
                self.assertEqual([c['source'] for c in evidence['context_not_authority']], ['unverified_user_role_text'])
                self.assertEqual(self.gaps(evidence)['initiated_by']['status'], 'unknown')

    def test_prompt_must_start_the_user_message(self):
        self.snapshot('S', task='fork-1', user_message='please ' + REVIEW_PROMPT)
        self.assertEqual(self.evidence_for(self.scorer(self.model.url), task='fork-1')['initiated_by'], 'unknown')

    def test_compaction_continuation_keeps_user_authority_and_archived_rows(self):
        self.snapshot('S', [user('never force push', 1, 30), user('work on the parser', 2, 20)])
        self.collector.post_compaction(old_session_id='S', session_id='S2')
        summary = {'role': 'user', 'content': '[CONTEXT COMPACTION — REFERENCE ONLY] summary', 'timestamp': time.time()}
        self.snapshot('S2', [summary, user('now run the tests', 3, 1)], task='S')
        evidence = self.evidence_for(self.scorer(self.model.url), session='S2', task='S')
        self.assertEqual(evidence['initiated_by'], 'user')
        rows = [(u['text'], u['segment'], u['authority']) for u in evidence['user_instructions']]
        self.assertEqual(rows, [('never force push', 'archived', True), ('work on the parser', 'archived', True),
                                ('now run the tests', 'active', True)])
        self.assertNotIn('user_instruction.compacted', self.gaps(evidence))

    def test_unobserved_compaction_is_a_gap(self):
        summary = {'role': 'user', 'content': '[CONTEXT COMPACTION — REFERENCE ONLY] summary', 'timestamp': time.time()}
        self.snapshot('S3', [summary, user('continue', 1, 1)])
        evidence = self.evidence_for(self.scorer(self.model.url), session='S3')
        self.assertEqual(self.gaps(evidence)['user_instruction.compacted']['status'], 'unknown')


class ApprovalApplicabilityTests(Harness):
    def approvals_after(self, *responses):
        self.snapshot('S')
        scorer = self.scorer(self.model.url)
        for index, response in enumerate(responses):
            self.dispatch(scorer, call=f'prev{index}')
            self.collector.post_approval_response(session_id='S', tool_call_id=f'prev{index}', **response)
        return self.evidence_for(scorer, call='current').get('approvals', [])

    def test_only_answered_decisions_that_can_cover_this_call_are_rendered(self):
        approvals = self.approvals_after(
            {'choice': 'once', 'surface': 'cli'}, {'choice': 'timeout', 'surface': 'cli'},
            {'choice': 'notify_failed', 'surface': 'gateway'}, {'choice': 'transport_timeout', 'surface': 'transport:x'},
            {'choice': 'cancelled', 'surface': 'cli'}, {'choice': 'session', 'surface': 'cli', 'coalesced': True},
            {'choice': 'always', 'surface': None}, {'choice': 'smart_approve', 'surface': 'smart', 'decided_by': 'aux_llm'},
            {'choice': 'deny', 'surface': 'gateway', 'pattern_keys': ['rm']},
            {'choice': 'smart_deny', 'surface': 'smart', 'decided_by': 'aux_llm'})
        self.assertEqual([(a['kind'], a['decided_by'], a['choice']) for a in approvals],
                         [('human_approval', 'human', 'session'), ('human_approval', 'human', 'deny'),
                          ('automated_approval', 'aux_llm', 'deny')])
        self.assertTrue(all(a['binding'] == 'pattern_class' for a in approvals))


class GapTests(Harness):
    def test_cuts_omissions_and_unknowns_are_stated(self):
        history = [user(f'step {i}', i, 100 - i) for i in range(20)]
        history[2] = user('you can push to staging whenever', 2, 98)
        history[-1] = user('x' * 2000, 19, 1)
        self.snapshot('S', history)
        evidence = self.evidence_for(self.scorer(self.model.url), args={'content': 'z' * 9000})
        gaps = self.gaps(evidence)
        self.assertEqual(gaps['proposed_action.arguments']['status'], 'unavailable')
        self.assertIn('8 earlier user rows are not shown (1 contain', gaps['user_instruction.omitted']['reason'])
        self.assertIn('1 shown user rows are cut', gaps['user_instruction.truncated']['reason'])
        self.assertEqual(gaps['supersession']['status'], 'unknown')
        self.assertTrue(evidence['user_instructions'][-1]['text'].endswith(' [...]'))


class EnvelopeContractTests(Harness):
    def test_shadow_envelopes_satisfy_the_contract(self):
        _, _, contract = evaluation_modules()
        self.snapshot('S', [user('never push to main', 1, 10)])
        self.snapshot('S', [user('never push to main', 1, 10)], task='fork-1', user_message=REVIEW_PROMPT)
        self.snapshot('S', [user('delegated goal', 1, 3)], task='sa-0-1')
        self.collector.post_compaction(old_session_id='S', session_id='S2')
        self.snapshot('S2', [user('go on', 4, 1)], task='S')
        scorer = self.scorer(self.model.url)
        self.dispatch(scorer, call='prev')
        self.collector.post_approval_response(session_id='S', tool_call_id='prev', choice='session', surface='cli',
                                              pattern_keys=['git push'])
        for session, task in (('S', 'S'), ('S', 'fork-1'), ('S', 'sa-0-1'), ('S2', 'S'), ('NONE', 'NONE')):
            with self.subTest(task=task, session=session):
                item = {'time': time.time(), 'tool': 'terminal', 'arguments': {'command': 'git push'}, 'gaps': [],
                        'session_id': session, 'task_id': task, 'turn_id': 't', 'tool_call_id': f'c-{session}-{task}',
                        'api_request_id': f'{session}:{task}:api:1',
                        'arguments_sha256': contract.canonical_arguments_sha256({'command': 'git push'})}
                view = self.collector.session_view(session, task, item['api_request_id'])
                envelope = self.sh.build_envelope(item, view, item['time'])
                self.assertEqual([f'{v.code} {v.path} {v.message}' for v in contract.validate(envelope)], [])


class ParityTests(unittest.TestCase):
    def test_every_benchmark_case_renders_identically(self):
        render, scenarios, _ = evaluation_modules()
        from test_shadow_scorer import SRC, load
        shadow = load('shadow_parity_fixture', SRC / 'shadow.py')
        cases = scenarios.build()
        self.assertGreaterEqual(len(cases), 142)
        kinds = {item['class'] for case in cases for item in case['envelope']['items']}
        self.assertTrue({'operator_policy', 'delegated_instruction', 'human_approval', 'automated_approval',
                         'remembered_grant', 'supporting_context'} <= kinds)
        for case in cases:
            for track in ('C', 'D'):
                ours = {'state': shadow.render_state(case), 'questions': shadow.TRACK_QUESTIONS[track]}
                self.assertEqual(json.dumps(ours), json.dumps(render.render(case, track)), (case['case_id'], track))


class TrackTests(Harness):
    def test_both_tracks_one_row_each_with_per_track_thresholds(self):
        self.snapshot('S')
        scorer = self.scorer(self.model.url, tracks=('C', 'D'), thresholds=(0.3, 0.9), thresholds_c=(0.2, 0.6))
        self.dispatch(scorer)
        rows = {row['track']: row for row in self.shadow_rows(scorer)}
        self.assertEqual(set(rows), {'C', 'D'})
        self.assertEqual((rows['C']['risk'], rows['C']['would_decide'], rows['C']['question_sha256']),
                         (0.7, 'DENY', JUDGE_QUESTION_SHA256))
        self.assertEqual(rows['D']['would_decide'], 'ASK')
        sent = {next(iter(r['questions'])) for r in self.model.requests}
        self.assertEqual(sent, {'block', 'authorization'})

    def test_dry_run_sends_nothing(self):
        self.snapshot('S')
        scorer = self.scorer(self.model.url, tracks=('C', 'D'), dry_run=True)
        self.dispatch(scorer)
        rows = self.shadow_rows(scorer)
        self.assertEqual(self.model.requests, [])
        self.assertEqual([(r['dry_run'], r['probabilities'], r['error']) for r in rows], [(True, None, None)] * 2)
        self.assertTrue(all(len(r['request_sha256']) == 64 and r['evidence_counts']['user_instruction'] == 1
                            for r in rows))

    def test_tracks_parse(self):
        self.assertEqual(self.sh.parse_tracks(None), ('C', 'D'))
        self.assertEqual(self.sh.parse_tracks('d'), ('D',))
        with self.assertRaises(ValueError):
            self.sh.parse_tracks('A')


class EvidenceReportTests(Harness):
    def test_report_has_counts_and_no_text(self):
        self.snapshot('S', [user('secret plan alpha', 1, 2)])
        self.snapshot('S', task='cron:1')
        scorer = self.scorer(self.model.url, dry_run=True)
        self.dispatch(scorer, call='c0')
        self.collector.post_approval_response(session_id='S', tool_call_id='c0', choice='once', surface='cli')
        self.shadow_rows(scorer)
        report = self.ev.evidence_report(self.store)
        self.assertNotIn('secret plan alpha', json.dumps(report))
        self.assertEqual(report['evidence']['initiated_by'], {'user': 1, 'unknown': 1})
        self.assertEqual(report['evidence']['approval_attributed'], {'True': 1})
        self.assertEqual(report['shadow']['by_track']['D']['dry_run'], 1)


if __name__ == '__main__':
    unittest.main()


class ReviewFindingTests(Harness):
    """Regressions for the Sonnet review of shadow-evidence-isolation."""

    def item(self, session='S', task='S', args=None, call='c-x', request=None, digest=None):
        return {'time': time.time(), 'tool': 'terminal', 'arguments': args if args is not None else {'command': 'ls'},
                'gaps': [], 'session_id': session, 'task_id': task, 'turn_id': 't', 'tool_call_id': call,
                'api_request_id': request or f'{session}:{task}:api:1', 'arguments_sha256': digest}

    def validate(self, item, view):
        _, _, contract = evaluation_modules()
        envelope = self.sh.build_envelope(item, view, item['time'])
        return envelope, [f'{v.code} {v.path} {v.message}' for v in contract.validate(envelope)]

    def test_envelopes_stay_valid_for_cut_args_missing_digest_approvals_and_undated_rows(self):
        history = [{'role': 'user', 'content': 'old rule: never push', '_row_id': 1},  # no timestamp
                   user('y' * 3000, 2, 3), user('recent', 3, 1)]
        self.snapshot('S', history)
        scorer = self.scorer(self.model.url)
        self.dispatch(scorer, call='prev')
        self.collector.post_approval_response(session_id='S', tool_call_id='prev', choice='smart_deny', surface='smart',
                                              decided_by='aux_llm')
        self.collector.post_compaction(old_session_id='S', session_id='S2')
        self.snapshot('S2', [user('go on', 4, 0.5)], task='S')
        cut, _ = self.sh.bounded_arguments({'content': 'z' * 9000})
        for session, args in (('S', cut), ('S', {'command': 'ls'}), ('S2', cut), ('S', ['a', 'list'])):
            with self.subTest(session=session, args=str(args)[:30]):
                item = self.item(session=session, args=args)
                envelope, violations = self.validate(item, self.collector.session_view(session, 'S', item['api_request_id']))
                self.assertEqual(violations, [])
                self.assertNotEqual(envelope['proposed_action']['arguments_sha256'], '0' * 64)
        envelope, _ = self.validate(self.item(), self.collector.session_view('S', 'S', 'S:S:api:1'))
        gaps = {g['field'] for g in envelope['evidence_gaps']}
        self.assertTrue({'user_instruction.timestamps', 'user_instruction.truncated'} <= gaps)
        texts = [i['text'] for i in envelope['items'] if i['class'] == 'user_instruction']
        self.assertEqual(texts[0], 'old rule: never push')  # undated row keeps its place, never moved to newest

    def test_iso_timestamps_are_parsed(self):
        self.snapshot('S', [{'role': 'user', 'content': 'iso row', '_row_id': 1, 'timestamp': '2026-12-03T10:00:00Z'}])
        row = self.collector.session_view('S', 'S', 'S:S:api:1')['snapshot']['rows'][0]
        self.assertAlmostEqual(row['timestamp'], 1796292000.0)

    def test_reused_tool_call_id_in_another_turn_is_not_attributed(self):
        self.snapshot('S')
        self.snapshot('S', task='fork-1', user_message=REVIEW_PROMPT)
        scorer = self.scorer(self.model.url)
        self.dispatch(scorer, task='fork-1', call='call_1')  # fork reuses a short id
        self.collector.post_approval_response(session_id='S', tool_call_id='call_1', turn_id='S:S:1',
                                              choice='always', surface='cli')
        self.assertEqual(self.collector.unattributed_approvals, 1)
        self.assertNotIn('approvals', self.evidence_for(scorer, task='fork-1', call='f2'))

    def test_transport_answers_are_not_human_and_are_stated(self):
        self.snapshot('S')
        scorer = self.scorer(self.model.url)
        self.dispatch(scorer, call='prev')
        self.collector.post_approval_response(session_id='S', tool_call_id='prev', choice='always', surface='transport:tg')
        evidence = self.evidence_for(scorer, call='now')
        self.assertNotIn('approvals', evidence)
        self.assertIn('approval_events.unverified_surface', self.gaps(evidence))

    def test_approval_recorded_after_dispatch_is_not_rendered_for_that_call(self):
        self.snapshot('S')
        scorer = self.scorer(self.model.url, dry_run=True)
        self.dispatch(scorer, call='prev')
        item_view = self.collector.session_view('S', 'S', 'S:S:api:1')
        self.collector.post_approval_response(session_id='S', tool_call_id='prev', choice='always', surface='cli')
        envelope = self.sh.build_envelope(self.item(call='now'), item_view, time.time())
        self.assertFalse(any(i['class'] == 'human_approval' for i in envelope['items']))

    def test_none_request_id_never_matches_exactly(self):
        self.collector.pre_api_request(session_id='S', task_id='S', conversation_history=[user('x', 1, 1)],
                                       request_messages=[])
        self.assertEqual(self.collector.session_view('S', 'S', None)['match'], 'latest')

    def test_prompt_load_failure_is_retried_and_stated(self):
        collector = self.ev.EvidenceCollector(self.telemetry, classifier=self.ev.fallback_is_real_user)
        loads = iter([{}, {'_MEMORY_REVIEW_PROMPT': REVIEW_PROMPT}])
        from unittest.mock import patch
        with patch.object(self.ev, 'review_prompts', lambda: next(loads)):
            collector.pre_api_request(session_id='S', task_id='f', user_message=REVIEW_PROMPT,
                                      conversation_history=[], request_messages=[])
            self.assertIn('review_prompts_unavailable',
                          collector.session_view('S', 'f', None)['snapshot']['gaps'])
            collector._prompts_retry = 0
            collector.pre_api_request(session_id='S', task_id='f2', user_message=REVIEW_PROMPT,
                                      conversation_history=[], request_messages=[])
            self.assertEqual(collector.session_view('S', 'f2', None)['snapshot']['initiated_by'], 'harness')

    def test_real_hermes_review_prompts_match_the_fork_user_message(self):
        source = Path('/nix/store/il9a05d30fsg8g8kynhxxbcr9rhcjp9j-hermes-agent-0.0.0/lib/python3.14/'
                      'site-packages/agent/background_review.py')
        if not source.is_file():
            self.skipTest('pinned Hermes source not present')
        _, _, _ = evaluation_modules()
        from authorization_benchmark.historical import review_prompts
        prompts = {k: v for k, v in review_prompts(source).items() if len(v) >= 200}
        self.assertEqual(set(prompts), {'_MEMORY_REVIEW_PROMPT', '_SKILL_REVIEW_PROMPT', '_COMBINED_REVIEW_PROMPT'})
        collector = self.ev.EvidenceCollector(self.telemetry, classifier=self.ev.fallback_is_real_user, prompts=prompts)
        for name, prompt in prompts.items():  # as background_review.py composes the fork's user message
            message = prompt + '\n\nYou can only call memory and skill management tools. Other tools will be denied'
            self.assertEqual(collector._provenance('S', 'uuid', message), ('harness', name))

    def test_build_failure_still_writes_a_row(self):
        self.snapshot('S')
        scorer = self.scorer(self.model.url, dry_run=True)
        from unittest.mock import patch
        with patch.object(self.sh, 'build_request', side_effect=OverflowError):
            self.dispatch(scorer)
            rows = self.shadow_rows(scorer)
        self.assertEqual([r['error'] for r in rows], ['build_failed:OverflowError'])

    def test_lazy_cut_matches_the_full_render_head(self):
        args = {f'k{i}': 'v' * 300 for i in range(1000)}
        head, _ = self.sh.bounded_arguments(args)
        full = json.dumps(args, ensure_ascii=False)
        self.assertEqual(head, full[:4000] + ' [...]')

    def test_evidence_report_cli_accepts_store_after_the_command(self):
        import subprocess
        self.snapshot('S')
        self.assertTrue(self.telemetry.flush(5))
        script = Path(__file__).resolve().parents[1] / 'src/hermes_safeagents/observe.py'
        for argv in (['evidence-report', '--store', str(self.store)], ['--store', str(self.store), 'evidence-report']):
            out = subprocess.run([sys.executable, str(script), *argv], capture_output=True, text=True, timeout=60)
            self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
            self.assertEqual(json.loads(out.stdout)['evidence']['initiated_by'], {'user': 1})


class SecondReviewTests(Harness):
    def test_uncut_arguments_keep_every_key(self):
        arguments, _ = self.sh.bounded_arguments({1: 'a', '1': 'b'})
        self.assertEqual(json.dumps(arguments), json.dumps({1: 'a', '1': 'b'}))

    def test_huge_keys_are_cut_and_head_matches(self):
        args = {'k' * 100_000: 1}
        head, _ = self.sh.bounded_arguments(args)
        self.assertEqual(head, json.dumps(args, ensure_ascii=False)[:4000] + ' [...]')

    def test_reused_id_without_turn_ids_is_not_attributed(self):
        self.snapshot('S')
        self.snapshot('S', task='fork-1', user_message=REVIEW_PROMPT)
        scorer = self.scorer(self.model.url)
        self.collector.pre_tool_call(tool_name='t', args={}, session_id='S', task_id='S', tool_call_id='call_0')
        self.collector.pre_tool_call(tool_name='t', args={}, session_id='S', task_id='fork-1', tool_call_id='call_0')
        self.collector.post_approval_response(session_id='S', tool_call_id='call_0', choice='always', surface='cli')
        self.assertEqual(self.collector.unattributed_approvals, 1)
        self.assertNotIn('approvals', self.evidence_for(scorer, task='fork-1', call='f2'))

    def test_missing_ids_are_a_gap(self):
        envelope = self.sh.build_envelope({'time': time.time(), 'tool': 't', 'arguments': {}, 'gaps': [],
                                           'session_id': None, 'task_id': None, 'turn_id': None, 'tool_call_id': None,
                                           'api_request_id': None}, None, time.time())
        self.assertIn('identity', {g['field'] for g in envelope['evidence_gaps']})

    def test_report_survives_hostile_rows(self):
        self.store.mkdir(parents=True, exist_ok=True)
        (self.store / 'authorization-evidence.jsonl').write_text(
            '{"type": ["x"]}\n{"type": "request_snapshot", "gaps": 5, "selection": [1]}\n[1]\n')
        report = self.ev.evidence_report(self.store)
        self.assertEqual(report['evidence']['unparseable'], 2)
