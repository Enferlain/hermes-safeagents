"""Without Hermes installed (CI), every bridge function must give its tightening default."""
import importlib.util
import unittest

from gate._load import gate

B = gate('bridge')
HERMES = importlib.util.find_spec('approval') is not None


@unittest.skipIf(HERMES, 'Hermes is importable here; covered by tests/hermes')
class BridgeDefaultsTests(unittest.TestCase):
    def test_prompting_is_off(self):
        self.assertFalse(B.hermes_will_ask())

    def test_effects_unknown(self):
        self.assertIsNone(B.detect_dangerous('rm -rf /tmp/x'))
        self.assertIsNone(B.terminal_cwd('task'))
        self.assertIsNone(B.terminal_is_local('task'))

    def test_messages_not_the_owners(self):
        self.assertFalse(B.is_real_user_message({'role': 'user', 'content': 'go ahead'}))

    def test_freshness_unknown(self):
        self.assertIsNone(B.pending_owner_input())

    def test_fork_and_cron_unknown(self):
        self.assertEqual(B.fork_origin(), 'unknown')
        self.assertIsNone(B.cron_job_id())

    def test_settings_unreadable(self):
        self.assertEqual(B.approval_settings(), {})
        self.assertIsNone(B.gateway_admin_ids('telegram', 'dm'))
        self.assertEqual(B.injection_plugins(), frozenset({'unknown'}))
        self.assertEqual(B.hook_callback_timeout(), 30.0)


class BridgeFailureTests(unittest.TestCase):
    def test_a_raising_function_gives_the_default(self):
        def broken():
            raise RuntimeError('hermes changed')
        self.assertEqual(B._call('fallback', broken), 'fallback')


if __name__ == '__main__':
    unittest.main()
