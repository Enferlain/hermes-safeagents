"""Repository metadata that has to stay in step across files."""
import json
import re
import tomllib
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PACKAGE = ROOT / 'src' / 'hermes_safeagents'


class VersionTests(unittest.TestCase):
    def test_one_version_across_pyproject_plugin_and_dashboard_manifest(self):
        project = tomllib.loads((ROOT / 'pyproject.toml').read_text())['project']['version']
        plugin = re.search(r'^version:\s*(\S+)\s*$', (PACKAGE / 'plugin.yaml').read_text(), re.M).group(1)
        manifest = json.loads((PACKAGE / 'dashboard' / 'manifest.json').read_text())['version']
        self.assertEqual({'pyproject.toml': project, 'plugin.yaml': plugin, 'manifest.json': manifest},
                         dict.fromkeys(('pyproject.toml', 'plugin.yaml', 'manifest.json'), project))


if __name__ == '__main__':
    unittest.main()
