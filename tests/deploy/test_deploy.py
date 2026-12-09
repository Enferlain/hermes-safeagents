"""scripts/deploy.py against temporary folders only: never the real plugin directory."""
import importlib.util
import os
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location('deploy_fixture', ROOT / 'scripts' / 'deploy.py')
deploy = importlib.util.module_from_spec(spec)
spec.loader.exec_module(deploy)


class DeployTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(dir=os.environ.get('TMPDIR'))
        self.addCleanup(temp.cleanup)
        base = Path(temp.name)
        self.source, self.target, self.backups = base / 'src', base / 'plugin', base / 'backups'
        self.files = [Path('__init__.py'), Path('plugin.yaml'), Path('hooks/telemetry.py'),
                      Path('pane/service.py'), Path('dashboard/manifest.json')]
        for rel in self.files:
            (self.source / rel).parent.mkdir(parents=True, exist_ok=True)
            (self.source / rel).write_text(f'new {rel}\n')
        # An installed flat layout, plus things the installer must not delete.
        self.target.mkdir()
        for name in ('__init__.py', 'telemetry.py', 'service.py', 'finding_titles.json'):
            (self.target / name).write_text(f'old {name}\n')
        (self.target / '__pycache__').mkdir()
        (self.target / '__pycache__' / 'service.cpython-314.pyc').write_bytes(b'\0')
        (self.target / 'private-observation').mkdir(mode=0o700)
        (self.target / 'private-observation' / 'calls.jsonl').write_text('{}\n')
        (self.target / 'notes.txt').write_text('mine\n')

    def test_plan_lists_flat_leftovers_and_leaves_private_records_and_unknown_files(self):
        install, remove, unknown = deploy.plan(self.source, self.target, self.files)
        self.assertEqual(install, self.files)
        self.assertEqual(set(remove), {Path('telemetry.py'), Path('service.py'), Path('finding_titles.json'),
                                       Path('__pycache__/service.cpython-314.pyc')})
        self.assertEqual(unknown, [Path('notes.txt')])

    def test_apply_backs_up_installs_verified_tree_and_removes_leftovers(self):
        backup, *_ = deploy.apply(self.source, self.target, self.files, self.backups, stamp='t')
        self.assertEqual((backup / 'service.py').read_text(), 'old service.py\n')
        self.assertEqual(self.backups.stat().st_mode & 0o777, 0o700)
        for rel in self.files:
            self.assertEqual((self.target / rel).read_text(), f'new {rel}\n')
            self.assertEqual((self.target / rel).stat().st_mode & 0o777, 0o644)
        self.assertFalse((self.target / 'service.py').exists())
        self.assertFalse((self.target / '__pycache__').exists())
        self.assertEqual((self.target / 'private-observation' / 'calls.jsonl').read_text(), '{}\n')
        self.assertEqual((self.target / 'notes.txt').read_text(), 'mine\n')
        self.assertEqual(list(self.target.glob('**/.deploy-*')), [])

    def test_fresh_target_needs_no_backup(self):
        fresh = self.target.parent / 'fresh'
        backup, *_ = deploy.apply(self.source, fresh, self.files, self.backups, stamp='t')
        self.assertIsNone(backup)
        self.assertEqual(sorted(p.relative_to(fresh) for p in fresh.rglob('*') if p.is_file()), sorted(self.files))

    def test_ships_exactly_the_tracked_package_files(self):
        files = deploy.tracked_files()
        self.assertIn(Path('pane/service.py'), files)
        self.assertIn(Path('desktop/plugin.js'), files)
        self.assertFalse(any('__pycache__' in p.parts for p in files))


if __name__ == '__main__':
    unittest.main()
