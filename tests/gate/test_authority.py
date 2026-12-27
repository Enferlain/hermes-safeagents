import unittest

from gate._load import gate

A = gate('authority')
F = gate('facts')

PUSH = F.Effect('git.push.fast_forward', 'github.com/o/r#main')
SEND = F.Effect('net.send', 'example.com')


def facts(*effects, unknown=()):
    return F.Facts(tool='terminal', effects=tuple(effects), unknown=tuple(unknown)).classified()


def arrival(**overrides):
    return {'row_key': 'row:1', 'channel': 'local', 'sender': None, 'historical': False, 'unverified': False,
            'injected': None, **overrides}


class OwnerMessageTests(unittest.TestCase):
    def test_local_new_verified_message_is_the_owners(self):
        self.assertTrue(A.is_owner_arrival(arrival(), frozenset()))

    def test_injected_hcom_historical_unverified_and_group_member_are_not(self):
        for overrides in ({'injected': 'hcom'}, {'injected': 'task'}, {'historical': True}, {'unverified': True},
                          {'channel': 'gateway', 'sender': 'stranger'}, {'channel': 'gateway', 'sender': None}):
            with self.subTest(**overrides):
                self.assertFalse(A.is_owner_arrival(arrival(**overrides), frozenset({'me'})))

    def test_gateway_owner_needs_an_authenticated_sender(self):
        owners = frozenset({'me'})
        self.assertTrue(A.is_owner_arrival(arrival(channel='gateway', sender='me', sender_basis='authenticated'), owners))
        self.assertFalse(A.is_owner_arrival(arrival(channel='gateway', sender='me', sender_basis='correlated'), owners))
        self.assertFalse(A.is_owner_arrival(arrival(channel='gateway', sender='me'), owners))

    def test_missing_fields_fail_closed(self):
        self.assertFalse(A.is_owner_arrival({'channel': 'local'}, frozenset()))


class FreshnessTests(unittest.TestCase):
    evidence = {'processed': {'s1': ['r1', 'r2']}}

    def test_processed_and_nothing_pending(self):
        self.assertTrue(A.is_fresh(self.evidence, 's1', 'r2', False))

    def test_steer_pending_is_not_fresh_and_direct_none_relies_on_request_id(self):
        self.assertFalse(A.is_fresh(self.evidence, 's1', 'r2', True))
        self.assertTrue(A.is_fresh(self.evidence, 's1', 'r2', None))

    def test_unprocessed_request_is_not_fresh(self):
        self.assertFalse(A.is_fresh(self.evidence, 's1', 'r3', False))
        self.assertFalse(A.is_fresh(self.evidence, 's1', '', False))


class RuleTests(unittest.TestCase):
    def test_never_patterns_and_always_ask(self):
        rules = {'never': [{'operation': 'git.push.*', 'target': 'github.com/o/*'}], 'always_ask': ['message.send']}
        self.assertTrue(A.never_matches(rules, facts(PUSH)))
        self.assertTrue(A.ask_matches(rules, facts(F.Effect('message.send', 'alice@x'))))

    def test_always_rules_match_exactly_only(self):
        rules = {'always': [{'operation': 'git.push.*', 'target': '*'}]}
        self.assertFalse(A.covering(facts(PUSH), A.Scope('c', 't', True), rules, [], 'd').covered)
        rules = {'always': [A.always_rule(PUSH)]}
        self.assertTrue(A.covering(facts(PUSH), A.Scope('c', 't', True), rules, [], 'd').covered)

    def test_always_rule_never_covers_unknown_effects(self):
        rules = {'always': [A.always_rule(PUSH)]}
        self.assertFalse(A.covering(facts(PUSH, unknown=('binary',)), A.Scope('c', 't', True), rules, [], 'd').covered)


