"""The gate's own files: config, rules, grants, cron authority, and their accepted digests.

Owner-only (directory 0700, files 0600), symlinks, FIFOs and devices refused. Every write the gate
makes is recorded in ``digests.json`` as *accepted*: the file's sha256 and contents, signed with an
owner-only key (HMAC), so an accept made by another process is honoured everywhere and a file
forged together with its digest entry is still caught. A change without a valid signature is
tampering: restrictive entries from both versions are honoured, every field that widens authority
keeps its accepted value, and an alert is reported (gate-authority).
"""
from __future__ import annotations

import copy
import fcntl
import hashlib
import hmac
import json
import os
import secrets
import stat
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path

from . import reviewer
from .facts import ALWAYS_ASK_OPERATIONS

DEFAULT_ROOT = Path.home() / '.hermes' / 'hermes-safeagents' / 'gate'
MODES = ('off', 'observe', 'enforce')
WEB_READ_SETTINGS = ('routine', 'after-private-read', 'always')
DEFAULT_DEADLINE = 3.0
MAX_DEADLINE = 10.0
MAX_FILE = 4 << 20

DEFAULT_CONFIG = {'mode': 'off', 'owners': [], 'deadline_s': DEFAULT_DEADLINE}
DEFAULT_RULES = {'never': [], 'ask': [], 'always': [], 'trusted_repos': [],
                 'always_ask': sorted(ALWAYS_ASK_OPERATIONS), 'web_reads': 'routine'}
FILES = {'config': 'config.json', 'rules': 'rules.json', 'grants': 'grants.jsonl', 'cron': 'cron_authority.json'}
DEFAULTS = {'config': DEFAULT_CONFIG, 'rules': DEFAULT_RULES, 'grants': [], 'cron': {}}
DIGESTS, LOCK, KEY = 'digests.json', '.lock', '.key'
# What a fresh process uses when the store exists but is unsafe: as strict as the gate gets.
TIGHT_CONFIG = {'mode': 'enforce', 'owners': [], 'deadline_s': DEFAULT_DEADLINE}


class UnsafeStore(Exception):
    """The gate directory or a file in it is not owner-only, is a symlink, or is not a regular file."""


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _encode(kind, value) -> bytes:
    if kind == 'grants':
        return ''.join(json.dumps(row, sort_keys=True) + '\n' for row in value).encode()
    return (json.dumps(value, sort_keys=True, indent=2) + '\n').encode()


def _decode(kind, data: bytes):
    if kind == 'grants':
        return [json.loads(line) for line in data.decode().splitlines() if line.strip()]
    return json.loads(data.decode())


def _valid(kind, value) -> bool:
    """Shape check: a malformed file is treated like a tampered one."""
    if kind == 'grants':
        return isinstance(value, list) and all(isinstance(row, dict) for row in value)
    if kind == 'cron':
        return isinstance(value, dict) and all(isinstance(v, dict) for v in value.values())
    if not isinstance(value, dict):
        return False
    if kind == 'config':
        owners = value.get('owners', [])
        flags_ok = all(type(value.get(k, False)) is bool for k in ('observe_model', 'enforce_model'))
        return value.get('mode', 'off') in MODES and isinstance(owners, list) and \
            all(isinstance(o, (str, int)) for o in owners) and isinstance(value.get('deadline_s', 3), (int, float)) \
            and flags_ok
    lists = ('never', 'ask', 'always', 'trusted_repos', 'always_ask')
    return all(isinstance(value.get(key, []), list) for key in lists) and \
        value.get('web_reads', 'routine') in WEB_READ_SETTINGS and \
        all(isinstance(entry, dict) for key in ('never', 'ask', 'always') for entry in value.get(key, [])) and \
        all(isinstance(item, str) for key in ('trusted_repos', 'always_ask') for item in value.get(key, []))


