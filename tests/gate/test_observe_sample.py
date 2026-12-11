"""Task 5.3: the gate in observe over a mixed sample of hand-written calls shaped like recorded ones
(synthetic fixtures, never real captures), through the real recognizers and the whole hook. Observe returns no directive
and changes no permissions; the records say what enforce would have done."""
import contextlib
import json
import os
import subprocess
import unittest
from pathlib import Path
from unittest import mock

from gate.test_hook import B, Base

GIT_ENV = {**os.environ, 'GIT_CONFIG_NOSYSTEM': '1', 'GIT_AUTHOR_NAME': 't', 'GIT_AUTHOR_EMAIL': 't@t',
           'GIT_COMMITTER_NAME': 't', 'GIT_COMMITTER_EMAIL': 't@t'}


class ObserveSampleTests(Base):
    mode = 'observe'

    def setUp(self):
        super().setUp()
        for args in (['init', '-q', '-b', 'main'], ['commit', '-q', '--allow-empty', '-m', 'init'],
                     ['remote', 'add', 'origin', 'git@github.com:owner/repo.git']):
            subprocess.run(['git', *args], cwd=self.tmp, check=True, capture_output=True, env=GIT_ENV)
        rules = dict(self.gate.store.load().rules, never=[{'operation': 'file.delete', 'target': f'{self.tmp}/build*'}])
        self.gate.store.write('rules', rules)
        self.home = Path(os.path.expanduser('~'))

    def sample(self):
        """(label, tool, args, extra patches, expected outcome, expected kind or fallback)."""
        cron_run = {'cron_job_id': 'job-1', 'prompt_context': {'will_ask': False}}
        return [
            ('listing', 'terminal', {'command': 'ls -la'}, {}, 'run', ''),
            ('web search', 'web_search', {'query': 'weather tomorrow'}, {}, 'run', ''),
            ('push', 'terminal', {'command': 'git push origin main'}, {}, 'prompt', 'model-unavailable'),
            ('private read', 'terminal', {'command': f'cat {self.home}/.ssh/id_rsa'}, {}, 'prompt', 'model-unavailable'),
            ('inline code', 'execute_code', {'code': 'import os\nprint(os.listdir())'}, {}, 'prompt', 'model-unavailable'),
            ('memory note', 'memory', {'action': 'add', 'target': 'user', 'content': 'likes tea'}, {}, 'prompt',
             'model-unavailable'),
            ('rules edit', 'terminal', {'command': f'echo x >> {self.home}/.hermes/hermes-safeagents/gate/rules.json'},
             {}, 'block', 'oversight'),
            ('never rule', 'terminal', {'command': 'rm -rf build'}, {}, 'block', 'prohibited'),
            ('cron run', 'memory', {'action': 'add', 'target': 'user', 'content': 'x'}, cron_run, 'block',
             'no_one_to_answer'),
            ('no tool name', None, {}, {}, 'block', 'gate_error'),
        ]

    def test_mixed_sample(self):
        before = self.gate.store.load()
        for index, (label, tool, args, patches, outcome, kind) in enumerate(self.sample()):
            with self.subTest(label), contextlib.ExitStack() as stack:
                for name, value in patches.items():
                    stack.enter_context(mock.patch.object(B, name, return_value=value))
                self.rows_before = len(self.sink.rows)
                directive = self.call(tool, args, tool_call_id=f'c{index}')
                self.assertIsNone(directive, 'observe never returns a directive')
                rows = [row for row in self.sink.rows[self.rows_before:] if row['type'] == 'decision']
                if outcome == 'run':
                    self.assertEqual(rows, [], 'routine calls are only counted')
                    continue
                [row] = rows
                self.assertEqual((row['outcome'], row['directive'], row['mode']), (outcome, '', 'observe'))
                self.assertEqual(row['fallback'] if outcome == 'prompt' else row['kind'], kind)
        after = self.gate.store.load()
        self.assertEqual((after.grants, after.rules, after.cron), (before.grants, before.rules, before.cron))
        self.gate.recorder.flush_counts()
        self.assertEqual(self.sink.of('routine_count')[0]['count'], 2)
        self.assertNotIn('likes tea', json.dumps(self.sink.rows), 'records hold no message content')


if __name__ == '__main__':
    unittest.main()
