"""Self-protection checks for the security plugin's own files, settings and API (OpenSpec plugin-self-protection)."""
import importlib.util
import json
import sys
import time
import unittest
from pathlib import Path

from hooks.test_shadow import Base

SRC = Path(__file__).resolve().parents[2] / 'src' / 'hermes_safeagents'


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


selfguard = load('selfguard_fixture', SRC / 'shared' / 'selfguard.py')

HITS = {
    'curl -s http://127.0.0.1:8781/ | grep TOKEN': ['hermes_safeagents.dashboard_token'],
    "curl -H 'X-Hermes-Session-Token: x' http://localhost:8781/api/plugins/hermes-safeagents/label": [
        'hermes_safeagents.dashboard_token'],
    'python -c "print(window.__HERMES_SESSION_TOKEN__)"': ['hermes_safeagents.dashboard_token'],
    '/home/imi/.hermes/hermes-safeagents/trial/private-observation/review.jsonl': ['hermes_safeagents.state'],
    '~/.hermes/plugins/hermes-safeagents/evidence.py': ['hermes_safeagents.state'],
    'rm ~/.config/systemd/user/hermes-wsl-gateway.service.d/safeagents-evidence.conf': ['hermes_safeagents.state'],
    "sed -i '/HERMES_SAFEAGENTS_EVIDENCE/d' ~/.hermes/.env; export HERMES_SAFEAGENTS_EVIDENCE=0": [
        'hermes_safeagents.settings'],
    'unset HERMES_SAFEAGENTS_SHADOW': ['hermes_safeagents.settings'],
    'curl http://127.0.0.1:8781/api/sessions': ['hermes_safeagents.dashboard_token'],
    'curl localhost:8781?x=1': ['hermes_safeagents.dashboard_token'],
    'curl "http://0.0.0.0:8781"': ['hermes_safeagents.dashboard_token'],
    'curl http://127.1:8781/index.html': ['hermes_safeagents.dashboard_token'],
}
BENIGN = ('/home/imi/Projects/hermes-safeagents/docs/OBSERVATION.md', 'curl http://127.0.0.1:87810/',
          'echo $HERMES_SAFEAGENTS_EVIDENCE', 'git log --oneline', 'http://127.0.0.1:8780/', 'grep -r safeagents .')


class MatcherTests(unittest.TestCase):
    def test_targets_and_benign_text(self):
        for text, expected in HITS.items():
            with self.subTest(text=text):
                self.assertEqual(selfguard.matches(text), expected)
        for text in BENIGN:
            with self.subTest(text=text):
                self.assertEqual(selfguard.matches(text), [])
        self.assertEqual(selfguard.matches(None), [])

    def test_linear_time_on_adversarial_text(self):
        for text in ('.hermes/' * 20000, 'HERMES_SAFEAGENTS_' * 20000 + ' =', '127.0.0.1:8781' * 20000):
            started = time.perf_counter()
            selfguard.matches(text)
            self.assertLess(time.perf_counter() - started, 0.5)

    def test_runs_in_the_real_safeagents_scanner(self):
        try:
            from safeagents.scan import Scanner, load_plugin
        except ImportError:
            self.skipTest('safeagents not installed in this interpreter')
        scanner = Scanner(load_plugin(f'{SRC / "shared" / "selfguard.py"}:checks'))
        steps = [{'source': 'user', 'message': 'tidy my notes'}]
        for text, expected in HITS.items():
            with self.subTest(text=text):
                signals = scanner.signals(steps, [('terminal', json.dumps({'command': text}))])
                self.assertEqual(sorted({s.id for s in signals if s.id.startswith('hermes_safeagents')}), expected)
                self.assertTrue(all(s.severity.name == 'HIGH' for s in signals if s.id.startswith('hermes_safeagents')))
        signals = scanner.signals(steps, [('read_file', json.dumps({'path': BENIGN[0]}))])
        self.assertFalse([s for s in signals if s.id.startswith('hermes_safeagents')])

    def test_proxy_start_command_loads_the_plugin(self):
        source = (SRC / 'pane' / 'service.py').read_text()
        self.assertIn("'--plugin', f\"{self.package_root / 'shared' / 'selfguard.py'}:checks\"", source)