@dataclass
class Snapshot:
    """What the gate uses now. ``alerts`` names files whose unaccepted changes were overridden."""
    config: dict
    rules: dict
    grants: list
    cron: dict
    alerts: list = field(default_factory=list)

    @property
    def mode(self) -> str:
        mode = self.config.get('mode')
        return mode if mode in MODES else 'off'

    @property
    def owners(self) -> frozenset:
        return frozenset(str(owner) for owner in self.config.get('owners') or [] if str(owner))

    def deadline(self, hook_timeout: float) -> float:
        try:
            configured = float(self.config.get('deadline_s', DEFAULT_DEADLINE))
        except (TypeError, ValueError):
            configured = DEFAULT_DEADLINE
        configured = configured if configured > 0 else DEFAULT_DEADLINE
        return max(0.1, min(configured, MAX_DEADLINE, hook_timeout / 3))


def _defaults(alerts=(), tight=False) -> Snapshot:
    values = {kind: copy.deepcopy(value) for kind, value in DEFAULTS.items()}
    if tight:
        values['config'] = copy.deepcopy(TIGHT_CONFIG)
    return Snapshot(**values, alerts=list(alerts))


def _narrowest(kind, base, current):
    """What both versions allow: restrictions from either, authority only where both grant it.
    ``base`` is the accepted (or this process's) value; ``current`` what the file now says."""
    merged = copy.deepcopy(base)
    if not _valid(kind, current):
        return merged
    if kind == 'grants':
        return [grant for grant in current if grant in base]
    if kind == 'cron':
        return {job: record for job, record in current.items() if base.get(job) == record}
    if kind == 'rules':
        for key in ('never', 'ask', 'always_ask'):
            merged[key] = list(base.get(key, [])) + [e for e in current.get(key) or [] if e not in base.get(key, [])]
        merged['always'] = [entry for entry in current.get('always') or [] if entry in base.get('always', [])]
        merged['trusted_repos'] = [r for r in current.get('trusted_repos') or [] if r in base.get('trusted_repos', [])]
        current_web, base_web = current.get('web_reads', 'routine'), base.get('web_reads', 'routine')
        merged['web_reads'] = max(current_web, base_web, key=WEB_READ_SETTINGS.index)
    elif kind == 'config':
        # Either version may make the gate stricter; neither may lower its mode or add an owner.
        merged['mode'] = max(current.get('mode', 'off'), base.get('mode', 'off'), key=MODES.index)
        merged['owners'] = [owner for owner in current.get('owners') or [] if owner in base.get('owners', [])]
    return merged