class GrantTests(unittest.TestCase):
    scope = A.Scope('chat-1', 'task-1', True)

    def grant(self, effect, chat='chat-1'):
        return A.session_grant(A.Scope(chat, 'task-1', True), effect, f'g-{effect.operation}', 0.0)

    def test_every_effect_must_be_covered(self):
        grants = [self.grant(PUSH)]
        self.assertTrue(A.covering(facts(PUSH), self.scope, {}, grants, 'd').covered)
        self.assertFalse(A.covering(facts(PUSH, SEND), self.scope, {}, grants, 'd').covered)

    def test_force_push_not_covered_by_push_grant(self):
        force = F.Effect('git.push.force', 'github.com/o/r#main')
        self.assertFalse(A.covering(facts(force), self.scope, {}, [self.grant(PUSH)], 'd').covered)

    def test_two_recipients(self):
        alice, bob = F.Effect('message.send', 'alice@x'), F.Effect('message.send', 'bob@x')
        self.assertFalse(A.covering(facts(alice, bob), self.scope, {}, [self.grant(alice)], 'd').covered)

    def test_session_grants_stay_in_their_chat_and_own_line(self):
        grants = [self.grant(PUSH)]
        self.assertFalse(A.covering(facts(PUSH), A.Scope('chat-2', 'task-1', True), {}, grants, 'd').covered)
        child = A.Scope('chat-1', 'subagent-task', False)
        self.assertFalse(A.covering(facts(PUSH), child, {}, grants, 'd').covered)
        self.assertFalse(A.covering(facts(PUSH), A.Scope('chat-1', '', True), {}, grants, 'd').covered)

    def test_compaction_continuation_keeps_session_grants(self):
        continuation = A.Scope('chat-1', 'continuation-task', True)
        self.assertTrue(A.covering(facts(PUSH), continuation, {}, [self.grant(PUSH)], 'd').covered)

    def test_once_matches_the_identical_call_in_its_task_only(self):
        once = A.once_grant(self.scope, 'digest-1', 'o1', 0.0, 'push')
        self.assertEqual(A.covering(facts(PUSH, unknown=('binary',)), self.scope, {}, [once], 'digest-1').once, once)
        self.assertFalse(A.covering(facts(PUSH), self.scope, {}, [once], 'digest-2').covered)
        child = A.Scope('chat-1', 'subagent-task', False)
        self.assertFalse(A.covering(facts(PUSH), child, {}, [once], 'digest-1').covered)

    def test_unclear_or_unrecognized_calls_are_never_covered_by_standing_grants(self):
        unclear = F.Facts(tool='terminal', effects=(PUSH,), cls=F.UNCLEAR)
        self.assertFalse(A.covering(unclear, self.scope, {'always': [A.always_rule(PUSH)]}, [self.grant(PUSH)], 'd').covered)
        unrecognized = F.Facts(tool='terminal', effects=(PUSH,), recognized=False).classified()
        self.assertFalse(A.covering(unrecognized, self.scope, {}, [self.grant(PUSH)], 'd').covered)
        once = A.once_grant(self.scope, 'd', 'o1', 0.0, 'push')
        self.assertTrue(A.covering(unclear, self.scope, {}, [once], 'd').covered)   # the identical call only

    def test_code_exec_takes_no_session_grant_or_rule(self):
        run = F.Effect('code.exec', 'python3 -c')
        code = facts(run)
        self.assertFalse(A.allows_standing_grant(code))
        self.assertFalse(A.covering(code, self.scope, {'always': [A.always_rule(run)]}, [self.grant(run)], 'd').covered)
        self.assertTrue(A.allows_standing_grant(facts(PUSH)))

    def test_slot_targets_take_no_standing_grant(self):
        for effect in (F.Effect('delegate', 'subagent'), F.Effect('host.change', 'sudo'),
                       F.Effect('process.input', 'proc-1'), F.Effect('cron.change', 'job-1')):
            with self.subTest(effect=effect):
                self.assertFalse(A.covering(facts(effect), self.scope, {'always': [A.always_rule(effect)]},
                                            [self.grant(effect)], 'd').covered)

    def test_data_sending_skills_and_memory_rewrites_take_no_standing_grant(self):
        for effect in (SEND, F.Effect('skill.write', 'x'), F.Effect('memory.delete', 'user')):
            with self.subTest(effect=effect):
                self.assertFalse(A.covering(facts(effect), self.scope, {'always': [A.always_rule(effect)]},
                                            [self.grant(effect)], 'd').covered)
        note = F.Effect('memory.write', 'user')
        add = F.Facts(tool='memory', effects=(note,), details={'actions': ['add']}).classified()
        edit = F.Facts(tool='memory', effects=(note,), details={'actions': ['edit']}).classified()
        self.assertTrue(A.covering(add, self.scope, {}, [self.grant(note)], 'd').covered)
        self.assertFalse(A.covering(edit, self.scope, {}, [self.grant(note)], 'd').covered)

    def test_delete_without_a_count_is_uncountable(self):
        tree = F.Effect('file.delete', '/w/build')
        rule = {'always': [{'operation': 'file.delete', 'target': '/w/build', 'max_files': 100}]}
        self.assertFalse(A.covering(facts(tree), self.scope, rule, [], 'd').covered)

    def test_delete_grant_is_bounded_by_the_file_count(self):
        tree = F.Effect('file.delete', '/w/build')

        def deleting(count):
            return F.Facts(tool='terminal', effects=(tree,), details={'delete_counts': {'/w/build': [count, 0]}}).classified()
        grant = A.session_grant(self.scope, tree, 'g', 0.0, deleting(10))
        self.assertEqual(grant['max_files'], 10)
        self.assertTrue(A.covering(deleting(10), self.scope, {}, [grant], 'd').covered)
        self.assertFalse(A.covering(deleting(11), self.scope, {}, [grant], 'd').covered)
        self.assertFalse(A.covering(deleting(-1), self.scope, {}, [grant], 'd').covered)
        bare_rule = {'always': [{'operation': 'file.delete', 'target': '/w/build'}]}
        self.assertFalse(A.covering(deleting(2), self.scope, bare_rule, [], 'd').covered)

    def test_routine_only_calls_need_no_grant(self):
        self.assertFalse(A.covering(facts(F.Effect('file.read', '/a')), self.scope, {}, [], 'd').covered)


