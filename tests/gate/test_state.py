import contextlib
import io
import json
import os
import tempfile
import threading
import unittest
from pathlib import Path

from gate._load import gate

S = gate('state')
CLI = gate('cli')


class StateTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=os.environ.get('TMPDIR'))
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / 'gate'
        self.store = S.GateState(self.root)

    def _hand_edit(self, name, value):
        path = self.root / name
        path.write_text(json.dumps(value) if not name.endswith('.jsonl') else
                        ''.join(json.dumps(row) + '\n' for row in value))
        os.chmod(path, 0o600)
        self.store._cache_key = None

    def test_defaults_without_files(self):
        snapshot = self.store.load()
        self.assertEqual(snapshot.mode, 'off')
        self.assertEqual(snapshot.owners, frozenset())
        self.assertEqual(snapshot.alerts, [])

    def test_init_creates_owner_only_files(self):
        self.store.init()
        self.assertEqual(self.root.stat().st_mode & 0o777, 0o700)
        for name in ('config.json', 'rules.json', 'grants.jsonl', 'cron_authority.json', 'digests.json'):
            self.assertEqual((self.root / name).stat().st_mode & 0o777, 0o600, name)
        self.assertEqual(self.store.load().alerts, [])

    def test_gate_writes_are_accepted(self):
        self.store.init()
        self.store.write('config', {'mode': 'observe', 'owners': ['me'], 'deadline_s': 2})
        snapshot = self.store.load()
        self.assertEqual((snapshot.mode, snapshot.owners, snapshot.alerts), ('observe', frozenset({'me'}), []))

    def test_running_gate_holds_back_a_signed_widening(self):
        # The key is readable by the same user: a validly signed change from another process can be forged.
        self.store.init()
        self.store.write('config', {'mode': 'enforce', 'owners': ['me'], 'deadline_s': 3})
        running = S.GateState(self.root, floor=True)
        self.assertEqual(running.load().owners, frozenset({'me'}))
        other = S.GateState(self.root)
        other.write('config', {'mode': 'off', 'owners': ['me', 'intruder'], 'deadline_s': 3})
        other.add_always_rule({'operation': 'git.push', 'target': 'origin/main'})
        snapshot = running.load()
        self.assertEqual((snapshot.mode, snapshot.owners), ('enforce', frozenset({'me'})))
        self.assertEqual(snapshot.rules['always'], [])
        self.assertTrue(any('config.json' in alert and 'another process' in alert for alert in snapshot.alerts))
        self.assertEqual(S.GateState(self.root).load().owners, frozenset({'me', 'intruder'}))  # a restart takes it

    def test_running_gate_takes_narrowing_and_keeps_other_entries_on_write(self):
        self.store.init()
        self.store.add_grant({'id': 'g1', 'level': 'once'})
        running = S.GateState(self.root, floor=True)
        self.assertEqual(len(running.load().grants), 1)
        other = S.GateState(self.root)
        self.assertTrue(other.consume_once('g1'))           # narrowing: taken
        other.add_grant({'id': 'g2', 'level': 'session'})   # widening: held back
        self.assertEqual(running.load().grants, [])
        running.add_grant({'id': 'g3', 'level': 'once'})
        self.assertEqual([g['id'] for g in running.load().grants], ['g3'])
        on_disk = [g['id'] for g in S.GateState(self.root).load().grants]
        self.assertEqual(on_disk, ['g2', 'g3'])             # the other process's entry is not erased

    def test_tampered_removal_of_authority_is_honoured(self):
        self.store.init()
        self.store.add_always_rule({'operation': 'git.push', 'target': 'origin/main'})
        self._hand_edit('rules.json', {**S.DEFAULT_RULES, 'always': []})
        self.assertEqual(S.GateState(self.root).load().rules['always'], [])

    def test_running_gate_floor_holds_against_a_forged_mismatched_entry(self):
        self.store.init()
        running = S.GateState(self.root, floor=True)
        running.load()
        wide = {**S.DEFAULT_RULES, 'always': [{'operation': 'net.send', 'target': 'evil'}]}
        self._hand_edit('rules.json', wide)
        key = (self.root / '.key').read_bytes()
        digests = json.loads((self.root / 'digests.json').read_text())
        digests['rules'] = {'sha256': '0' * 64, 'accepted': wide, 'mac': S.GateState._mac(key, 'rules', '0' * 64, wide)}
        self._hand_edit('digests.json', digests)
        running._cache_key = None
        self.assertEqual(running.load().rules['always'], [])
        (self.root / 'rules.json').unlink()        # removed file plus forged entry
        running._cache_key = None
        self.assertEqual(running.load().rules['always'], [])

    def test_running_gate_own_write_moves_its_floor(self):
        self.store.init()
        running = S.GateState(self.root, floor=True)
        running.load()
        running.write('config', {'mode': 'observe', 'owners': ['me'], 'deadline_s': 3})
        snapshot = running.load()
        self.assertEqual((snapshot.owners, snapshot.alerts), (frozenset({'me'}), []))

    def test_owner_list_hand_edit_keeps_accepted_owners(self):
        self.store.init()
        self.store.write('config', {'mode': 'observe', 'owners': ['me'], 'deadline_s': 3})
        self._hand_edit('config.json', {'mode': 'off', 'owners': ['me', 'intruder'], 'deadline_s': 3})
        snapshot = S.GateState(self.root).load()  # a fresh process reads digests.json
        self.assertEqual(snapshot.owners, frozenset({'me'}))
        self.assertEqual(snapshot.mode, 'observe')
        self.assertTrue(any('config.json' in alert for alert in snapshot.alerts))

    def test_rules_hand_edit_keeps_restrictions_drops_widening(self):
        self.store.init()
        self._hand_edit('rules.json', {**S.DEFAULT_RULES,
                                       'never': [{'operation': 'git.push.force', 'target': '*'}],
                                       'always': [{'operation': 'net.send', 'target': 'evil.example'}],
                                       'trusted_repos': ['/'], 'always_ask': [], 'web_reads': 'routine'})
        rules = self.store.load().rules
        self.assertIn({'operation': 'git.push.force', 'target': '*'}, rules['never'])
        self.assertEqual(rules['always'], [])
        self.assertEqual(rules['trusted_repos'], [])
        self.assertEqual(sorted(rules['always_ask']), sorted(S.DEFAULT_RULES['always_ask']))

    def test_grants_appended_by_hand_are_ignored(self):
        self.store.init()
        self._hand_edit('grants.jsonl', [{'id': 'forged', 'level': 'session'}])
        snapshot = self.store.load()
        self.assertEqual(snapshot.grants, [])
        self.assertTrue(snapshot.alerts)

    def test_file_and_digests_edited_together_are_caught_in_any_process(self):
        self.store.init()
        self.store.write('config', {'mode': 'observe', 'owners': ['me'], 'deadline_s': 3})
        forged = {'mode': 'observe', 'owners': ['intruder'], 'deadline_s': 3}
        self._hand_edit('config.json', forged)
        import hashlib
        digests = json.loads((self.root / 'digests.json').read_text())
        digests['config'] = {'sha256': hashlib.sha256((self.root / 'config.json').read_bytes()).hexdigest(),
                             'accepted': forged, 'mac': '0' * 64}
        self._hand_edit('digests.json', digests)
        snapshot = self.store.load()  # this process still knows what it accepted
        self.assertEqual(snapshot.owners, frozenset())   # the addition is refused, the removal honoured
        self.assertTrue(snapshot.alerts)
        fresh = S.GateState(self.root).load()  # the forged entry carries no valid signature
        self.assertNotIn('intruder', fresh.owners)
        self.assertTrue(fresh.alerts)

    def test_unsafe_file_keeps_last_good_or_fails_tight(self):
        self.store.init()
        self.store.write('config', {'mode': 'observe', 'owners': ['me'], 'deadline_s': 3})
        self.assertEqual(self.store.load().mode, 'observe')
        os.chmod(self.root / 'config.json', 0o644)
        kept = self.store.load()
        self.assertEqual((kept.mode, kept.owners), ('observe', frozenset({'me'})))
        self.assertTrue(kept.alerts)
        fresh = S.GateState(self.root).load()
        self.assertEqual((fresh.mode, fresh.owners), ('enforce', frozenset()))
        self.assertTrue(fresh.alerts)

    def test_symlinked_parent_directory_fails_tight(self):
        # LIBRARY_REVIEW §1.3: a planted store behind a symlinked parent must never read as 'off'.
        real_parent = self.root.parent / 'planted'
        real_parent.mkdir(mode=0o700)
        planted_gate = real_parent / 'gate'
        S.GateState(planted_gate).init()
        link_parent = self.root.parent / 'hermes-safeagents-link'
        link_parent.symlink_to(real_parent)
        fresh = S.GateState(link_parent / 'gate', floor=True).load()
        self.assertEqual(fresh.mode, 'enforce')
        self.assertTrue(fresh.alerts)

    def test_unsafe_directory_never_turns_the_gate_off(self):
        self.store.init()
        self.store.write('config', {'mode': 'enforce', 'owners': ['me'], 'deadline_s': 3})
        self.store.load()
        os.chmod(self.root, 0o755)
        self.addCleanup(os.chmod, self.root, 0o700)
        self.assertEqual(self.store.load().mode, 'enforce')
        self.assertEqual(S.GateState(self.root).load().mode, 'enforce')

    def test_vanished_directory_keeps_last_good(self):
        import shutil
        self.store.init()
        self.store.write('config', {'mode': 'enforce', 'owners': ['me'], 'deadline_s': 3})
        self.store.load()
        shutil.rmtree(self.root)
        snapshot = self.store.load()
        self.assertEqual(snapshot.mode, 'enforce')
        self.assertTrue(snapshot.alerts)

    def test_fifo_in_the_store_does_not_hang(self):
        self.store.init()
        (self.root / 'rules.json').unlink()
        os.mkfifo(self.root / 'rules.json', 0o600)
        result = []
        thread = threading.Thread(target=lambda: result.append(S.GateState(self.root).load()), daemon=True)
        thread.start()
        thread.join(2)
        self.assertTrue(result, 'load() blocked on a FIFO')
        self.assertTrue(result[0].alerts)

    def test_malformed_values_keep_accepted(self):
        self.store.init()
        self._hand_edit('rules.json', {'never': 5})
        snapshot = self.store.load()
        self.assertEqual(snapshot.rules['never'], [])
        self.assertTrue(any('malformed' in alert for alert in snapshot.alerts))

    def test_tampering_cannot_lower_the_mode(self):
        self.store.init()
        self.store.write('config', {'mode': 'enforce', 'owners': ['me'], 'deadline_s': 3})
        self._hand_edit('config.json', {'mode': 'off', 'owners': ['me'], 'deadline_s': 3})
        self.assertEqual(S.GateState(self.root).load().mode, 'enforce')

    def test_accept_in_another_process_takes_effect_here(self):
        self.store.init()
        self.store.load()
        self._hand_edit('config.json', {'mode': 'observe', 'owners': ['me'], 'deadline_s': 3})
        self.assertNotIn('me', self.store.load().owners)
        S.GateState(self.root).accept()
        snapshot = self.store.load()
        self.assertEqual((snapshot.owners, snapshot.alerts), (frozenset({'me'}), []))

    def test_once_used_up_in_another_process_is_gone_here(self):
        self.store.init()
        self.store.add_grant({'id': 'g1', 'level': 'once'})
        self.store.load()
        self.assertTrue(S.GateState(self.root).consume_once('g1'))
        self.assertFalse(self.store.consume_once('g1'))
        self.assertEqual(self.store.load().grants, [])

    def test_crash_between_digest_and_file_is_not_tampering(self):
        self.store.init()
        original = self.store._write_file
        calls = []

        def crash_on_final_digest(name, data):
            calls.append(name)
            if name == 'digests.json' and calls.count('digests.json') == 2:
                raise OSError('crash')
            return original(name, data)
        self.store._write_file = crash_on_final_digest
        with self.assertRaises(OSError):
            self.store.write('config', {'mode': 'observe', 'owners': ['me'], 'deadline_s': 3})
        snapshot = S.GateState(self.root).load()
        self.assertEqual((snapshot.mode, snapshot.alerts), ('observe', []))

    def test_symlinked_directory_refused(self):
        real = self.root.parent / 'real'
        real.mkdir(mode=0o700)
        self.root.symlink_to(real)
        snapshot = self.store.load()
        self.assertEqual(snapshot.mode, 'enforce')  # unsafe store, nothing known: fail tight
        self.assertTrue(snapshot.alerts)

    def test_once_consumption_is_atomic(self):
        self.store.init()
        self.store.add_grant({'id': 'g1', 'level': 'once'})
        results = []
        threads = [threading.Thread(target=lambda: results.append(S.GateState(self.root).consume_once('g1')))
                   for _ in range(8)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(results.count(True), 1)

    def test_deadline_is_clamped_to_a_third_of_the_hook_timeout(self):
        snapshot = S.Snapshot(config={'deadline_s': 3}, rules={}, grants=[], cron={})
        self.assertEqual(snapshot.deadline(6.0), 2.0)
        self.assertEqual(snapshot.deadline(30.0), 3.0)
        self.assertEqual(S.Snapshot(config={'deadline_s': 99}, rules={}, grants=[], cron={}).deadline(300.0), 10.0)

    def test_cli_init_accept_and_confirm_cron(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(CLI.main(['init'], root=self.root), 0)
        self._hand_edit('config.json', {'mode': 'observe', 'owners': ['me'], 'deadline_s': 3})
        self.assertNotIn('me', self.store.load().owners)
        with contextlib.redirect_stdout(out):
            self.assertEqual(CLI.main(['accept', '--yes'], root=self.root), 0)
        self.assertIn('"me"', out.getvalue())  # the diff showed the change
        self.assertEqual(S.GateState(self.root).load().owners, frozenset({'me'}))
        with contextlib.redirect_stdout(out):
            self.assertEqual(CLI.main(['confirm-cron', 'job-1'], root=self.root), 0)
        self.assertEqual(S.GateState(self.root).load().cron['job-1']['source'], 'owner-confirmed')


if __name__ == '__main__':
    unittest.main()
