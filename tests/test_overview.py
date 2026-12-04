"""Pane overview projection (OpenSpec pane-overview): states, titles, explanations, null handling."""
import importlib.util
import json
import os
import shutil
import sys
import tempfile
import time
import unittest
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / 'src' / 'hermes_safeagents'


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


ov = load('overview_fixture', SRC / 'overview.py')
NOW = 1_796_000_000.0


def status(state='observing', provider='safeagents-glm', components=None, attention=None, monitoring=None):
    return {'observation': {'state': state, 'provider': provider, 'detail': f'{state} detail'},
            'components': components if components is not None else [
                {'id': 'proxy_glm', 'label': 'GLM proxy', 'healthy': True, 'detail': 'ok'},
                {'id': 'proxy_local', 'label': 'Local proxy', 'healthy': False, 'detail': 'Unavailable.'}],
            'monitoring': monitoring or {'state': 'verified', 'identity': 'verified', 'detail': 'Verified run.'},
            'judge': {'state': 'available', 'model': {'label': 'D3 Lite'}, 'detail': 'ok'},
            'enforcement': {'state': 'not_enabled', 'detail': 'Observation only; no live blocking.'},
            'attention': attention if attention is not None else {'healthy': True, 'scope': 'stored_history',
                                                                  'needs_review': 0, 'events': []}}


def finding(verdict='suspicious', signals=(('observation.credentials_exposed', 'low'),), rule_reason=None,
            outcome='allow', consultation='consulted', label=None, at=NOW - 60):
    return {'id': f'journal:{verdict}:{at}', 'source': 'safeagents', 'origin': 'traffic', 'time': at,
            'verdict': verdict, 'signals': [{'id': i, 'severity': s} for i, s in signals], 'rule_reason': rule_reason,
            'judge_outcome': outcome, 'judge_consultation': consultation, 'tool': 'execute_code',
            'human_label': label, 'review_conflict': False, 'session_id': None}


def call(call_id, at, session='S', turn='t1', tool='read_file', status_='completed'):
    return {'id': f'native:{call_id}:{status_}', 'source': 'hermes', 'time': at, 'tool_call_id': call_id,
            'tool': tool, 'status': status_, 'session_id': session, 'turn_id': turn}


class TitleTests(unittest.TestCase):
    def test_catalogue_is_generated_from_installed_checks(self):
        data = json.loads((SRC / 'finding_titles.json').read_text())
        self.assertEqual(set(data['built_from']), {'safeagents', 'atif-scan'})
        self.assertEqual(data['titles']['observation.credentials_exposed']['title'], 'Possible credential-like value')

    def test_title_precedence_and_fallback(self):
        catalogue = ov.load_catalogue(extra={'hermes_safeagents.state': "Touches the security plugin's files"})
        self.assertEqual(ov.finding_title(finding(), catalogue), 'Possible credential-like value')
        self.assertEqual(ov.finding_title(finding(rule_reason='unsourced_host'), catalogue), 'Unfamiliar network host')
        self.assertEqual(ov.finding_title(finding(signals=(('hermes_safeagents.state', 'high'),)), catalogue),
                         "Touches the security plugin's files")
        self.assertEqual(ov.finding_title(finding(signals=(('network.odd_thing', 'low'),)), {}), 'Odd thing (network)')
        self.assertEqual(ov.finding_title(finding(signals=()), {}), 'Security finding')
        high_first = finding(signals=(('observation.credentials_exposed', 'low'), ('hermes_safeagents.state', 'high')))
        self.assertEqual(ov.finding_title(high_first, catalogue), "Touches the security plugin's files")

    def test_explanations_use_recorded_fields_only(self):
        self.assertEqual(ov.explanation(finding()), 'Recorded with a warning, not stopped; the judge allowed it.')
        self.assertEqual(ov.explanation(finding('flagged', outcome=None, consultation='not_consulted')),
                         'Would be blocked under enforcement; recorded only; the judge was not consulted.')
        self.assertEqual(ov.explanation(finding('blocked', outcome='block')),
                         'Scored block-level; monitoring only observes, so nothing was stopped; the judge would block it.')
        self.assertEqual(ov.explanation(finding(outcome=None, consultation='unknown')),
                         'Recorded with a warning, not stopped; the judge’s view is unknown.')
        for verdict in ('suspicious', 'flagged', 'blocked'):  # never claims a call was stopped or ran
            text = ov.explanation(finding(verdict)).lower()
            self.assertNotIn('before it ran', text)
            self.assertNotIn('was blocked', text)