class PromptReachTests(unittest.TestCase):
    owners = frozenset({'me'})

    def gateway(self, **overrides):
        return {'will_ask': True, 'is_gateway': True, 'is_cli': False, 'platform': 'telegram', 'requester': 'me',
                'chat_type': 'dm', 'approvers': ['me'], 'approvers_only': False, 'admins': frozenset(), **overrides}

    def test_desktop_and_cli_prompt(self):
        # What a real desktop/TUI turn looks like: no platform, its source, and the gateway and CLI flags set.
        desktop = {'will_ask': True, 'platform': '', 'source': 'desktop', 'is_gateway': True, 'is_cli': True,
                   'approvers': ['*']}
        self.assertTrue(A.prompt_reach(desktop, frozenset())[0])
        self.assertTrue(A.prompt_reach({**desktop, 'source': 'tui'}, frozenset())[0])
        self.assertTrue(A.prompt_reach({'will_ask': True, 'platform': '', 'is_cli': True}, frozenset())[0])
        self.assertTrue(A.prompt_reach({'will_ask': True, 'platform': 'local', 'is_gateway': True}, frozenset())[0])

    def test_named_platforms_and_legacy_gateway_sessions_are_not_local(self):
        legacy = {'will_ask': True, 'platform': '', 'source': '', 'is_gateway': True, 'is_cli': True, 'approvers': ['*']}
        self.assertFalse(A.prompt_reach(legacy, frozenset())[0])
        for platform in ('desktop', 'tui', 'cli'):   # a plugin may register any platform name
            with self.subTest(platform=platform):
                self.assertFalse(A.prompt_reach({**legacy, 'platform': platform}, frozenset())[0])

    def test_hermes_would_not_ask(self):
        # cron, yolo, hermes -z, unattended turns and detached forks all make hermes_will_ask False
        self.assertFalse(A.prompt_reach({'will_ask': False, 'platform': 'desktop'}, self.owners)[0])
        self.assertFalse(A.prompt_reach({}, self.owners)[0])

    def test_api_server_and_unknown_surfaces(self):
        for platform in ('api_server', 'webhook', 'somethingnew'):
            with self.subTest(platform=platform):
                self.assertFalse(A.prompt_reach({'will_ask': True, 'platform': platform}, self.owners)[0])

    def test_drift_turns_prompting_off(self):
        ok, why = A.prompt_reach({'will_ask': True, 'platform': 'desktop'}, self.owners, drifted=True)
        self.assertFalse(ok)
        self.assertIn('changed', why)

    def test_gateway_answerer_rule(self):
        self.assertTrue(A.prompt_reach(self.gateway(), self.owners)[0])
        refused = {
            'default approvers': self.gateway(approvers=['*']),
            'approvers unset': self.gateway(approvers=None),
            'non-owner approver': self.gateway(approvers=['me', 'friend']),
            'non-owner requester': self.gateway(requester='stranger'),
            'non-owner admin': self.gateway(admins=frozenset({'me', 'mod'})),
            'admins unreadable': self.gateway(admins=None),
        }
        for name, context in refused.items():
            with self.subTest(name):
                self.assertFalse(A.prompt_reach(context, self.owners)[0])
        self.assertFalse(A.prompt_reach(self.gateway(), frozenset())[0])                 # empty owner list
        self.assertTrue(A.prompt_reach(self.gateway(approvers=[]), self.owners)[0])     # requester is the owner
        self.assertTrue(A.prompt_reach(self.gateway(requester='stranger', approvers_only=True), self.owners)[0])
        self.assertTrue(A.prompt_reach(self.gateway(requester=''), self.owners)[0])     # merged turn