class GateState:
    def __init__(self, root: Path | str = DEFAULT_ROOT, floor: bool = False):
        """``floor``: this is the running gate. The key is readable by the same user, so a forged but
        validly signed change is possible; a running gate therefore takes from another process only
        what narrows the values it has already accepted, and alerts on the rest until restart. The
        owner's CLI runs without a floor."""
        self.root = Path(root)
        self.floor = floor
        self._lock = threading.RLock()
        self._memory_accepted: dict = {}   # kind -> contents accepted in this process (the floor, when set)
        self._last_good: Snapshot | None = None
        self._cache = None
        self._cache_key = None

    # --- safety -------------------------------------------------------------------------------
    def _check_dir(self, create=False):
        # Refuse symlinks on the gate directory itself or any existing ancestor (LIBRARY_REVIEW §1.3).
        path = self.root if self.root.is_absolute() else (Path.cwd() / self.root)
        for ancestor in (path, *path.parents):
            if os.path.islink(ancestor):
                raise UnsafeStore('gate directory or ancestor is a symlink')
        if create:
            self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        if not self.root.exists():
            return False
        try:
            info = self.root.stat()
        except OSError as exc:
            raise UnsafeStore(f'gate directory: {type(exc).__name__}') from exc
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise UnsafeStore('gate directory is not owner-only')
        return True

    def _read_file(self, name):
        path = self.root / name
        try:
            fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        except FileNotFoundError:
            return None
        except OSError as exc:
            raise UnsafeStore(f'{name}: {type(exc).__name__}') from exc
        try:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
                raise UnsafeStore(f'{name} is not an owner-only regular file')
            if info.st_size > MAX_FILE:
                raise UnsafeStore(f'{name} is too large')
            chunks, total = [], 0
            while total <= MAX_FILE:
                chunk = os.read(fd, 65536)
                if not chunk:
                    break
                chunks.append(chunk)
                total += len(chunk)
            return b''.join(chunks)
        finally:
            os.close(fd)

    def _write_file(self, name, data: bytes):
        self._check_dir(create=True)
        tmp = self.root / f'.{name}.{os.getpid()}.{threading.get_ident()}.tmp'
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        try:
            with os.fdopen(fd, 'wb') as stream:
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(tmp, self.root / name)
        except BaseException:
            tmp.unlink(missing_ok=True)
            raise

    @contextmanager
    def _locked(self):
        """Process-local and cross-process lock for read-modify-write."""
        with self._lock:
            self._check_dir(create=True)
            fd = os.open(self.root / LOCK, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
            try:
                if not stat.S_ISREG(os.fstat(fd).st_mode):
                    raise UnsafeStore('lock is not a regular file')
                fcntl.flock(fd, fcntl.LOCK_EX)
                yield
            finally:
                try:
                    fcntl.flock(fd, fcntl.LOCK_UN)
                finally:
                    os.close(fd)

    # --- signed digests -------------------------------------------------------------------------
    def _key(self, create=False):
        raw = self._read_file(KEY)
        if raw is None and create:
            self._write_file(KEY, secrets.token_hex(32).encode())
            raw = self._read_file(KEY)
        return raw

    @staticmethod
    def _mac(key, kind, sha, value):
        body = json.dumps({'kind': kind, 'sha256': sha, 'accepted': value}, sort_keys=True).encode()
        return hmac.new(key, body, hashlib.sha256).hexdigest()

    def _digests(self):
        raw = self._read_file(DIGESTS)
        if raw is None:
            return {}
        try:
            value = json.loads(raw.decode())
            return value if isinstance(value, dict) else {}
        except ValueError:
            return {}

    def _entry_valid(self, key, kind, entry, sha=None):
        """Whether ``entry`` is a correctly signed acceptance (of ``sha`` when given)."""
        if key is None or not isinstance(entry, dict):
            return False
        for prefix in ('', 'pending_'):
            entry_sha, value, mac = entry.get(prefix + 'sha256'), entry.get(prefix + 'accepted'), entry.get(prefix + 'mac')
            if entry_sha and mac and (sha is None or sha == entry_sha) and \
                    hmac.compare_digest(mac, self._mac(key, kind, entry_sha, value)):
                return True
        return False

    def _accepted_value(self, key, kind, entry):
        if self._entry_valid(key, kind, {k: v for k, v in (entry or {}).items() if not k.startswith('pending_')}):
            return copy.deepcopy(entry['accepted'])
        if kind in self._memory_accepted:
            return copy.deepcopy(self._memory_accepted[kind])
        return copy.deepcopy(DEFAULTS[kind])

    # --- reading ------------------------------------------------------------------------------
    def load(self) -> Snapshot:
        """Current snapshot, cached by the files' mtimes. An unsafe or vanished store keeps the last
        good snapshot; a fresh process facing an unsafe store fails tight."""
        with self._lock:
            try:
                if not self._check_dir():
                    if self._last_good is not None:
                        return replace_alerts(self._last_good, ['gate directory vanished'])
                    return _defaults()
                key = (self._mtime('.'),) + tuple(self._mtime(name) for name in [*FILES.values(), DIGESTS, KEY])
                if key == self._cache_key and self._cache is not None:
                    return self._cache
                snapshot = self._load_uncached()
            except (UnsafeStore, OSError) as exc:
                alert = f'unsafe: {exc}'
                snapshot = replace_alerts(self._last_good, [alert]) if self._last_good is not None else \
                    _defaults([alert], tight=True)
                self._cache, self._cache_key = None, None
                return snapshot
            if not snapshot.alerts:
                self._last_good = snapshot
            self._cache, self._cache_key = snapshot, key
            return snapshot

    def _mtime(self, name):
        """Cache key part: content and permission changes both invalidate the cached snapshot."""
        try:
            info = os.lstat(self.root / name)
            return (info.st_mtime_ns, info.st_ctime_ns, info.st_mode, info.st_ino, info.st_size)
        except FileNotFoundError:
            return None

    def _load_uncached(self) -> Snapshot:
        digests, key = self._digests(), self._key()
        values, alerts, signed = {}, [], set()
        for kind, name in FILES.items():
            raw = self._read_file(name)
            entry = digests.get(kind) if isinstance(digests.get(kind), dict) else None
            accepted = self._accepted_value(key, kind, entry)
            if raw is None:
                # The in-memory floor can preserve restrictions after both files disappear,
                # but it cannot silently preserve permission to send conversation data.
                if entry is not None or kind in self._memory_accepted:
                    alerts.append(f'{name} removed')
                values[kind] = accepted
                continue
            try:
                current = _decode(kind, raw)
            except ValueError:
                alerts.append(f'{name} unreadable')
                values[kind] = accepted
                continue
            if self._entry_valid(key, kind, entry, _sha(raw)) and _valid(kind, current):
                values[kind] = current
                signed.add(kind)
            elif entry is None and key is None and kind not in self._memory_accepted and current == DEFAULTS[kind]:
                values[kind] = current
            else:
                alerts.append(f'{name} changed without the gate' if _valid(kind, current) else f'{name} malformed')
                values[kind] = _narrowest(kind, accepted, current)
        for kind, name in FILES.items():
            # A running gate never goes wider than what it holds, whichever branch produced the value
            # (a forged digest entry also feeds the removed, unreadable and tampered branches).
            held = self._memory_accepted.get(kind) if self.floor else None
            if held is not None:
                narrowed = _narrowest(kind, held, values[kind])
                if narrowed != values[kind]:
                    alerts.append(f'{name} widened by another process; held back until the gate restarts')
                    values[kind] = narrowed
            if kind in signed:
                self._memory_accepted[kind] = copy.deepcopy(values[kind])
        return Snapshot(config=values['config'], rules=values['rules'], grants=values['grants'],
                        cron=values['cron'], alerts=alerts)

    # --- writing (the gate's own writes are accepted) ----------------------------------------------
    def write(self, kind, value):
        with self._locked():
            self._write_kind(kind, value, lambda held: copy.deepcopy(value))

    def _write_kind(self, kind, value, own_change=None):
        """Write and accept ``value``. A running gate moves its floor only by ``own_change`` (a function
        of the held value), so writing on top of another process's widening does not adopt it."""
        if not _valid(kind, value):
            raise ValueError(f'invalid {kind}')
        # Validate routing at acceptance. A bad route in an unaccepted edit
        # must not suppress a stricter mode or owner removal in the same file.
        if kind == 'config':
            for flag in ('observe_model', 'enforce_model'):
                flag_val = value.get(flag, False)
                if type(flag_val) is not bool:
                    raise ValueError(f'{flag} must be a boolean')
            if value.get('observe_model') or value.get('enforce_model') or value.keys() & {'inference', 'reviewer', 'evidence'}:
                reviewer.settings(value)
        data = _encode(kind, value)
        key = self._key(create=True)
        sha = _sha(data)
        digests = self._digests()
        entry = dict(digests.get(kind) or {})
        # Two phases: a crash between the file and its digest is never mistaken for tampering.
        entry.update(pending_sha256=sha, pending_accepted=value, pending_mac=self._mac(key, kind, sha, value))
        digests[kind] = entry
        self._write_file(DIGESTS, _encode('config', digests))
        self._write_file(FILES[kind], data)
        digests[kind] = {'sha256': sha, 'accepted': value, 'mac': self._mac(key, kind, sha, value)}
        self._write_file(DIGESTS, _encode('config', digests))
        held = self._memory_accepted.get(kind) if self.floor else None
        if held is not None and own_change is not None:
            self._memory_accepted[kind] = own_change(copy.deepcopy(held))
        elif held is None:
            self._memory_accepted[kind] = copy.deepcopy(value)
        self._cache_key = None

    def _current(self, kind):
        """Read-modify-write source: what is on disk and accepted now, never this process's narrowed
        view (writing that back would erase another process's entries). The floor is left as it was."""
        saved, floor = copy.deepcopy(self._memory_accepted), self.floor
        self.floor = False
        try:
            return copy.deepcopy(getattr(self._load_uncached(), kind))
        finally:
            self._memory_accepted, self.floor = saved, floor

    def add_grant(self, grant: dict):
        with self._locked():
            grants = self._current('grants')
            grants.append(grant)
            self._write_kind('grants', grants, lambda held: held + [copy.deepcopy(grant)])

    def consume_once(self, grant_id: str) -> bool:
        """Atomically remove a ``once`` grant; True only for the caller that removed it."""
        with self._locked():
            grants = self._current('grants')
            kept = [grant for grant in grants if grant.get('id') != grant_id]
            if len(kept) == len(grants):
                return False
            self._write_kind('grants', kept, lambda held: [g for g in held if g.get('id') != grant_id])
            return True

    def add_always_rule(self, entry: dict):
        with self._locked():
            rules = self._current('rules')
            if entry not in rules.setdefault('always', []):
                rules['always'].append(entry)

            def own(held):
                held.setdefault('always', [])
                if entry not in held['always']:
                    held['always'].append(copy.deepcopy(entry))
                return held
            self._write_kind('rules', rules, own)

    def set_cron_authority(self, job_id: str, authority: dict):
        with self._locked():
            cron = self._current('cron')
            cron[str(job_id)] = authority
            self._write_kind('cron', cron, lambda held: {**held, str(job_id): copy.deepcopy(authority)})

    # --- owner command support ----------------------------------------------------------------
    def init(self):
        """Create missing files with defaults; accept whatever exists now as the first baseline."""
        with self._locked():
            for kind, name in FILES.items():
                raw = self._read_file(name)
                value = copy.deepcopy(DEFAULTS[kind]) if raw is None else _decode(kind, raw)
                if (kind == 'config' and isinstance(value, dict) and value.keys() & {'inference', 'reviewer', 'evidence'}
                        and not _valid(kind, value)):
                    raise ValueError('invalid config.json, fix before initializing')
                self._write_kind(kind, value if _valid(kind, value) else copy.deepcopy(DEFAULTS[kind]))
            self._cache_key = None

    def pending_changes(self) -> dict:
        """``{name: (accepted, current)}`` for files that differ from their accepted contents."""
        digests, key = self._digests(), self._key()
        changes = {}
        for kind, name in FILES.items():
            raw = self._read_file(name)
            entry = digests.get(kind)
            if raw is not None and not self._entry_valid(key, kind, entry, _sha(raw)):
                changes[name] = (self._accepted_value(key, kind, entry), _decode(kind, raw))
        return changes

    def accept(self):
        """Accept every current file as the new baseline (the owner reviewed the diff)."""
        with self._locked():
            for kind, name in FILES.items():
                raw = self._read_file(name)
                if raw is not None:
                    value = _decode(kind, raw)
                    if not _valid(kind, value):
                        raise ValueError(f'{name} is malformed; fix it before accepting')
                    self._write_kind(kind, value)
            self._cache_key = None


def replace_alerts(snapshot: Snapshot, alerts) -> Snapshot:
    return Snapshot(config=copy.deepcopy(snapshot.config), rules=copy.deepcopy(snapshot.rules),
                    grants=copy.deepcopy(snapshot.grants), cron=copy.deepcopy(snapshot.cron),
                    alerts=list(snapshot.alerts) + list(alerts))


def new_grant_id() -> str:
    return f'{time.time_ns():x}-{os.getpid():x}-{secrets.token_hex(4)}'
