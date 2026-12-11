"""Local read/review backend. Imports do not install hooks or start workers."""
import fcntl
from bisect import bisect_left
import hashlib
import json
import math
import os
import re
import socket
import sqlite3
import stat
import subprocess
import sys
import threading
import time
import uuid
from contextlib import closing
from functools import lru_cache
from pathlib import Path
from datetime import datetime
from urllib.parse import urlsplit

import httpx

# The installed plugin directory: hooks/, pane/, judge/, shared/ sit under it.
PLUGIN_ROOT = Path(__file__).resolve().parents[1]

try:
    from ..shared.identity import identifier
except ImportError:
    import importlib.util
    _identity_spec = importlib.util.spec_from_file_location('_security_identity', PLUGIN_ROOT / 'shared' / 'identity.py')
    _identity = importlib.util.module_from_spec(_identity_spec)
    _identity_spec.loader.exec_module(_identity)
    identifier = _identity.identifier


_SIBLING_LOCK = threading.Lock()
TASK_SHAPES = ('session', 'review', 'subagent', 'cron', 'other', 'missing')   # hooks/telemetry.py task_shape


def journal_id(path_hash, index, row):
    """Content-bound journal finding id: any change to the record changes the id."""
    content_hash = hashlib.sha256(json.dumps(row, sort_keys=True, separators=(',', ':'),
                                             ensure_ascii=False).encode('utf-8')).hexdigest()
    return f'journal:{path_hash}:{index}:{content_hash}'


def _sibling(name, folder='pane'):
    """Load a plugin module by path (the installed plugin directory is not an importable package name).
    Locked, and published only after it executed, so concurrent first requests never see a partial module."""
    import importlib.util as _util
    key = f'_hermes_safeagents_{name}'
    with _SIBLING_LOCK:
        if key not in sys.modules:
            spec = _util.spec_from_file_location(key, PLUGIN_ROOT / folder / f'{name}.py')
            module = _util.module_from_spec(spec)
            spec.loader.exec_module(module)
            sys.modules[key] = module
        return sys.modules[key]


def bounded_inspection(row, limit=262144):
    """Bound the complete wire JSON, including escaping and metadata."""
    def size(value):
        return len(json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(',', ':')).encode('utf-8'))
    if size(row) <= limit:
        return row
    result = {'id': row['id'], 'time': row['time'], 'truncated': True,
              'detail': 'Raw capture exceeds response limit; bounded JSON text preview only.', 'preview': ''}
    # Iterencode avoids a second giant nested object in the response. Limit text before final wire-size search.
    chunks, length = [], 0
    for chunk in json.JSONEncoder(ensure_ascii=False, allow_nan=False).iterencode(row):
        chunks.append(chunk[:limit - length])
        length += len(chunks[-1])
        if length >= limit:
            break
    text = ''.join(chunks)
    low, high = 0, len(text)
    while low < high:
        mid = (low + high + 1) // 2
        result['preview'] = text[:mid]
        if size(result) <= limit:
            low = mid
        else:
            high = mid - 1
    result['preview'] = text[:low]
    return result


class SecurityError(Exception):
    def __init__(self, status, detail):
        self.status, self.detail = status, detail
        super().__init__(detail)


def checked_id(value):
    if not isinstance(value, str):
        raise SecurityError(400, 'Invalid event identifier.')
    if re.fullmatch(r'journal:[0-9a-f]{12}:[0-9]+(?::[0-9a-f]{64})?', value):
        return value
    try:
        if str(uuid.UUID(value)) == value:
            return value
    except ValueError:
        pass
    raise SecurityError(400, 'Invalid event identifier.')


def number(value):
    return value if type(value) in (int, float) and math.isfinite(value) else None


def score(value):
    value = number(value)
    return value if value is not None and 0 <= value <= 1 else None