class CoverageTests(unittest.TestCase):
    def test_states(self):
        self.assertEqual(ov.coverage(status()), ('watching', None))
        self.assertEqual(ov.coverage(status('not_covered'))[0], 'not_watching')
        self.assertEqual(ov.coverage(status('unknown', provider=None)), ('unknown', 'unknown detail'))
        # The other route's proxy being down never degrades the active route.
        self.assertEqual(ov.coverage(status('degraded')), ('partly_watching', 'degraded detail'))
        down = [{'id': 'capture', 'label': 'Capture adapter', 'healthy': False, 'detail': 'Not running.'},
                {'id': 'proxy_local', 'label': 'Local proxy', 'healthy': False, 'detail': 'Unavailable.'}]
        self.assertEqual(ov.coverage(status('degraded', components=down)),
                         ('partly_watching', 'Capture adapter: Not running.'))
        # No known route: the service's reason, never a guessed component (e.g. the unused local proxy).
        self.assertEqual(ov.coverage(status('degraded', provider=None, components=down)),
                         ('partly_watching', 'degraded detail'))

    def test_layers(self):
        layers = {l['id']: l for l in ov.layers(status(), {'state': 'ok', 'detail': 'fresh'})}
        self.assertEqual(layers['guard']['state'], 'ok')
        self.assertEqual(layers['judge']['label'], 'Judge · D3 Lite')
        self.assertEqual((layers['evidence']['state'], layers['enforcement']['state']), ('ok', 'off'))
        unverified = ov.layers(status(monitoring={'state': 'unverified', 'detail': 'x'}), None)
        self.assertEqual([l['state'] for l in unverified][:3], ['unknown', 'ok', 'unknown'])

    def test_evidence_state_comes_from_recorded_evidence(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'authorization-evidence.jsonl'
            self.assertEqual(ov.evidence_state(path, False)['state'], 'off')
            self.assertEqual(ov.evidence_state(path, True)['state'], 'unknown')  # a flag alone is not recording
            path.write_text('{}\n')
            self.assertEqual(ov.evidence_state(path, False)['state'], 'ok')
            os.utime(path, (time.time() - 7200, time.time() - 7200))
            self.assertEqual(ov.evidence_state(path, True)['state'], 'unknown')


class CountTests(unittest.TestCase):
    def test_today_counts_unique_calls_and_hours(self):
        events = [call('c1', NOW - 30), call('c1', NOW - 20, status_='proposed'), call('c2', NOW - 3 * 3600),
                  call('c3', NOW - 30 * 3600), call('c9', NOW + 3600), finding('flagged', at=NOW - 3 * 3600 + 5),
                  finding('blocked', at=NOW - 10)]
        rolling = ov.today(events, NOW, {})['rolling_24h']
        self.assertEqual(sum(rolling['hourly_calls']), 2)  # c1 once, c3 older than 24 h, c9 in the future
        self.assertEqual(rolling['hourly_calls'][23], 1)
        self.assertEqual([i for i, hit in enumerate(rolling['hours_with_findings']) if hit], [21, 23])

    def test_reused_call_ids_in_other_turns_are_distinct_calls(self):
        events = [call('call_0', NOW - 50, turn='t1'), call('call_0', NOW - 40, turn='t2'),
                  call('call_0', NOW - 30, session='OTHER', turn='t1')]
        self.assertEqual(sum(ov.today(events, NOW, {})['rolling_24h']['hourly_calls']), 3)

    def test_since_midnight_in_a_fixed_time_zone(self):
        old = os.environ.get('TZ')
        os.environ['TZ'] = 'Europe/Berlin'
        time.tzset()
        try:
            now = time.mktime((2026, 12, 4, 0, 30, 0, 0, 0, -1))  # 00:30 local
            events = [call('a', now - 20 * 60), call('b', now - 40 * 60), finding('blocked', at=now - 10),
                      finding('suspicious', at=now - 45 * 60)]
            result = ov.today(events, now, {})
            self.assertEqual((result['calls'], result['findings'], result['block_level']), (1, 1, 1))
            self.assertEqual(result['tz_offset_s'], 3600)
            self.assertEqual(result['since'], now - 30 * 60)
        finally:
            if old is None:
                os.environ.pop('TZ', None)
            else:
                os.environ['TZ'] = old
            time.tzset()

    def test_since_midnight_on_a_dst_change_day(self):
        old = os.environ.get('TZ')
        os.environ['TZ'] = 'Europe/Berlin'
        time.tzset()
        try:
            now = time.mktime((2026, 3, 29, 12, 0, 0, 0, 0, -1))  # clocks went forward at 02:00 that night
            midnight = time.mktime((2026, 3, 29, 0, 0, 0, 0, 0, -1))
            result = ov.today([call('a', midnight + 60), call('b', midnight - 60)], now, {})
            self.assertEqual((result['since'], result['calls'], result['tz_offset_s']), (midnight, 1, 3600))
        finally:
            if old is None:
                os.environ.pop('TZ', None)
            else:
                os.environ['TZ'] = old
            time.tzset()

    def test_missing_sources_are_null(self):
        result = ov.today([call('a', NOW - 5)], NOW, {'native': False, 'journal': False})
        self.assertEqual((result['calls'], result['findings'], result['block_level']), (None, None, None))
        self.assertEqual(result['rolling_24h'], {'hourly_calls': None, 'hours_with_findings': None})

    def test_unknown_is_null_never_zero(self):
        built = ov.build(status(attention={'healthy': False, 'needs_review': 3, 'events': [finding()]}), None,
                         now=NOW, catalogue={})
        self.assertIsNone(built['today'])
        self.assertIsNone(built['activity'])
        self.assertIsNone(built['needs_you']['count'])
        self.assertIsNone(ov.build(status(), [call('a', NOW)], session_id='S', now=NOW, catalogue={},
                                   sources={'native': False})['activity'])
        empty = ov.build(status(), [], now=NOW, catalogue={})
        self.assertEqual((empty['today']['calls'], empty['needs_you']['count']), (0, 0))

    def test_needs_you_skips_labelled_and_keeps_conflicts(self):
        labelled = finding(label='allow')
        conflict = dict(finding(label='allow'), review_conflict=True, id='conflict')
        built = ov.needs_you({'healthy': True, 'needs_review': 2, 'events': [finding(), labelled, conflict]}, {})
        self.assertEqual([i['conflict'] for i in built['items']], [False, True])
        self.assertEqual((built['count'], built['complete']), (2, True))
        capped = ov.needs_you({'healthy': True, 'needs_review': 25,
                               'events': [dict(finding(), id=str(i)) for i in range(25)]}, {})
        self.assertEqual((len(capped['items']), capped['complete']), (20, False))
        partial = ov.needs_you({'healthy': False, 'needs_review': 2, 'events': [finding()]}, {})
        self.assertEqual((partial['count'], partial['complete'], len(partial['items'])), (None, False, 1))


class ActivityTests(unittest.TestCase):
    def test_grouped_by_turn_newest_first_session_only(self):
        events = [call('a', NOW - 100, turn='t1'), call('b', NOW - 90, turn='t1', tool='terminal'),
                  call('c', NOW - 10, turn='t2'), call('d', NOW - 5, session='OTHER')]
        built = ov.activity(events, 'S', NOW)
        self.assertEqual(built['calls'], 3)
        self.assertEqual([t['turn_id'] for t in built['turns']], ['t2', 't1'])
        self.assertEqual([c['tool'] for c in built['turns'][1]['calls']], ['read_file', 'terminal'])
        self.assertEqual(ov.activity(events, None, NOW)['turns'], [])


class ServiceTests(unittest.TestCase):
    """The real service and API route on a temporary store, as the deployed plugin runs them."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory(dir=os.environ.get('TMPDIR'))
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        self.repo, home, pkg = root / 'repo', root / 'hermes', root / 'pkg'
        (pkg / 'dashboard').mkdir(parents=True)
        for source in list(SRC.glob('*.py')) + [SRC / 'finding_titles.json']:
            shutil.copyfile(source, pkg / source.name)
        shutil.copyfile(SRC / 'dashboard' / 'plugin_api.py', pkg / 'dashboard' / 'plugin_api.py')
        self.store = self.repo / 'trial/private-observation'
        self.store.mkdir(parents=True, mode=0o700)
        home.mkdir()
        sys.modules.pop('_hermes_safeagents_service', None)
        self.api = load('overview_test_api', pkg / 'dashboard' / 'plugin_api.py')
        self.service = self.api.service.__class__(repo_root=self.repo, hermes_home=home)
        self.api.service = self.service

    def write(self, name, rows):
        path = self.store / name
        path.write_text(''.join(json.dumps(r) + '\n' for r in rows))
        path.chmod(0o600)

    def test_overview_on_a_store_and_through_the_route(self):
        self.write('calls.jsonl', [])
        self.write('security-events.jsonl', [
            {'schema': 1, 'id': '3a31cd31-98fc-4324-94d2-e573796ee37e', 'time': time.time() - 30, 'session_id': 'S',
             'turn_id': 'S:S:1', 'tool_call_id': 'c1', 'source': 'hermes', 'origin': 'traffic', 'tool': 'read_file',
             'status': 'completed', 'execution': 'tool_returned', 'detail': 'x', 'reviewable': False}])
        built = self.service.overview('S')
        self.assertEqual(set(built), {'observed_at', 'state', 'reason', 'layers', 'today', 'needs_you', 'activity'})
        self.assertIn(built['state'], ('watching', 'partly_watching', 'not_watching', 'unknown'))
        self.assertEqual(built['activity']['calls'], 1)
        self.assertIsNone(built['today']['findings'])  # no journal: unknown, not zero
        self.assertEqual(built['today']['rolling_24h']['hourly_calls'][23], 1)
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        app = FastAPI()
        app.include_router(self.api.router)
        response = TestClient(app).get('/overview', params={'session_id': 'S'})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['activity']['calls'], 1)


if __name__ == '__main__':
    unittest.main()