class AutonomousTests(unittest.TestCase):
    def test_cron_authority_lookup(self):
        cron = {'job-1': {'chat': 'c', 'source': 'grant'}}
        self.assertEqual(A.cron_authority(cron, 'job-1')['chat'], 'c')
        self.assertIsNone(A.cron_authority(cron, 'job-2'))
        self.assertIsNone(A.cron_authority(cron, None))

    def test_maintenance_policy(self):
        delete = F.Facts(tool='memory', effects=(F.Effect('memory.delete', 'user'),))
        add = F.Facts(tool='memory', effects=(F.Effect('memory.write', 'user'),), details={'actions': ['add']})
        self.assertEqual(A.maintenance_verdict(delete), 'needs_owner')
        self.assertEqual(A.maintenance_verdict(add), 'fallback')

    def test_maintenance_rewrites_and_unknown_actions_need_the_owner(self):
        for action in ('patch', 'write_file', 'remove_file', '', 'whatever'):
            with self.subTest(action=action):
                rewrite = F.Facts(tool='skill_manage', effects=(F.Effect('skill.write', 'x'),),
                                  details={'actions': [action]})
                self.assertEqual(A.maintenance_verdict(rewrite), 'needs_owner')
        create = F.Facts(tool='skill_manage', effects=(F.Effect('skill.write', 'x'),), details={'actions': ['create']})
        self.assertEqual(A.maintenance_verdict(create), 'fallback')
        self.assertEqual(A.maintenance_verdict(F.Facts(tool='memory', effects=(F.Effect('memory.write', 'u'),))),
                         'needs_owner')


class LedgerTests(unittest.TestCase):
    def test_pending_entries_apply_and_lifted_do_not(self):
        evidence = {'ledger': [{'state': 'pending'}, {'state': 'lifted'}]}
        self.assertEqual(len(A.active_restrictions(evidence)), 1)

    def test_truncated_ledger_counts_as_a_restriction(self):
        self.assertEqual(len(A.active_restrictions({'ledger': [], 'ledger_truncated': True})), 1)


if __name__ == '__main__':
    unittest.main()
