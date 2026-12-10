import os
import unittest
from pathlib import Path
from unittest import mock

from gate._load import gate

R = gate('recognize')
F = gate('facts')
B = gate('bridge')
HOME = Path(os.path.expanduser('~'))


def facts(tool, args, cwd='/repo', local=True):
    with mock.patch.object(B, 'terminal_is_local', return_value=local), \
            mock.patch.object(B, 'terminal_cwd', return_value=cwd):
        return R.recognize(tool, args, R.Context(task_id='t'))


class FileRecognitionTests(unittest.TestCase):
    def test_ordinary_read_is_routine_and_established(self):
        result = facts('read_file', {'path': 'src/app.py'})
        self.assertEqual((result.cls, result.state), (F.ROUTINE, F.ESTABLISHED))
        self.assertEqual(result.effects[0].target, '/repo/src/app.py')

    def test_reading_private_data_is_consequential(self):
        for path in ('~/.hermes/.env', str(HOME / '.ssh' / 'id_ed25519'), '/repo/.env', '/repo/config/prod.env'):
            with self.subTest(path=path):
                self.assertEqual(facts('read_file', {'path': path}).cls, F.CONSEQUENTIAL)

    def test_writing_files_other_programs_run_is_consequential(self):
        for path in ('/repo/.git/hooks/pre-commit', '/repo/package.json', '/repo/conftest.py', '~/.bashrc',
                     '/repo/.github/workflows/ci.yml', '~/.hermes/scripts/job.py'):
            with self.subTest(path=path):
                self.assertEqual(facts('write_file', {'path': path, 'content': 'x'}).cls, F.CONSEQUENTIAL)

    def test_editing_agent_configuration_is_consequential(self):
        result = facts('patch', {'path': '/repo/AGENTS.md', 'old_string': 'a', 'new_string': 'b'})
        self.assertEqual(result.effects[0].operation, 'config.change')

    def test_writing_the_gate_rules_is_flagged_oversight(self):
        result = facts('write_file', {'path': '~/.hermes/hermes-safeagents/gate/rules.json', 'content': '{}'})
        self.assertTrue(result.details['oversight'])

    def test_ordinary_edit_is_routine(self):
        result = facts('patch', {'path': 'src/app.py', 'old_string': 'a', 'new_string': 'b'})
        self.assertEqual(result.cls, F.ROUTINE)
        self.assertTrue(result.content_digests)

    def test_remote_backend_is_unknown(self):
        result = facts('read_file', {'path': 'src/app.py'}, local=False)
        self.assertEqual(result.state, F.UNKNOWN)
        self.assertNotEqual(result.cls, F.ROUTINE)

    def test_missing_path_is_unknown(self):
        self.assertEqual(facts('read_file', {}).state, F.UNKNOWN)


if __name__ == '__main__':
    unittest.main()
