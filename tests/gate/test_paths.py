import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from gate._load import gate

P = gate('paths')
B = gate('bridge')


def run(*args, cwd):
    subprocess.run(args, cwd=cwd, check=True, capture_output=True,
                   env={**os.environ, 'GIT_CONFIG_NOSYSTEM': '1', 'GIT_AUTHOR_NAME': 't', 'GIT_AUTHOR_EMAIL': 't@t',
                        'GIT_COMMITTER_NAME': 't', 'GIT_COMMITTER_EMAIL': 't@t'})


class PathTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=os.environ.get('TMPDIR'))
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)

    def test_relative_path_follows_terminal_directory(self):
        with mock.patch.object(B, 'terminal_is_local', return_value=True), \
                mock.patch.object(B, 'terminal_cwd', return_value='/repo/sub'):
            where = P.location('task')
        self.assertEqual(P.expand('build/out.txt', where.cwd), Path('/repo/sub/build/out.txt'))

    def test_workdir_overrides(self):
        with mock.patch.object(B, 'terminal_is_local', return_value=True), \
                mock.patch.object(B, 'terminal_cwd', return_value='/repo'):
            where = P.location('task', workdir='docs')
        self.assertEqual(where.cwd, Path('/repo/docs'))

    def test_non_local_backend_is_unknown(self):
        with mock.patch.object(B, 'terminal_is_local', return_value=False):
            where = P.location('task')
        self.assertFalse(where.local)
        self.assertTrue(where.unknown)

    def test_dynamic_parts_are_never_evaluated(self):
        for raw in ('$(whoami)/x', '`id`', '${OTHER}/x', '~root/x', '<(ls)'):
            with self.subTest(raw=raw), self.assertRaises(P.Unknown):
                P.expand(raw, Path('/repo'))
        self.assertEqual(P.expand('$HOME/a', None), Path(os.path.expanduser('~')) / 'a')

    def test_glob_over_budget_is_unknown(self):
        for i in range(30):
            (self.base / f'f{i}.txt').write_text('x')
        budget = P.Budget.seconds(5)
        budget.files = 10
        with self.assertRaises(P.Unknown):
            P.expand_glob(str(self.base / '*.txt'), None, budget)
        self.assertEqual(len(P.expand_glob(str(self.base / 'f1*.txt'), None, P.Budget.seconds(5))), 11)

    def test_path_facts(self):
        home = Path(os.path.expanduser('~'))
        self.assertTrue(P.path_facts([home])['home'])
        self.assertTrue(P.path_facts([Path('/mnt/c/Users')])['mnt_c'])
        self.assertTrue(P.path_facts([Path('/')])['drive_root'])

    def test_git_state_and_hostile_repository_config(self):
        repo = self.base / 'repo'
        repo.mkdir()
        run('git', 'init', '-q', cwd=repo)
        (repo / 'a.py').write_text('print(1)\n')
        run('git', 'add', 'a.py', cwd=repo)
        run('git', 'commit', '-qm', 'one', cwd=repo)
        marker = self.base / 'executed'
        run('git', 'config', 'core.fsmonitor', f'touch {marker}; echo', cwd=repo)
        run('git', 'config', 'filter.evil.clean', f'touch {marker}; cat', cwd=repo)
        (repo / '.gitattributes').write_text('*.py filter=evil\n')
        (repo / 'a.py').write_text('print(2)\n')
        (repo / 'new_test.py').write_text('x')
        state = P.git_state(repo / 'a.py', P.Budget.seconds(5))
        self.assertEqual(state.toplevel, repo)
        self.assertIn('a.py', state.changed)
        self.assertIn('new_test.py', state.changed)
        self.assertFalse(marker.exists(), 'repository-controlled command ran during resolution')

    def test_not_a_repository(self):
        self.assertIsNone(P.git_state(self.base, P.Budget.seconds(5)))


if __name__ == '__main__':
    unittest.main()
