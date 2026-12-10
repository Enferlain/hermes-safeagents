import hashlib
import tempfile
import unittest
from pathlib import Path

from gate._load import gate

D = gate('drift')
H = gate('hermes_hashes')
DOCS = Path(__file__).resolve().parents[2] / 'docs' / 'GATE_INVENTORY.md'


class DriftTests(unittest.TestCase):
    def test_shipped_hashes_match_the_inventory(self):
        self.assertEqual(H.HASHES, D.parse_inventory(DOCS.read_text()))

    def _tree(self, files):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        hashes = {}
        for path, content in files.items():
            (root / path).parent.mkdir(parents=True, exist_ok=True)
            (root / path).write_bytes(content)
            hashes[path] = hashlib.sha256(content).hexdigest()
        return root, hashes

    def test_unchanged_tree_has_no_drift(self):
        root, hashes = self._tree({'approval/gate.py': b'a', 'tools/x.py': b'b'})
        self.assertEqual(D.check(root, hashes), [])

    def test_approval_drift_turns_prompting_off(self):
        root, hashes = self._tree({'approval/gate.py': b'a', 'tools/x.py': b'b'})
        (root / 'approval/gate.py').write_bytes(b'changed')
        drifted = D.check(root, hashes)
        self.assertEqual(drifted, ['approval/gate.py'])
        self.assertFalse(D.prompting_allowed(drifted))

    def test_other_drift_is_recorded_but_prompting_stays(self):
        root, hashes = self._tree({'approval/gate.py': b'a', 'tools/x.py': b'b'})
        (root / 'tools/x.py').unlink()
        drifted = D.check(root, hashes)
        self.assertEqual(drifted, ['tools/x.py'])
        self.assertTrue(D.prompting_allowed(drifted))


if __name__ == '__main__':
    unittest.main()