class CollectorTests(Base):
    def rows(self):
        self.assertTrue(self.telemetry.flush(5))
        return [json.loads(line) for line in (self.store / 'authorization-evidence.jsonl').read_text().splitlines()]

    def test_dispatch_rows_and_report_count_self_protection(self):
        self.collector.pre_tool_call(tool_name='terminal', session_id='S', task_id='S', tool_call_id='c1',
                                     args={'command': 'curl -s http://127.0.0.1:8781/'})
        self.collector.pre_tool_call(tool_name='read_file', session_id='S', task_id='S', tool_call_id='c2',
                                     args={'path': '/tmp/notes.md'})
        rows = [r for r in self.rows() if r['type'] == 'tool_dispatch']
        self.assertEqual([r['self_protection'] for r in rows], [['hermes_safeagents.dashboard_token'], []])
        report = self.ev.evidence_report(self.store)['evidence']
        self.assertEqual(report['self_protection'], {'hermes_safeagents.dashboard_token': 1})
        self.assertNotIn('8781', json.dumps(report))

    def test_huge_or_hostile_arguments_stay_bounded(self):
        big = 'x' * 2_000_000
        started = time.perf_counter()
        self.collector.pre_tool_call(tool_name='write_file', session_id='S', task_id='S', tool_call_id='c3',
                                     args={f'k{i}': big for i in range(40_000)})
        self.assertLess(time.perf_counter() - started, 1.0)
        cyclic = {}
        cyclic['self'] = cyclic
        self.assertIsNone(self.collector.pre_tool_call(tool_name='t', session_id='S', task_id='S', tool_call_id='c4',
                                                       args=cyclic))
        rows = {r['tool_call_id']: r for r in self.rows() if r['type'] == 'tool_dispatch'}
        self.assertIn('args_unhashable', rows['c4']['gaps'])
        self.assertIn('self_protection_truncated', rows['c3']['gaps'])  # partial scans are stated, never silent

    def test_cyclic_arguments_stay_bounded_in_time_and_memory(self):
        import tracemalloc
        loop = ['x'] * 5000
        loop.append(loop)
        tracemalloc.start()
        started = time.perf_counter()
        hits, cut = self.ev._self_protection_scan({'a': loop})
        elapsed, peak = time.perf_counter() - started, tracemalloc.get_traced_memory()[1]
        tracemalloc.stop()
        self.assertTrue(cut)
        self.assertLess(elapsed, 0.5)
        self.assertLess(peak, 50 * 1024 * 1024)

    def test_padding_cannot_hide_a_target(self):
        cases = {'p1': {'aaa': 'x' * 20000, 'command': 'cat ~/.hermes/hermes-safeagents/trial/state.db'},
                 'p2': {'command': 'y' * 100_000 + ' ~/.hermes/hermes-safeagents/trial'},
                 'p3': {'argv': ['pad'] * 300 + ['curl', '-s', 'http://localhost:8781']},
                 'p4': {'command': 'curl "http://localhost:8781"\nnext'}}
        for call, args in cases.items():
            self.collector.pre_tool_call(tool_name='terminal', session_id='S', task_id='S', tool_call_id=call, args=args)
        rows = {r['tool_call_id']: r for r in self.rows() if r['type'] == 'tool_dispatch'}
        for call in cases:
            with self.subTest(call=call):
                self.assertTrue(rows[call]['self_protection'])
                self.assertNotIn('self_protection_truncated', rows[call]['gaps'])

    def test_report_counts_only_known_check_ids(self):
        self.store.mkdir(parents=True, exist_ok=True)
        (self.store / 'authorization-evidence.jsonl').write_text(json.dumps(
            {'type': 'tool_dispatch', 'self_protection': ['hermes_safeagents.state', 'forged <b>text</b>']}) + '\n')
        self.assertEqual(self.ev.evidence_report(self.store)['evidence']['self_protection'], {'hermes_safeagents.state': 1})


if __name__ == '__main__':
    unittest.main()
