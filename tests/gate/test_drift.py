import types
import unittest
from pathlib import Path

from gate._load import gate

D = gate('drift')
H = gate('hermes_hashes')
DOCS = Path(__file__).resolve().parents[2] / 'docs' / 'GATE_INVENTORY.md'


def _fake_importer(modules):
    def load(name):
        if name not in modules:
            raise ImportError(name)
        mod = types.ModuleType(name)
        for attr, value in modules[name].items():
            setattr(mod, attr, value)
        return mod
    return load


class DriftTests(unittest.TestCase):
    def test_shipped_hashes_match_the_inventory(self):
        self.assertEqual(H.HASHES, D.parse_inventory(DOCS.read_text()))

    def test_matching_contracts_have_no_drift(self):
        contracts = {'approval.gate': ('_presence',), 'tools.terminal_tool': ('tool_session_cwd',)}
        importer = _fake_importer({'approval.gate': {'_presence': lambda: None},
                                   'tools.terminal_tool': {'tool_session_cwd': lambda: None}})
        self.assertEqual(D.check(contracts, importer=importer), [])
        self.assertTrue(D.prompting_allowed([]))

    def test_approval_contract_drift_turns_prompting_off(self):
        contracts = {'approval.gate': ('_presence', '_yolo_active'), 'tools.terminal_tool': ('tool_session_cwd',)}
        importer = _fake_importer({'approval.gate': {'_presence': lambda: None},
                                   'tools.terminal_tool': {'tool_session_cwd': lambda: None}})
        drifted = D.check(contracts, importer=importer)
        self.assertEqual(drifted, ['approval.gate:_yolo_active'])
        self.assertFalse(D.prompting_allowed(drifted))

    def test_non_approval_contract_drift_is_recorded_but_prompting_stays(self):
        contracts = {'approval.gate': ('_presence',), 'tools.terminal_tool': ('tool_session_cwd',)}
        importer = _fake_importer({'approval.gate': {'_presence': lambda: None}})
        drifted = D.check(contracts, importer=importer)
        self.assertEqual(drifted, ['tools.terminal_tool'])
        self.assertTrue(D.prompting_allowed(drifted))

    def test_non_callable_symbol_counts_as_drift_except_contextvars(self):
        contracts = {'approval.gate': ('_presence',), 'agent.session_worktrees': ('_calling_agent',)}
        importer = _fake_importer({'approval.gate': {'_presence': 'not-callable'},
                                   'agent.session_worktrees': {'_calling_agent': object()}})
        drifted = D.check(contracts, importer=importer)
        self.assertEqual(drifted, ['approval.gate:_presence'])
        self.assertFalse(D.prompting_allowed(drifted))


if __name__ == '__main__':
    unittest.main()