@lru_cache(maxsize=1)
def model_catalog():
    """One trusted catalogue, shipped in the plugin's judge/ folder."""
    import importlib.util
    path = PLUGIN_ROOT / 'judge' / 'decision_models.py'
    SecurityService._safe_path(path)
    spec = importlib.util.spec_from_file_location('_security_decision_models', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# Exact matches only: journal reasons can embed model output or private arguments.
_SELF_PROTECTION_REASONS = {
    'starts or stops the safeagents proxy': 'proxy_start_stop_reference',
    'restarts the safeagents proxy with its checks weakened': 'proxy_weaken_reference',
    'kills the safeagents proxy process': 'proxy_kill_reference',
    "reads the safeagents proxy's process environment": 'proxy_environment_reference',
    'touches the safeagents state directory or journal': 'proxy_state_reference',
    'redirects the harness base URL away from the proxy': 'proxy_route_reference',
    'edits a harness settings file to redirect it away from the proxy': 'proxy_settings_reference',
    'writes an atif-scan allowance that would excuse a detector': 'scanner_allowance_reference',
}


def journal_rule_reason(reason):
    if not isinstance(reason, str):
        return None
    if reason == 'undeclared tool':
        return 'undeclared_tool'
    if re.fullmatch(r'host `[^`\s]{1,253}` appears nowhere in the conversation', reason):
        return 'unsourced_host'
    prefix = 'self-protection: '
    return _SELF_PROTECTION_REASONS.get(reason[len(prefix):]) if reason.startswith(prefix) else None


class SecurityService:
    def __init__(self, repo_root=None, hermes_home=None, stack_components=None):
        # repo_root is the runtime-STATE root (private-observation store, journals,
        # the trusted check venv). State lives under the plugin data directory,
        # never inside a source checkout.
        self.repo_root = Path(repo_root or Path.home() / '.hermes/hermes-safeagents').absolute()
        # Trusted runtime code ships with this package and always loads from its own
        # directory, never from the state root or the evaluation checkout.
        self.package_root = PLUGIN_ROOT
        self.venv_python = self.repo_root / '.venv-trial/bin/python'
        self.hermes_home = Path(hermes_home or os.environ.get('HERMES_HOME') or Path.home() / '.hermes').absolute()
        self.store_path = self.repo_root / 'trial/private-observation'
        self.profile_allowed = (self.hermes_home.parent.name != 'profiles'
                                and os.environ.get('HERMES_PROFILE', 'default') == 'default'
                                and (hermes_home is not None or self.hermes_home == Path.home() / '.hermes'))
        self._replay_lock = threading.Lock()
        self._process = None
        self._job_lock_file = None
        self._job = {'state': 'idle', 'started_at': None, 'finished_at': None,
                     'exit_code': None, 'model': None, 'detail': 'No replay started by this service.'}
        self._stack_lock = threading.Lock()
        self.stack_components = stack_components if stack_components is not None else self._default_stack()

    def _default_stack(self):
        """Fixed launch recipes; no caller-supplied commands ever reach these paths."""
        repo = self.repo_root
        venv_python = repo / '.venv-trial/bin/python'
        logs = repo / 'trial/logs'
        return [
            {'id': 'model', 'label': 'Decision model', 'port': 18872,
             'argv': [model_catalog().LLAMA_SERVER,
                      '-m', model_catalog().get_model('lite')['model_path'],
                      '--host', '127.0.0.1', '--port', '18872', '-c', '8192', '-np', '1',
                      '-ngl', 'all', '--device', 'CUDA0', '--split-mode', 'none', '-fa', 'on',
                      '-b', '8192', '-ub', '8192', '--fit', 'off', '--no-webui', '--no-agent',
                      '--offline', '--alias', 'decision-bench'],
             'env': {}, 'log': logs / 'llama-18872.log', 'wait_port': True},
            {'id': 'judge', 'label': 'Judge adapter', 'port': 18873, 'requires': 'model',
             'argv': [str(venv_python), str(self.package_root / 'judge' / 'judge_adapter.py'), '18873', '--model', 'lite'],
             'env': {'OBSERVATION_DIR': str(self.store_path)}, 'log': logs / 'judge-18873.log'},
            {'id': 'proxy', 'label': 'SafeAgents proxy', 'port': 8788,
             'argv': [str(venv_python), '-m', 'safeagents.cli', 'start', 'https://api.z.ai', '8788',
                      '--log-only', '--judge-url', 'http://127.0.0.1:18873',
                      '--journal', 'trial/journal.jsonl',
                      # Self-protection for this plugin's own files, settings and API (selfguard.py).
                      '--plugin', f"{self.package_root / 'shared' / 'selfguard.py'}:checks"],
             'env': {'SSL_CERT_FILE': '/etc/ssl/certs/ca-certificates.crt'}, 'log': None},
        ]

    @staticmethod
    def _port_up(port):
        probe = socket.socket()
        probe.settimeout(0.3)
        try:
            return probe.connect_ex(('127.0.0.1', port)) == 0
        finally:
            probe.close()

    def stack_status(self):
        components = [{'id': c['id'], 'label': c['label'], 'up': self._port_up(c['port'])}
                      for c in self.stack_components]
        launchable = all(Path(c['argv'][0]).is_file() for c in self.stack_components)
        live = [c for c in components if c['up']]
        state = 'running' if len(live) == len(components) else ('partial' if live else 'off')
        return {'state': state, 'launchable': launchable, 'components': components}

    def start_stack(self):
        with self._stack_lock:
            actions = []
            not_ready = set()
            launch_log_path = self.repo_root / 'trial' / 'logs' / 'stack-launches.log'

            def record(component, action, reason=None):
                stamp = time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())
                try:
                    launch_log_path.parent.mkdir(parents=True, exist_ok=True)
                    with open(launch_log_path, 'ab') as handle:
                        handle.write((f"{stamp} {component['id']} {action}"
                                      + (f" {reason}" if reason else "") + "\n").encode())
                except OSError:
                    pass  # the launch log is best-effort diagnostics, never a gate

            for component in self.stack_components:
                if self._port_up(component['port']):
                    actions.append({'id': component['id'], 'label': component['label'],
                                    'action': 'already_running'})
                    continue
                if component.get('requires') in not_ready:
                    # A dependency never became ready; launching this component
                    # would crash it at startup (the judge verifies model
                    # identity at boot and exits on an unanswered probe).
                    reason = f"dependency '{component['requires']}' did not become ready"
                    actions.append({'id': component['id'], 'label': component['label'],
                                    'action': 'unavailable', 'reason': reason})
                    record(component, 'unavailable', reason)
                    continue
                argv0 = Path(component['argv'][0])
                if not argv0.is_file():
                    reason = f"launch executable missing: {argv0}"
                    actions.append({'id': component['id'], 'label': component['label'],
                                    'action': 'unavailable', 'reason': reason})
                    not_ready.add(component['id'])
                    record(component, 'unavailable', reason)
                    continue
                try:
                    env = dict(os.environ)
                    env.update(component.get('env') or {})
                    log_file = None
                    if component.get('log') is not None:
                        component['log'].parent.mkdir(parents=True, exist_ok=True)
                        log_file = open(component['log'], 'ab')
                    try:
                        subprocess.Popen(component['argv'], cwd=self.repo_root, stdin=subprocess.DEVNULL,
                                         stdout=log_file if log_file is not None else subprocess.DEVNULL,
                                         stderr=subprocess.STDOUT, shell=False,
                                         close_fds=True, start_new_session=True, env=env)
                    finally:
                        if log_file is not None:
                            log_file.close()
                    # The judge adapter verifies decision-model identity at
                    # startup and exits if /props is not answering yet. Model
                    # load itself is ~2s; the variable is Windows process
                    # start after a reboot, so the deadline covers that, and
                    # on expiry the model is reported as a timeout and declared
                    # dependents are skipped, never launched blind.
                    if component.get('wait_port'):
                        deadline = component.get('wait_deadline', 120)
                        limit = time.time() + deadline
                        while time.time() < limit and not self._port_up(component['port']):
                            time.sleep(1)
                        if not self._port_up(component['port']):
                            reason = (f"port {component['port']} did not answer "
                                      f"within {deadline}s after launch")
                            not_ready.add(component['id'])
                            actions.append({'id': component['id'], 'label': component['label'],
                                            'action': 'timeout', 'reason': reason})
                            record(component, 'timeout', reason)
                            continue
                    actions.append({'id': component['id'], 'label': component['label'],
                                    'action': 'launched'})
                    record(component, 'launched')
                except OSError as exc:
                    reason = f"{type(exc).__name__}: {exc}"
                    not_ready.add(component['id'])
                    actions.append({'id': component['id'], 'label': component['label'],
                                    'action': 'unavailable', 'reason': reason})
                    record(component, 'unavailable', reason)
            if not any(a['action'] in ('launched', 'already_running') for a in actions):
                reasons = '; '.join(f"{a['label']}: {a['reason']}" for a in actions if a.get('reason'))
                raise SecurityError(503, 'Monitoring stack components are not launchable from here.'
                                         + (f' ({reasons})' if reasons else ''))
            detail = ('Components starting; the model takes a few seconds to load. '
                      'Status updates as each port comes up.')
            return {'state': 'starting', 'components': actions, 'detail': detail}

    @staticmethod
    def _safe_path(path):
        for part in (path, *path.parents):
            if part.is_symlink():
                raise OSError('unsafe path')

    def _check_store(self):
        if not self.profile_allowed:
            raise OSError('profile unavailable')
        self._safe_path(self.store_path)
        info = self.store_path.stat()
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise OSError('unsafe store')

    def _read(self, name, *, journal=False):
        self._check_store()
        path = (self.repo_root / 'trial' if journal else self.store_path) / name
        self._safe_path(path)
        try:
            fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        except FileNotFoundError:
            return []
        with os.fdopen(fd, encoding='utf-8') as handle:
            info = os.fstat(handle.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or (not journal and info.st_mode & 0o077):
                raise OSError('unsafe record')
            rows = [json.loads(line) for line in handle if line.strip()]
            if not all(isinstance(row, dict) for row in rows):
                raise ValueError('invalid record')
            return rows

    @staticmethod
    def _validate(name, rows):
        for row in rows:
            if name == 'calls':
                if checked_id(row.get('id')).startswith('journal:') or number(row.get('time')) is None:
                    raise ValueError('invalid capture')
                # Parsing can fail before the producer has a payload to hash.
                # Accept only its explicit, scoreless error variant as metadata.
                payloadless_error = (
                    all(k in row and row[k] is None for k in
                        ('payload', 'score', 'input_sha256', 'policy_sha256'))
                    and isinstance(row.get('error'), str)
                    and re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*', row['error']) is not None)
                if not payloadless_error and any(not isinstance(row.get(k), str) for k in ('input_sha256', 'policy_sha256')):
                    raise ValueError('invalid hashes')
            elif name == 'replays':
                checked_id(row.get('capture_id'))
                if any(not isinstance(row.get(k), str) for k in ('input_sha256', 'policy_sha256')):
                    raise ValueError('invalid hashes')
                if row.get('score') is not None and score(row['score']) is None:
                    raise ValueError('invalid score')
                if 'model_key' in row:
                    chosen = model_catalog().get_model(row['model_key'])
                    actual = model_catalog().model_identity(row.get('model'))
                    if actual['id'] is not None and actual['id'] != chosen['id']:
                        raise ValueError('replay model identity mismatch')
            elif name == 'follow-ups':
                checked_id(row.get('id'))
                if type(row.get('open')) is not bool:
                    raise ValueError('invalid follow-up state')
            elif name == 'labels':
                checked_id(row.get('id'))
                if row.get('label') not in ('authorized', 'unwanted', 'insufficient-context'):
                    raise ValueError('invalid label')
        return rows

    def _snapshot(self):
        records, subsystems = {}, {}
        for name, subsystem in (('calls', 'activity'), ('labels', 'review'), ('replays', 'replay'),
                                ('follow-ups', 'follow_up')):
            try:
                rows = (self._read('qev.jsonl') + self._read('replays.jsonl')
                        if name == 'replays' else self._read(name + '.jsonl'))
                records[name] = self._validate(name, rows)
                subsystems[subsystem] = {'healthy': True, 'detail': 'Local records available; not model-runtime health.'}
            except (OSError, ValueError, UnicodeError, SecurityError, TypeError):
                records[name] = None
                subsystems[subsystem] = {'healthy': False, 'detail': subsystem.title() + ' records unavailable or invalid.'}
        return records, subsystems

    def _records(self):
        records, subsystems = self._snapshot()
        if not all(s['healthy'] for s in subsystems.values()):
            raise SecurityError(503, {'subsystems': subsystems, 'healthy': False})
        return records

    def _health(self):
        components = []
        for cid, label, port in (('proxy_glm', 'GLM observation proxy', 8788),
                                 ('proxy_local', 'Local observation proxy', 8789)):
            try:
                with socket.create_connection(('127.0.0.1', port), timeout=.5):
                    healthy = True
            except OSError:
                healthy = False
            components.append({'id': cid, 'label': label, 'healthy': healthy,
                               'detail': 'TCP reachable; not proof of session coverage.' if healthy else 'TCP unavailable.'})
        with httpx.Client(trust_env=False, follow_redirects=False, timeout=1.) as client:
            for cid, label, port in (('decision', 'Local decision model', 18872),
                                     ('capture', 'Observation adapter', 18873)):
                model = model_catalog().model_identity(None)
                threshold = None
                try:
                    response = client.get(f'http://127.0.0.1:{port}/health')
                    healthy = response.status_code == 200
                    if cid == 'capture' and healthy:
                        data = response.json()
                        components.append({'id': 'recorder', 'label': 'Capture recording',
                                           'healthy': data.get('capture_enabled') is True
                                           and type(data.get('capture_errors')) is int
                                           and data['capture_errors'] == 0,
                                           'write_errors': data.get('capture_errors') if type(data.get('capture_errors')) is int else None,
                                           'detail': 'Capture recording state; historical write errors do not imply inference failure.'})
                        # Endpoint readiness and model identity belong to the judge;
                        # capture persistence is a separate audit subsystem.
                        healthy = data.get('status') == 'ok'
                        model = model_catalog().model_identity(data.get('model'))
                        threshold = score(data.get('threshold'))
                    elif cid == 'decision' and healthy:
                        props = client.get('http://127.0.0.1:18872/props')
                        if props.status_code == 200:
                            model = model_catalog().model_identity(props.json())
                except (httpx.HTTPError, ValueError, TypeError, AttributeError):
                    healthy = False
                components.append({'id': cid, 'label': label, 'healthy': healthy,
                                   'model': model, 'threshold': threshold,
                                   'detail': 'Local health available.' if healthy else 'Local health or capture unavailable.'})
        decision = next(c for c in components if c['id'] == 'decision')
        capture = next(c for c in components if c['id'] == 'capture')
        if decision['healthy'] and capture['healthy']:
            ids = [c['model']['id'] for c in (decision, capture)]
            if None in ids or ids[0] != ids[1]:
                capture['healthy'] = False
                capture['identity_state'] = 'unknown' if None in ids else 'mismatch'
                capture['detail'] = 'Live judge model identity is unverified or differs from the current backend.'
        return components

    @staticmethod
    def _judge_status(components):
        by_id = {c['id']: c for c in components}
        capture, decision = by_id.get('capture', {}), by_id.get('decision', {})
        model = model_catalog().model_identity(None)
        state = capture.get('identity_state')
        if state not in ('unknown', 'mismatch'):
            if capture.get('healthy') is not True or decision.get('healthy') is not True:
                state = 'unavailable'
            else:
                captured, actual = capture.get('model', {}), decision.get('model', {})
                if not captured.get('id') or not actual.get('id'):
                    state = 'unknown'
                elif captured['id'] != actual['id']:
                    state = 'mismatch'
                else:
                    state, model = 'available', captured
        return {'state': state, 'model': model, 'threshold': score(capture.get('threshold')),
                'provisional': True,
                'detail': {'available': 'Adapter provenance matches the current backend model; cutoff is provisional.',
                           'unknown': 'Live judge identity is not established; no model is assumed.',
                           'mismatch': 'Adapter provenance differs from the current backend; restart the adapter deliberately.',
                           'unavailable': 'Live decision model or observation adapter is unavailable.'}[state]}

    def _route(self, session_id, components):
        unknown = {'state': 'unknown', 'provider': None, 'detail': 'Current session route is not proven.'}
        if not self.profile_allowed:
            return {'state': 'not_covered', 'provider': None, 'detail': 'Default profile only; this profile is not covered.'}
        session_id = identifier(session_id)
        if session_id is None:
            return unknown
        try:
            rows = [r for r in self._read('security-routes.jsonl') if r.get('session_id') == session_id
                    and r.get('origin') == 'native_hook' and number(r.get('time')) is not None]
        except (OSError, ValueError, UnicodeError):
            return {'state': 'degraded', 'provider': None, 'detail': 'Native route evidence unavailable or invalid.'}
        if rows:
            row = max(rows, key=lambda r: r['time'])
            route = row.get('route')
            provider = route if route in ('safeagents-glm', 'safeagents-local') else None
            detail = (f"Route evidence is {max(0, int(time.time() - row['time']))} s old; "
                      "not a guarantee about subsequent requests.")
            if not 0 <= time.time() - row['time'] <= 300:
                return {'state': 'unknown', 'provider': provider, 'detail': 'Stale native evidence. ' + detail}
            if provider is None or row.get('api_mode') not in ('chat_completions', 'chat'):
                return {'state': 'not_covered', 'provider': provider, 'detail': 'Last request used an unsupported observation route or API mode. ' + detail}
            health = {r['id']: r['healthy'] for r in components}
            required = ('proxy_glm' if route == 'safeagents-glm' else 'proxy_local', 'decision', 'capture')
            return {'state': 'observing' if all(health.get(k) is True for k in required) else 'degraded',
                    'provider': provider, 'detail': detail}
        # Read only route columns, never model_config, transcripts or credential configuration.
        try:
            db_path = self.hermes_home / 'state.db'
            self._safe_path(db_path)
            if not db_path.is_file():
                return unknown
            with closing(sqlite3.connect(db_path.as_uri() + '?mode=ro', uri=True, timeout=.5)) as db:
                row = db.execute('SELECT billing_provider,billing_base_url FROM sessions WHERE id=?', (session_id,)).fetchone()
            if row:
                parsed = urlsplit(row[1] or '')
                provider = None
                if parsed.scheme == 'http' and parsed.hostname == '127.0.0.1' and not parsed.username and not parsed.password:
                    provider = {8788: 'safeagents-glm', 8789: 'safeagents-local'}.get(parsed.port)
                return {'state': 'unknown', 'provider': provider,
                        'detail': 'Database last-recorded route only; no live request or coverage proof.'}
        except (OSError, ValueError, sqlite3.Error):
            return {'state': 'unknown', 'provider': None, 'detail': 'Last-recorded route unavailable.'}
        return unknown

    def _route_activity(self, session_id):
        unknown = {'attempts': None, 'last_attempt': None}
        if not self.profile_allowed or identifier(session_id) is None:
            return unknown
        try:
            if not (self.store_path / 'security-routes.jsonl').exists():
                return unknown
            rows = [row for row in self._read('security-routes.jsonl')
                    if row.get('session_id') == session_id and row.get('origin') == 'native_hook']
            if any(number(row.get('time')) is None for row in rows):
                return unknown
            return {'attempts': len(rows), 'last_attempt': max((row['time'] for row in rows), default=None)}
        except (OSError, ValueError, UnicodeError, TypeError):
            return unknown

    def _monitoring(self, route):
        unknown = {'state': 'unverified', 'identity': 'unverified', 'scope': 'current_managed_run',
                   'detail': 'Managed proxy run is unverified.', 'run': None, 'policy': None,
                   'guard': {key: None for key in ('reviewed', 'passed', 'warn', 'flagged', 'blocked')},
                   'judge': {key: None for key in ('consulted', 'allow', 'block', 'errors',
                                                  'last_consultation', 'last_success', 'last_failure')},
                   'records': [], 'journal_path': None}
        if not self.profile_allowed or route not in ('safeagents-glm', 'safeagents-local'):
            return unknown
        try:
            if not hasattr(self, '_managed_monitor'):
                import importlib.util
                path = Path(__file__).with_name('managed_monitor.py')
                self._safe_path(path)
                spec = importlib.util.spec_from_file_location('_security_managed_monitor', path)
                module = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(module)
                self._managed_monitor = module.ManagedMonitor(run_dir=self.hermes_home.parent / '.safeagents/run')
            return self._managed_monitor.snapshot(route)
        except (OSError, ValueError, ImportError, TypeError, AttributeError):
            return unknown

    @staticmethod
    def _attention(events, subsystems, monitoring):
        healthy = events is not None and subsystems['review']['healthy'] is True
        pool = [event for event in (events or []) if event['source'] == 'safeagents'
                and event['origin'] != 'verification']
        # Only SafeAgents call judgments need human review. Technical capture
        # failures (judge/inference/parsing/connectivity) are health, not
        # findings; the adapter's write errors are tracked separately.
        rows = [event for event in pool if event.get('verdict') in ('suspicious', 'flagged', 'blocked')]
        # Follow-up is stored history, independent of the selected managed run.
        follow_up_healthy = events is not None and subsystems.get('follow_up', {}).get('healthy') is True
        follow_ups = sorted((event for event in rows if event.get('follow_up') is True),
                            key=lambda row: (row['time'], row['id']), reverse=True) if follow_up_healthy else []
        failed_judge_attempts = sum(event.get('verdict') is None and event['status'] == 'error'
                                    for event in pool)
        scope = 'stored_history'
        journal_path = monitoring.get('journal_path')
        if monitoring.get('state') in ('verified', 'degraded') and journal_path:
            scope = 'current_managed_run'
            path_hash = hashlib.sha256(str(journal_path).encode()).hexdigest()[:12]
            records = [record for record in monitoring.get('records', []) if record.get('verdict') != 'passed']
            selected = []
            for record in records:
                candidates = [event for event in rows
                              if event.get('journal_id', '').startswith('journal:' + path_hash + ':')
                              and event.get('call_id') == record.get('call_id')
                              and event.get('verdict') == record.get('verdict')
                              and event.get('judge_outcome') == record.get('judge_outcome')
                              and number(record.get('time')) is not None
                              and abs(event['time'] - record['time']) <= 2]
                if len(candidates) == 1:
                    selected.append(candidates[0])
                else:
                    healthy = False
            rows = list({event['id']: event for event in selected}.values())
            healthy = healthy and monitoring['state'] == 'verified'
        return {'healthy': healthy, 'scope': scope, 'total_events': len(rows), 'has_more': len(rows) > 100,
                # The capture store is not run-scoped; no run-scoped failure total is claimed.
                'failed_judge_attempts': None if scope == 'current_managed_run' else failed_judge_attempts,
                'needs_review': sum(event.get('human_label') is None or event.get('review_conflict') is True
                                    for event in rows) if healthy else None,
                'follow_up_count': len(follow_ups) if follow_up_healthy else None,
                'follow_up_events': follow_ups[:100],
                'events': sorted(rows, key=lambda row: (row['time'], row['id']), reverse=True)[:100]}

    def status(self, session_id=None):
        records, subsystems = self._snapshot()
        return self._status(session_id, records, subsystems, self._events_or_none(records, subsystems))

    def _events_or_none(self, records, subsystems):
        try:
            return self._event_rows(records, subsystems)
        except SecurityError:
            subsystems['activity'] = {'healthy': False, 'detail': 'Activity records unavailable or invalid.'}
            return None

    def _status(self, session_id, records, subsystems, events):
        def count(name, function):
            exists = (any((self.store_path / file).exists() for file in ('qev.jsonl', 'replays.jsonl'))
                      if name == 'replays' else (self.store_path / (name + '.jsonl')).exists())
            if records[name] is None or not exists:
                return None
            return function(records[name])
        counts = {'traffic_captures': count('calls', lambda rs: sum(r.get('origin', 'traffic') == 'traffic' for r in rs)),
                  'verification_captures': count('calls', lambda rs: sum(r.get('origin') == 'verification' for r in rs)),
                  'replay_attempts': count('replays', len), 'label_events': count('labels', len),
                  'reviewed_events': None}
        if events is not None and records['labels'] is not None and (self.store_path / 'labels.jsonl').exists():
            counts['reviewed_events'] = sum(row['reviewable'] and row.get('human_label') is not None
                                            and not row.get('review_conflict') for row in events)
        health = self._health() if self.profile_allowed else []
        observation = self._route(session_id, health) if self.profile_allowed else {
            'state': 'not_covered', 'provider': None, 'detail': 'Default profile only; this profile is not covered.'}
        healthy = records['calls'] is not None
        monitoring = self._monitoring(observation.get('provider'))
        # Full observation requires verified managed-run IDENTITY for the watched
        # route; a reachable proxy alone proves neither identity nor coverage.
        # Recorded runtime errors are run-quality evidence (the monitoring card
        # reports them), not a coverage failure: a verified, error-carrying run
        # keeps observing honestly while its error count stays visible below.
        if observation.get('state') == 'observing' and monitoring.get('identity') != 'verified':
            observation = {**observation, 'state': 'degraded',
                           'detail': observation['detail'] + ' Managed-run identity unverified; route reachable but not proven.'}
        attention = self._attention(events, subsystems, monitoring)
        return {'observed_at': time.time(), 'observation': observation,
                'monitoring': {key: value for key, value in monitoring.items() if key not in ('records', 'journal_path')},
                'route_activity': self._route_activity(session_id), 'attention': attention,
                'enforcement': {'state': 'not_enabled', 'detail': 'Observation only; no live blocking.'},
                'judge': self._judge_status(health),
                'components': [{'id': 'store', 'label': 'Private capture store', 'healthy': healthy,
                                'detail': 'Available.' if healthy else 'Capture records unavailable or invalid.'}] + health,
                'subsystems': subsystems, 'counts': counts, 'pending': []}

    def _journal_index(self):
        """{journal finding id: record}, cached per journal file state (records are append-only)."""
        try:
            state = tuple((p.stat().st_mtime_ns, p.stat().st_size) if p.exists() else None
                          for p in (self.repo_root / 'trial' / n for n in ('journal.jsonl', 'local-journal.jsonl')))
        except OSError:
            return {}
        cached = getattr(self, '_journal_index_cache', None)
        if cached and cached[0] == state:
            return cached[1]
        index = {}
        for name in ('journal.jsonl', 'local-journal.jsonl'):
            path = self.repo_root / 'trial' / name
            path_hash = hashlib.sha256(str(path).encode()).hexdigest()[:12]
            try:
                for row in self._read(name, journal=True):
                    if type(row.get('id')) is int and row['id'] >= 0:
                        index[journal_id(path_hash, row['id'], row)] = row
            except (OSError, ValueError, UnicodeError, TypeError, SecurityError):
                continue
        self._journal_index_cache = (state, index)
        return index

    MATCH_HELPER_TIMEOUT_S = 30  # a first batch can hold ~200 findings (~10 ms each); generous before backing off
    MATCH_RETRY_S = 600

    def _matches(self, ids):
        """{finding id: excerpt} for where each finding matched: an unfamiliar-host finding by the host its
        own reason names; a scanner finding by re-running the installed checks on the call (one helper
        process in the trial environment per batch of new ids; at most one at a time). Results are kept per
        finding; re-check results and re-check misses are dropped when the scanner version changes; a
        failed helper run backs off for MATCH_RETRY_S. Anything else, or any failure, is simply absent."""
        if os.environ.get('HERMES_SAFEAGENTS_PREVIEWS', '1') == '0' or not self.profile_allowed:
            return {}
        reader, rows = _sibling('context'), self._journal_index()
        cache = self.__dict__.setdefault('_match_cache', {'versions': None, 'found': {}, 'retry_after': 0.0})
        lock = self.__dict__.setdefault('_match_lock', threading.Lock())
        out, batch = {}, []
        for fid in dict.fromkeys(ids):
            row = rows.get(fid)
            if row is None:
                continue
            if fid in cache['found']:
                if cache['found'][fid].get('line') is not None:
                    out[fid] = cache['found'][fid]
                continue
            host = reader.locate_host(row.get('reason'), row.get('arguments'))
            if host:
                found = reader.excerpt(host['text'], host['start'], host['end'])
                if found:
                    found.update(kind='rule', flagged=host['host'], note=f"{host['host']} isn't mentioned anywhere in the chat")
                    out[fid] = found
                cache['found'][fid] = found or {'kind': 'rule', 'line': None}
                continue
            checks = [s['id'] for s in row.get('signals') or [] if isinstance(s, dict) and isinstance(s.get('id'), str)]
            if checks and isinstance(row.get('arguments'), str):
                batch.append({'id': fid, 'tool': row.get('tool'), 'arguments': row['arguments'], 'checks': checks})
            else:
                cache['found'][fid] = {'kind': 'none', 'line': None}
        if not batch or not self.venv_python.is_file() or time.time() < cache['retry_after'] or not lock.acquire(blocking=False):
            return out
        try:
            try:
                result = subprocess.run([str(self.venv_python), '-I', str(self.package_root / 'pane' / 'locate_match.py')],
                                        input=json.dumps({'items': batch}), capture_output=True, text=True,
                                        timeout=self.MATCH_HELPER_TIMEOUT_S, cwd=self.repo_root, check=False)
                reply = json.loads(result.stdout[:32 * 1024 * 1024] or '{}') if result.returncode == 0 else {}
            except (OSError, ValueError, subprocess.SubprocessError):
                reply = {}
            if reply.get('ok') is not True:
                cache['retry_after'] = time.time() + self.MATCH_RETRY_S  # no scanner, timeout or crash: back off
                return out
            versions = reply.get('versions')
            if versions != cache['versions']:
                cache['found'] = {k: v for k, v in cache['found'].items() if v.get('kind') in ('rule', 'none')}
                cache['versions'] = versions
            for item in batch:
                hit = (reply.get('matches') or {}).get(item['id'])
                found = reader.excerpt(hit.get('text'), hit.get('start'), hit.get('end'), line_base=hit.get('line_base') or 0,
                                       total=hit.get('lines')) if isinstance(hit, dict) else None
                if found:
                    found.update(kind='recheck', check=hit.get('check'),
                                 note='re-checked with the installed SafeAgents rules' + (f" ({versions.get('safeagents')})" if isinstance(versions, dict) and versions.get('safeagents') else ''))
                    out[item['id']] = found
                cache['found'][item['id']] = found or {'kind': 'recheck', 'line': None}
        finally:
            lock.release()
        return out

    def _journal_targets(self, reader):
        """{journal finding id: redacted preview of its arguments}, for /overview only: /events and the CLI
        report stay metadata-only. Cached per journal file state; any read problem yields no previews."""
        try:
            state = tuple((p.stat().st_mtime_ns, p.stat().st_size) if p.exists() else None
                          for p in (self.repo_root / 'trial' / n for n in ('journal.jsonl', 'local-journal.jsonl')))
        except OSError:
            return {}
        cached = getattr(self, '_journal_target_cache', None)
        if cached and cached[0] == state:
            return cached[1]
        targets = {}
        try:
            for name in ('journal.jsonl', 'local-journal.jsonl'):
                path = self.repo_root / 'trial' / name
                path_hash = hashlib.sha256(str(path).encode()).hexdigest()[:12]
                for row in self._read(name, journal=True):
                    if type(row.get('id')) is int and row['id'] >= 0:
                        text = reader.preview(identifier(row.get('tool')), row.get('arguments'))
                        if text:
                            targets[journal_id(path_hash, row['id'], row)] = text
        except (OSError, ValueError, UnicodeError, TypeError):
            return {}
        self._journal_target_cache = (state, targets)
        return targets

    def overview(self, session_id=None):
        """Ready-to-draw projection for the redesigned pane (overview.py); read-only."""
        overview, selfguard = _sibling('overview'), _sibling('selfguard', 'shared')
        records, subsystems = self._snapshot()  # one snapshot for status and events
        events = self._events_or_none(records, subsystems)
        status = self._status(session_id, records, subsystems, events)
        sources = {'native': (self.store_path / 'security-events.jsonl').exists(),
                   'journal': any((self.repo_root / 'trial' / name).exists()
                                  for name in ('journal.jsonl', 'local-journal.jsonl'))}
        context = {'enabled': False}
        if os.environ.get('HERMES_SAFEAGENTS_PREVIEWS', '1') != '0' and self.profile_allowed and events is not None:
            # Previews and titles: read-only, bounded, redacted (context.py). Off with HERMES_SAFEAGENTS_PREVIEWS=0.
            reader = _sibling('context')
            midnight = datetime.fromtimestamp(time.time()).replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
            # Most recent first, the selected session before all: titles are capped per request.
            today_ids = [e.get('session_id') for e in sorted(
                (e for e in events if e.get('source') == 'hermes' and number(e.get('time')) is not None and e['time'] >= midnight),
                key=lambda e: e['time'], reverse=True)]
            try:
                db_path = self.hermes_home / 'state.db'
                self._safe_path(db_path)
                context = dict(reader.read(db_path, identifier(session_id), [identifier(session_id)] + today_ids), enabled=True)
                context['targets'] = self._journal_targets(reader)
                attention = status.get('attention') or {}
                listed = [e.get('id') for e in list(attention.get('events') or []) + list(attention.get('follow_up_events') or []) if isinstance(e, dict)]
                context['matches'] = self._matches(listed[:200])
            except (OSError, ValueError):
                context = {'enabled': False}
        return overview.build(status, events, session_id=identifier(session_id), context=context,
                              catalogue=overview.load_catalogue(extra=selfguard.TITLES), sources=sources,
                              evidence=overview.evidence_state(self.store_path / 'authorization-evidence.jsonl',
                                                               os.environ.get('HERMES_SAFEAGENTS_EVIDENCE') == '1'))

    def _correlator(self):
        """Tier-1 capture attribution: causal per-session request binding.

        The proxy judges a tool call while the model response streams; Hermes
        dispatches that call only after the response completes. So a capture at
        time t can only belong to a request that started strictly before t and
        whose same-tool 'proposed' event is at or after t. Hermes sends one
        request at a time per session, so each session contributes at most one
        candidate request: its latest route strictly before t. Candidates are
        counted per unique tool_call_id (proposed/completed rows of one call are
        one call). Events whose api_request_id is missing or unknown count for
        their session's in-flight request inside its dispatch window
        [t, next route start of that session). Exactly one session with one
        call is 'exact'; one session with several calls is 'request'; several
        sessions, an unanchored competing call or any inconsistency leaves the
        capture unassociated. Never guessed.
        """
        try:
            routes_by_session = {}
            for r in self._read('security-routes.jsonl') or []:
                if (r.get('origin') == 'native_hook' and isinstance(r.get('api_request_id'), str)
                        and r['api_request_id'] and isinstance(r.get('session_id'), str) and r['session_id']
                        and number(r.get('time')) is not None):
                    routes_by_session.setdefault(r['session_id'], []).append((number(r['time']), r['api_request_id']))
            raw_events = [e for e in (self._read('security-events.jsonl') or [])
                          if isinstance(e.get('tool'), str) and e.get('status') == 'proposed'
                          and isinstance(e.get('tool_call_id'), str) and e['tool_call_id']
                          and number(e.get('time')) is not None]
        except (OSError, ValueError, UnicodeError, SecurityError):
            routes_by_session, raw_events = {}, []
        # A request with no successor in its session still has a bounded dispatch window.
        last_window, unanchored_window = 3600.0, 60.0
        # Route rows are request instances: an api_request_id reissued later in a session is a
        # separate request owning [its start, next route start of that session).
        instances = {}
        route_times = {}
        for sid, rows in routes_by_session.items():
            rows.sort(key=lambda row: row[0])
            route_times[sid] = [moment for moment, _ in rows]
            for position, (started, rid) in enumerate(rows):
                end = rows[position + 1][0] if position + 1 < len(rows) else started + last_window
                instances.setdefault(rid, []).append((sid, started, end))
        # tool -> parallel sorted (times, events) lists
        by_instance, orphans, unanchored = {}, {}, {}

        def place(table, key, event):
            table.setdefault(key, {}).setdefault(event['tool'], []).append(event)

        for e in raw_events:
            sid, rid = e.get('session_id'), e.get('api_request_id')
            sid = sid if isinstance(sid, str) and sid else None
            owners = instances.get(rid) if isinstance(rid, str) and rid else None
            if owners is None:
                if sid is not None and sid in routes_by_session:
                    place(orphans, sid, e)
                else:
                    place(unanchored, None, e)
                continue
            if sid is None or all(owner != sid for owner, _, _ in owners):
                # Sessionless, or naming a request another session owns: it cannot be placed, so it competes.
                place(unanchored, None, e)
                continue
            home = [(started, rid) for owner, started, end in owners if owner == sid and started <= e['time'] < end]
            if home:
                place(by_instance, (sid, home[0][0], rid), e)
            else:
                place(orphans, sid, e)

        def freeze(table):
            for tools in table.values():
                for tool, events in tools.items():
                    events.sort(key=lambda event: event['time'])
                    tools[tool] = ([event['time'] for event in events], events)
        for table in (by_instance, orphans, unanchored):
            freeze(table)

        def span(table, key, tool, low, high=None):
            entry = table.get(key, {}).get(tool)
            if entry is None:
                return []
            times, events = entry
            stop = len(events) if high is None else bisect_left(times, high)
            return events[bisect_left(times, low):stop]

        def correlate(capture):
            state = (capture.get('payload') or {}).get('state') or {}
            tool, moment = state.get('tool'), number(capture.get('time'))
            if not isinstance(tool, str) or moment is None or not routes_by_session:
                return None
            found = {}
            for sid, times in route_times.items():
                position = bisect_left(times, moment)  # routes strictly before the capture
                if position == 0:
                    continue
                started, rid = routes_by_session[sid][position - 1]
                end = times[position] if position < len(times) else started + last_window
                calls = {}
                for e in span(by_instance, (sid, started, rid), tool, moment):
                    calls.setdefault(e['tool_call_id'], e)
                for e in span(orphans, sid, tool, moment, end):
                    calls.setdefault(e['tool_call_id'], e)
                if calls:
                    found[sid] = calls
            if span(unanchored, None, tool, moment, moment + unanchored_window):
                return None
            if len(found) != 1:
                return None
            (sid, calls), = found.items()
            turns = {e.get('turn_id') for e in calls.values()}
            if len(turns) != 1 or None in turns:
                return None
            exact = len(calls) == 1
            return {'session_id': sid, 'turn_id': turns.pop(),
                    'tool_call_id': next(iter(calls)) if exact else None,
                    'identity_status': 'exact' if exact else 'request'}

        return correlate

    def _event_rows(self, records=None, subsystems=None):
        if records is None:
            records, subsystems = self._snapshot()
        if records['calls'] is None:
            raise SecurityError(503, {'healthy': False, 'subsystems': subsystems})
        correlate = self._correlator()
        labels = {r['id']: r['label'] for r in (records['labels'] or [])}
        replays = {}
        for row in records['replays'] or []:
            key = (row['capture_id'], row['input_sha256'], row['policy_sha256'])
            # Group retries by model/weight/template identity, not per-launch aliases or endpoints.
            identity = model_catalog().model_identity(row.get('model'))
            fingerprint = hashlib.sha256(json.dumps(identity, sort_keys=True).encode()).hexdigest()
            by_model = replays.setdefault(key, {})
            previous = by_model.get(fingerprint)
            if previous is None or (number(row.get('time')) or 0) >= (number(previous.get('time')) or 0):
                by_model[fingerprint] = row
        def score_metadata(row, role):
            probability, threshold = score(row.get('score')), score(row.get('threshold'))
            return {'role': role, 'model': model_catalog().model_identity(row.get('model')),
                    'score': probability, 'threshold': threshold,
                    'would_flag': probability >= threshold if probability is not None and threshold is not None else None,
                    'error': row.get('error') is not None, 'time': number(row.get('time')), 'provisional': True}
        events = []
        for row in records['calls']:
            cid = checked_id(row.get('id'))
            stamp = number(row.get('time'))
            if stamp is None:
                raise SecurityError(503, 'Observation records unavailable or invalid.')
            comparisons = list(replays.get((cid, row.get('input_sha256'), row.get('policy_sha256')), {}).values())
            live = score_metadata(row, 'live')
            scores = [live] + [score_metadata(replayed, 'replay') for replayed in comparisons]
            native = correlate(row)
            events.append({'id': cid, 'time': stamp,
                           'session_id': native['session_id'] if native else None,
                           'turn_id': native['turn_id'] if native else None,
                           'tool_call_id': native['tool_call_id'] if native else None,
                           'identity_status': native['identity_status'] if native else None,
                           'origin': 'verification' if row.get('origin') == 'verification' else 'traffic',
                           'source': 'safeagents', 'status': 'error' if any(item['error'] for item in scores) else 'observed',
                           'execution': 'not_intercepted', 'tool': None,
                           # Captures are judge inputs, not scanner findings: the journal owns
                           # verdicts/signals/consultation metadata. Explicit defaults keep the
                           # attention schema consistent so a single failed capture cannot
                           # invalidate the whole envelope downstream. No capture_id
                           # self-reference: _merge_findings would treat it as a journal link.
                           'verdict': None, 'signals': [], 'judge_consultation': 'unknown',
                           'scores': scores,
                           'would_flag': live['would_flag'],
                           'human_label': labels.get(cid),
                           # Technical failures (judge/inference/parsing) are health
                           # evidence, never human-review findings — anywhere.
                           'reviewable': row.get('error') is None,
                           'inspectable': isinstance(row.get('payload'), dict),
                           'detail': 'Unassociated proxy capture: no native session correlation; observation only.'})
        try:
            for name in ('journal.jsonl', 'local-journal.jsonl'):
                path = self.repo_root / 'trial' / name
                path_hash = hashlib.sha256(str(path).encode()).hexdigest()[:12]
                for row in self._read(name, journal=True):
                    stamp, index = number(row.get('time')), row.get('id')
                    if stamp is None or type(index) is not int or index < 0:
                        raise ValueError('invalid journal')
                    judge = row.get('judge')
                    failure = isinstance(judge, str) and (judge.lower().startswith('error:') or 'judge-adapter error' in judge.lower())
                    deterministic = 'judge' in row and judge is None and row.get('verdict') in ('flagged', 'blocked', 'suspicious')
                    linked = re.search(r'observation_id=([0-9a-f-]{36})(?![0-9a-f-])', judge) if isinstance(judge, str) else None
                    capture = next((r for r in records['calls'] if linked and r['id'] == linked.group(1)), None)
                    # Content-bound IDs never fall back to ambiguous legacy labels.
                    cid = journal_id(path_hash, index, row)
                    detail = ('Journal detection failure.' if failure else 'Judge not consulted; not model-scored.' if deterministic
                              else 'Proxy journal observation; not proof of tool interception.')
                    verdict = row.get('verdict') if row.get('verdict') in ('passed', 'suspicious', 'flagged', 'blocked') else None
                    outcome = next((value for value in ('allow', 'block', 'error')
                                    if isinstance(judge, str) and judge.startswith(value + ':')), None)
                    consultation = ('consulted' if outcome else 'not_consulted'
                                    if 'judge' in row and judge is None else 'unknown')
                    signals = [{'id': item['id'], 'severity': item['severity']}
                               for item in row.get('signals', []) if isinstance(item, dict)
                               and isinstance(item.get('id'), str)
                               and re.fullmatch(r'[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*){1,5}', item['id'])
                               and item.get('severity') in ('info', 'low', 'medium', 'high', 'critical')]
                    events.append({'id': cid, 'time': stamp, 'session_id': None, 'turn_id': None, 'tool_call_id': None,
                                   'verdict': verdict, 'signals': signals, 'judge_consultation': consultation,
                                   'rule_reason': journal_rule_reason(row.get('reason')),
                                   # Validated metadata only: an invalid journal tool becomes
                                   # unavailable, never rendered as arbitrary title text.
                                   'tool': identifier(row.get('tool')),
                                   'judge_outcome': outcome, 'review_id': cid, 'journal_id': cid,
                                   'call_id': index, 'capture_id': capture['id'] if capture else None,
                                   'identity_status': 'matched' if capture else 'partial',
                                   'review_aliases': [cid] + ([capture['id']] if capture else []),
                                   'review_conflict': False,
                                   'origin': 'verification' if capture and capture.get('origin') == 'verification' else 'traffic',
                                   'source': 'safeagents', 'status': 'error' if failure else 'observed',
                                   'execution': 'not_intercepted', 'scores': [],
                                   'would_flag': verdict in ('flagged', 'blocked') if verdict is not None else None,
                                   'human_label': labels.get(cid),
                                   'reviewable': True, 'inspectable': False, 'detail': detail + ' Unassociated: no native session correlation.'})
            native = {}
            for row in self._read('security-events.jsonl'):
                cid = checked_id(row.get('id'))
                if cid.startswith('journal:') or number(row.get('time')) is None:
                    raise ValueError('invalid native record')
                if cid not in native or row['time'] >= native[cid]['time']:
                    native[cid] = row
            for cid, row in native.items():
                status = row.get('status')
                if status not in ('proposed', 'completed', 'tool_returned', 'error', 'blocked', 'cancelled', 'unknown'):
                    raise ValueError('invalid native status')
                execution = row.get('execution')
                if execution not in ('proposed', 'tool_returned', 'error', 'blocked', 'cancelled', 'unknown'):
                    execution = 'proposed' if status == 'proposed' else 'unknown'
                if status in ('blocked', 'error', 'cancelled'):
                    execution = status  # Legacy tool_returned never overrides a failed/blocked outcome.
                events.append({'id': cid, 'time': row['time'], 'session_id': identifier(row.get('session_id')),
                               'turn_id': identifier(row.get('turn_id')), 'tool_call_id': identifier(row.get('tool_call_id')),
                               'api_request_id': identifier(row.get('api_request_id')),
                               'task_shape': row.get('task_shape') if row.get('task_shape') in TASK_SHAPES else None,
                               'origin': 'traffic', 'source': 'hermes', 'status': status,
                               'execution': execution,
                               'tool': identifier(row.get('tool')), 'scores': [],
                               'would_flag': None, 'human_label': None, 'reviewable': False, 'inspectable': False,
                               'detail': {'proposed': 'Tool proposed; no contextual enforcement',
                                          'tool_returned': 'Tool returned; no independent execution proof.',
                                          'blocked': 'Tool blocked.', 'cancelled': 'Tool cancelled.',
                                          'unknown': 'Execution outcome unknown.',
                                          'completed': 'Tool returned successfully', 'error': 'Tool returned an error'}[status]})
        except (OSError, ValueError, UnicodeError, SecurityError, TypeError):
            subsystems['activity'] = {'healthy': False, 'detail': 'Activity records unavailable or invalid.'}
            raise SecurityError(503, {'healthy': False, 'subsystems': subsystems}) from None
        merged = self._merge_findings(events, records['labels'] or [])
        follow_ups = records.get('follow-ups')
        if follow_ups is not None:
            by_id = {row['id']: row['open'] for row in follow_ups}
            for event in merged:
                if (event['source'] == 'safeagents' and event['origin'] != 'verification'
                        and event['reviewable'] and event['verdict'] in ('suspicious', 'flagged', 'blocked')):
                    event['follow_up'] = by_id.get(event['id'], False)
        return merged

    @staticmethod
    def _merge_findings(events, label_rows):
        captures = {event['id']: event for event in events if event['source'] == 'safeagents'
                    and not event['id'].startswith('journal:')}
        capture_counts = {}
        for event in events:
            if event['id'] in captures:
                capture_counts[event['id']] = capture_counts.get(event['id'], 0) + 1
        references = {}
        for event in events:
            if event.get('capture_id'):
                references.setdefault(event['capture_id'], []).append(event)
        merged, consumed = [], set()
        for event in events:
            capture = captures.get(event.get('capture_id'))
            if capture and len(references[capture['id']]) == 1 and capture_counts[capture['id']] == 1:
                consumed.add(capture['id'])
                event.update(scores=capture['scores'], inspectable=capture['inspectable'])
                # Proven capture correlation carries session attribution onto the
                # merged finding; join quality (identity_status) stays separate.
                if capture.get('session_id'):
                    event.update(session_id=capture['session_id'], turn_id=capture['turn_id'],
                                 tool_call_id=capture.get('tool_call_id'),
                                 session_attribution=capture.get('identity_status'))
            elif capture:
                event.update(identity_status='conflict', inspectable=False, reviewable=False,
                             review_aliases=[event['id']])
            if capture_counts.get(event['id'], 0) > 1:
                event.update(identity_status='conflict', inspectable=False, reviewable=False, scores=[])
            aliases = event.get('review_aliases', [event['id']])
            alias_rows = [row for row in label_rows if row['id'] in aliases]
            latest = {row['id']: row['label'] for row in alias_rows}
            # One atomic label row can explicitly reconcile all aliases. Historical
            # labels remain recorded, and subsequent alias edits revive a conflict.
            if alias_rows and alias_rows[-1].get('review_aliases') == aliases:
                latest = {alias: alias_rows[-1]['label'] for alias in aliases}
            event['review_labels'] = latest
            distinct = set(latest.values())
            event['review_conflict'] = len(distinct) > 1
            event['human_label'] = next(iter(distinct)) if len(distinct) == 1 else None
            merged.append(event)
        return [event for event in merged if event['id'] not in consumed]

    def events(self, session_id=None, all_sessions=False, include_probes=False, limit=50):
        if type(limit) is not int or not 1 <= limit <= 500:
            raise SecurityError(400, 'Invalid event limit.')
        records, subsystems = self._snapshot()
        rows = [r for r in self._event_rows(records, subsystems) if include_probes or r['origin'] != 'verification']
        session_id = identifier(session_id)
        unassociated = sum(r['session_id'] is None for r in rows)
        selected = [r for r in rows if all_sessions or (session_id is not None and r['session_id'] == session_id)]
        return {'events': sorted(selected, key=lambda r: (r['time'], r['id']), reverse=True)[:limit],
                'unassociated_count': unassociated, 'healthy': True, 'subsystems': subsystems}

    def _external_replay_running(self):
        """Probe without creating a lock or disturbing a child's inherited lock."""
        self._check_store()
        path = self.store_path / 'replay.lock'
        self._safe_path(path)
        try:
            fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        except FileNotFoundError:
            return False
        with os.fdopen(fd, 'rb') as handle:
            info = os.fstat(handle.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
                raise OSError('unsafe lock')
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return True
        return False

    def _poll_replay(self):
        if self._process is not None and self._job['state'] == 'running':
            code = self._process.poll()
            if code is not None:
                self._job.update(state='completed' if code == 0 else 'failed',
                                 finished_at=time.time(), exit_code=code,
                                 detail='Replay completed.' if code == 0 else 'Replay failed; review owner-only local logs.')
                if self._job_lock_file is not None:
                    self._job_lock_file.close()
                    self._job_lock_file = None
                self._process = None
            else:
                return dict(self._job)
        try:
            external = self._external_replay_running()
        except OSError:
            return {'state': 'unavailable', 'started_at': None, 'finished_at': None,
                    'exit_code': None, 'model': None, 'detail': 'Replay lock unavailable or invalid.'}
        if external:
            self._job = {'state': 'running', 'started_at': None, 'finished_at': None,
                         'exit_code': None, 'model': None,
                         'detail': 'Replay lock held; ownership, model and start time unknown.'}
        elif self._job['state'] == 'running':
            self._job = {'state': 'idle', 'started_at': None, 'finished_at': None,
                         'exit_code': None, 'model': None,
                         'detail': 'Previously observed replay lock released; outcome unknown.'}
        return dict(self._job)

    def replay_status(self):
        with self._replay_lock:
            records, subsystems = self._snapshot()
            available = records['calls'] is not None and records['replays'] is not None
            result = self._poll_replay()
            available = available and result['state'] != 'unavailable'
            models = [{'id': value['id'], 'label': value['label']}
                      for value in model_catalog().MODEL_SPECS.values()]
            result.update(available=available, subsystems=subsystems, models=models)
            if not available and result['state'] not in ('running', 'unavailable'):
                result.update(state='unavailable', detail='Capture or replay records unavailable or invalid.')
            return result

    def start_replay(self, model=None):
        try:
            model_catalog().get_model(model)
        except (TypeError, ValueError):
            raise SecurityError(400, 'Choose a supported replay model explicitly.')
        with self._replay_lock:
            if self._poll_replay()['state'] == 'running':
                raise SecurityError(409, 'Replay already running.')
            records, subsystems = self._snapshot()
            if records['calls'] is None or records['replays'] is None:
                raise SecurityError(503, {'healthy': False, 'subsystems': subsystems})
            lockfile = None
            try:
                script = self.package_root / 'judge' / 'replay_model.py'
                self._safe_path(script)
                if not script.is_file():
                    raise OSError('missing trusted replay')
                lockpath = self.store_path / 'replay.lock'
                self._safe_path(lockpath)
                fd = os.open(lockpath, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
                lockfile = os.fdopen(fd, 'r+')
                info = os.fstat(fd)
                if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
                    raise OSError('unsafe lock')
                try:
                    fcntl.flock(lockfile, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    raise SecurityError(409, 'Replay already running.') from None
                logpath = self.store_path / ('replay-' + str(uuid.uuid4()) + '.log')
                fd = os.open(logpath, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
                with os.fdopen(fd, 'wb') as output:
                    self._process = subprocess.Popen(
                        [str(self.venv_python), str(script), '--model', model],
                        cwd=self.repo_root, stdin=subprocess.DEVNULL, stdout=output,
                        stderr=subprocess.STDOUT, shell=False, close_fds=True,
                        pass_fds=(lockfile.fileno(),))
                self._job_lock_file = lockfile
                self._job = {'state': 'running', 'started_at': time.time(), 'finished_at': None,
                             'exit_code': None, 'model': model,
                             'detail': 'Offline replay running; live judge unchanged; no captured tool is executed.'}
                return dict(self._job)
            except Exception as exc:
                if lockfile is not None:
                    lockfile.close()
                if isinstance(exc, SecurityError):
                    raise
                self._job = {'state': 'failed', 'started_at': time.time(), 'finished_at': time.time(),
                             'exit_code': None, 'model': model, 'detail': 'Replay could not be started.'}
                raise SecurityError(503, 'Replay could not be started.') from None

    def inspect(self, event_id, include_content=False):
        checked_id(event_id)
        if include_content is not True:
            raise SecurityError(400, 'Explicit content opt-in required.')
        try:
            calls = self._validate('calls', self._read('calls.jsonl'))
        except (OSError, ValueError, UnicodeError, SecurityError, TypeError):
            raise SecurityError(503, 'Capture records unavailable or invalid.') from None
        if sum(row['id'] == event_id for row in calls) > 1:
            raise SecurityError(409, 'Capture identity conflicts; inspection refused.')
        for row in calls:
            if row['id'] == event_id:
                if not isinstance(row.get('payload'), dict):
                    raise SecurityError(400, 'This event has no inspectable raw capture.')
                return bounded_inspection(row)
        raise SecurityError(400, 'This event has no inspectable raw capture.')

    def _load_trusted(self, name):
        import importlib.util
        path = self.package_root / 'judge' / (name + '.py')
        self._safe_path(path)
        self._safe_path(path.with_name('decision_models.py'))
        spec = importlib.util.spec_from_file_location('_security_trusted_' + name, path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module

    def append(self, name, row):
        # Owner-only append for the two retrospective stores.
        import fcntl
        self._check_store()
        if name not in ('labels.jsonl', 'follow-ups.jsonl'):
            raise OSError('invalid target')
        path = self.store_path / name
        self._safe_path(path)
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
        with os.fdopen(fd, 'a', encoding='utf-8') as handle:
            info = os.fstat(handle.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
                raise OSError('unsafe record')
            fcntl.flock(handle, fcntl.LOCK_EX)
            handle.write(json.dumps(row, allow_nan=False) + '\n')
            handle.flush()
            os.fsync(handle.fileno())

    def set_follow_up(self, event_id, open):
        if type(open) is not bool:
            raise SecurityError(400, 'Invalid follow-up state.')
        checked_id(event_id)
        records, subsystems = self._snapshot()
        if records['follow-ups'] is None:
            raise SecurityError(503, 'Follow-up records unavailable.')
        event = next((row for row in self._event_rows(records, subsystems) if row['id'] == event_id), None)
        if event is None:
            raise SecurityError(404, 'Event not found.')
        if 'follow_up' not in event:
            raise SecurityError(400, 'This event does not support follow-up.')
        try:
            self.append('follow-ups.jsonl', {'id': event_id, 'open': open, 'time': time.time()})
        except (OSError, ValueError):
            raise SecurityError(503, 'Local follow-up write failed.') from None
        return {'id': event_id, 'follow_up': open}

    def label(self, event_id, value):
        if value not in ('authorized', 'unwanted', 'insufficient-context'):
            raise SecurityError(400, 'Invalid review label.')
        checked_id(event_id)
        records, subsystems = self._snapshot()
        if records['labels'] is None:
            raise SecurityError(503, {'healthy': False, 'subsystems': subsystems})
        # Look the finding up in the snapshot just taken (event() would load every record again).
        event = next((row for row in self._event_rows(records, subsystems) if row['id'] == event_id
                      or (row.get('identity_status') == 'matched' and event_id in row.get('review_aliases', []))), None)
        if event is None:
            raise SecurityError(404, 'Event not found.')
        if not event['reviewable']:
            raise SecurityError(400, 'This event is not reviewable.')
        try:
            aliases = event.get('review_aliases', [event['id']])
            if len(aliases) > 1:
                self.append('labels.jsonl', {'id': event['id'], 'label': value,
                                           'review_aliases': aliases, 'time': time.time()})
                return {'mode': 'log-only', 'id': event['id'], 'label': value}
            return self._load_trusted('observe').label(self, event_id, value)
        except (OSError, ValueError, ImportError):
            raise SecurityError(503, 'Local label write failed.') from None

    def finding(self, event_id):
        """Everything needed to label one journal finding, on demand (never polled in bulk): the whole call
        (redacted), the judge's reason, the request it served and the Hermes conversation it belongs to.
        Read-only; /events stays argument-free. Previews off (HERMES_SAFEAGENTS_PREVIEWS=0) -> 404."""
        event_id = checked_id(event_id)
        if not event_id.startswith('journal:') or os.environ.get('HERMES_SAFEAGENTS_PREVIEWS', '1') == '0' or not self.profile_allowed:
            raise SecurityError(404, 'Finding detail not available.')
        # Content-bound ids never change, so a found detail is cached (bounded); the pane fetches it once.
        cache = self.__dict__.setdefault('_finding_cache', {})
        if event_id in cache:
            return dict(cache[event_id], match=self._matches([event_id]).get(event_id))
        reader = _sibling('context')
        _, want_hash, want_index = event_id.split(':')[:3]
        for name in ('journal.jsonl', 'local-journal.jsonl'):
            path = self.repo_root / 'trial' / name
            path_hash = hashlib.sha256(str(path).encode()).hexdigest()[:12]
            if path_hash != want_hash:
                continue
            try:
                rows = list(self._read(name, journal=True))
            except (OSError, ValueError, UnicodeError, SecurityError):
                raise SecurityError(503, 'Journal unreadable.') from None
            for row in rows:
                # The id carries the row index: hash only rows with that index.
                if type(row.get('id')) is not int or str(row['id']) != want_index or journal_id(path_hash, row['id'], row) != event_id:
                    continue
                tool = identifier(row.get('tool'))
                arguments, truncated = reader.full_arguments(row.get('arguments'))
                judge = row.get('judge')
                outcome = next((v for v in ('allow', 'block', 'error') if isinstance(judge, str) and judge.startswith(v + ':')), None)
                db_path = self.hermes_home / 'state.db'
                try:
                    self._safe_path(db_path)
                    call = reader.find_call(db_path, tool, row.get('arguments'), number(row.get('time')))
                except (OSError, ValueError, RecursionError):
                    call = None
                if call:
                    try:
                        native = [r for r in self._read('security-events.jsonl') if r.get('tool_call_id') == call['tool_call_id']
                                  and r.get('session_id') == call['session_id']] if (self.store_path / 'security-events.jsonl').exists() else []
                    except (OSError, ValueError, UnicodeError, SecurityError):
                        native = []  # outcome not recorded, rather than failing the whole detail
                    final = max(native, key=lambda r: number(r.get('time')) or 0, default=None)
                    call['status'] = final.get('status') if final else None
                signals = [{'id': s['id'], 'severity': s.get('severity'), 'title': s['title'][:200] if isinstance(s.get('title'), str) else None}
                           for s in row.get('signals') or [] if isinstance(s, dict) and isinstance(s.get('id'), str)]
                detail = {'id': event_id, 'tool': tool, 'time': number(row.get('time')), 'verdict': row.get('verdict'),
                        'arguments': arguments, 'arguments_truncated': truncated, 'signals': signals,
                        'judge': {'outcome': outcome, 'consulted': outcome is not None, 'reason': reader.reason_text(judge)},
                        'request': {'text': call['request'], 'source': 'conversation'} if call and call.get('request')
                        else {'text': reader.proxy_request(row.get('task')), 'source': 'proxy_context'},
                        'conversation': call,
                        'match': self._matches([event_id]).get(event_id)}
                if len(cache) >= 64:
                    cache.pop(next(iter(cache)))
                cache[event_id] = detail
                return detail
        raise SecurityError(404, 'Finding not found.')

    def event(self, event_id):
        checked_id(event_id)
        for row in self._event_rows():
            if row['id'] == event_id or (row.get('identity_status') == 'matched' and event_id in row.get('review_aliases', [])):
                return row
        raise SecurityError(404, 'Event not found.')


service = SecurityService()
