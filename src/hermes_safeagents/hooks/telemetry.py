"""Metadata-only native observations. No approval authority, input capture or injection."""
import atexit
import json
import logging
import os
import queue
from pathlib import Path
import importlib.util
import stat
import threading
import time
from urllib.parse import urlsplit
import uuid
import weakref

LOG = logging.getLogger('hermes-safeagents')


if __package__:
    from ..shared.identity import identifier
else:
    # File-path fixture loaders do not provide a package for relative imports.
    _identity_spec = importlib.util.spec_from_file_location(
        'hermes_safeagents_identity', Path(__file__).resolve().parents[1] / 'shared' / 'identity.py')
    _identity = importlib.util.module_from_spec(_identity_spec)
    _identity_spec.loader.exec_module(_identity)
    identifier = _identity.identifier


def observed_route(base_url, api_mode):
    if api_mode not in ('chat_completions', 'chat') or not isinstance(base_url, str):
        return None
    try:
        url = urlsplit(base_url)
        if url.scheme != 'http' or url.hostname not in ('127.0.0.1', 'localhost') or url.username or url.password or url.query or url.fragment:
            return None
        if url.port == 8788 and url.path.rstrip('/') == '/api/coding/paas/v4':
            return 'safeagents-glm'
        if url.port == 8789 and url.path.rstrip('/') == '/v1':
            return 'safeagents-local'
    except ValueError:
        pass
    return None


_INSTANCES = weakref.WeakSet()
EXIT_FLUSH_SECONDS = 1.0
DROP_LOG_EVERY = 1000
EVIDENCE_FILE = 'authorization-evidence.jsonl'
SHADOW_FILE = 'authorization-shadow.jsonl'
GATE_FILE = 'gate-decisions.jsonl'
EVIDENCE_CAP_BYTES = 32 * 1024 * 1024


def _after_fork_in_child():
    for collector in list(_INSTANCES):
        collector._reset_after_fork()


def _flush_at_exit():
    # Bounded: a stalled store must not hang interpreter shutdown. Rows still queued after the
    # bound (or lost to an abnormal exit such as SIGKILL) are not persisted.
    deadline = time.monotonic() + EXIT_FLUSH_SECONDS
    for collector in list(_INSTANCES):
        try:
            collector.flush(max(0.0, deadline - time.monotonic()))
        except Exception:
            pass


if hasattr(os, 'register_at_fork'):
    os.register_at_fork(after_in_child=_after_fork_in_child)
atexit.register(_flush_at_exit)


TASK_SHAPES = ('session', 'review', 'subagent', 'cron', 'other', 'missing')


REVIEW_ORIGIN = 'background_review'   # agent/background_review.py write_origin


def _in_review_fork():
    """Whether the call runs in Hermes's background skill/memory review fork; None when Hermes cannot be
    asked. The fork origin is a context variable (agent/turn_facade.py), readable here because Hermes
    runs hooks under a copy of the caller's context. Other forks (a side question the user asked,
    plugin forks) are not the review."""
    try:
        from agent.turn_facade import detached_fork_origin
        return detached_fork_origin() == REVIEW_ORIGIN
    except Exception:
        return None


# Not hooks/evidence.py task_shape: that one is a finer, trial-report vocabulary; this one is what the
# pane needs to tell Hermes's own background work from the user's turns.
def task_shape(session_id, task_id, review=False):
    """Text-free shape of a call's task. ``review``: a Hermes background review fork. ``subagent`` and
    ``cron``: Hermes's ``sa-`` and ``cron:`` task ids. ``session``: the session's own task. ``other``:
    anything else, including compaction continuations (task id = the previous session id) and turns
    whose caller gave no task id (Hermes then uses a random uuid4), so ``other`` stays the user's."""
    if review:
        return 'review'
    if not isinstance(task_id, str) or not task_id:
        return 'missing'
    if task_id == session_id:
        return 'session'
    if task_id.startswith('sa-'):
        return 'subagent'
    if task_id.startswith('cron:'):
        return 'cron'
    return 'other'


class Telemetry:
    """Observers only enqueue (O(1), never block); one daemon writer thread persists rows.

    Hermes treats pre_tool_call as fail-closed: a callback that raises or runs past
    plugins.hook_callback_timeout blocks the tool call. Storage latency must therefore
    never be on the hook path. When the bounded queue is full the row is dropped and
    counted; writer errors are counted and logged, never raised to a hook.
    """
    QUEUE_LIMIT = 10_000

    def __init__(self, directory, queue_limit=None):
        self.directory = Path(directory)
        self._queue_limit = queue_limit or self.QUEUE_LIMIT
        self.evidence_cap_bytes = EVIDENCE_CAP_BYTES
        self._reset_after_fork()
        _INSTANCES.add(self)

    def _reset_after_fork(self):
        """Fresh locks, empty queue and counters; also the initial state.

        A forked child inherits only the forking thread: locks held by other threads would
        never be released and queued rows would be written twice (parent and child).
        """
        self.lock = threading.Lock()
        self._start_lock = threading.Lock()
        self._stats_lock = threading.Lock()
        self.queue = queue.Queue(maxsize=self._queue_limit)
        self.dropped = 0
        self.write_errors = 0
        self._writer = None
        self._writer_pid = os.getpid()

    def stats(self):
        with self._stats_lock:
            return {'queued': self.queue.qsize(), 'dropped': self.dropped, 'write_errors': self.write_errors}

    def _append(self, name, row):
        # Never blocks: enqueue or drop. Raw callback kwargs never reach here.
        self._ensure_writer()
        try:
            self.queue.put_nowait((name, row))
        except queue.Full:
            with self._stats_lock:
                self.dropped += 1
                count = self.dropped
            if count == 1 or count % DROP_LOG_EVERY == 0:
                LOG.warning('Security observation queue full; %d row(s) dropped so far', count)

    def append_evidence(self, row):
        self._append(EVIDENCE_FILE, row)

    def append_shadow(self, row):
        self._append(SHADOW_FILE, row)

    def append_gate(self, row):
        self._append(GATE_FILE, row)

    def _ensure_writer(self):
        if self._writer_pid != os.getpid():
            self._reset_after_fork()  # fallback when the fork hook did not run
        if self._writer is not None and self._writer_pid == os.getpid() and self._writer.is_alive():
            return
        with self._start_lock:
            if self._writer is not None and self._writer_pid == os.getpid() and self._writer.is_alive():
                return
            writer = threading.Thread(target=self._run_writer, name='hermes-safeagents-telemetry', daemon=True)
            self._writer, self._writer_pid = writer, os.getpid()
            writer.start()

    def _run_writer(self):
        while True:
            name, row = self.queue.get()
            try:
                self._write(name, row)
            except BaseException as exc:
                with self._stats_lock:
                    self.write_errors += 1
                LOG.warning('Security observation write failed (%s); row dropped', type(exc).__name__)
            finally:
                self.queue.task_done()

    def flush(self, timeout=5.0):
        """Wait until every queued row has been written; True when drained."""
        deadline = time.monotonic() + timeout
        while self.queue.unfinished_tasks:
            if time.monotonic() >= deadline:
                return False
            time.sleep(0.002)
        return True

    def _write(self, name, row):
        # Fixed filenames only; raw callback kwargs are never serialized.
        if self.directory.is_symlink():
            raise OSError('symlink refused')
        self.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        if self.directory.stat().st_uid != os.getuid():
            raise PermissionError('store owner mismatch')
        self.directory.chmod(0o700)
        data = (json.dumps(row, allow_nan=False) + '\n').encode()
        with self.lock:
            if name in (EVIDENCE_FILE, SHADOW_FILE, GATE_FILE):
                self._rotate_if_needed(self.directory / name, len(data))
            fd = os.open(self.directory / name, os.O_WRONLY | os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW, 0o600)
            with os.fdopen(fd, 'ab') as stream:
                info = os.fstat(stream.fileno())
                if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid():
                    raise PermissionError('invalid store target')
                os.fchmod(stream.fileno(), 0o600)
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())

    def _rotate_if_needed(self, path, incoming):
        # Writer thread only. Keeps at most one previous file (<name>.1); symlinks and non-regular
        # targets are never rotated (the checked open below then refuses them).
        try:
            info = os.lstat(path)
        except FileNotFoundError:
            return
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid():
            return
        if info.st_size > 0 and info.st_size + incoming > self.evidence_cap_bytes:
            rotated = path.with_name(path.name + '.1')
            os.replace(path, rotated)
            os.chmod(rotated, 0o600, follow_symlinks=False)

    def pre_api_request(self, *, session_id='', turn_id='', api_request_id='', provider='', base_url='', api_mode='', **_private):
        if not identifier(session_id):
            return
        self._append('security-routes.jsonl', {
            'schema': 1, 'time': time.time(), 'session_id': identifier(session_id),
            'turn_id': identifier(turn_id), 'api_request_id': identifier(api_request_id),
            'provider': identifier(provider), 'api_mode': identifier(api_mode),
            'route': observed_route(base_url, api_mode), 'origin': 'native_hook', 'host_pid': os.getpid(),
        })

    def _tool(self, stage, *, tool_name='', session_id='', turn_id='', tool_call_id='', api_request_id=None, status=None,
              task_id='', **_private):
        session_id, turn_id, tool_call_id, api_request_id = (
            identifier(value) for value in (session_id, turn_id, tool_call_id, api_request_id))
        if not session_id or not tool_call_id:
            return
        components = [session_id, turn_id, tool_call_id]
        if api_request_id is not None:
            components.append(api_request_id)
        key = json.dumps(components, separators=(',', ':'))
        event_id = str(uuid.uuid5(uuid.NAMESPACE_URL, 'hermes-safeagents:' + key))
        if stage == 'pre':
            outcome = 'proposed'
        elif status in ('ok', 'success', 'completed'):
            outcome = 'completed'
        elif status in ('error', 'blocked', 'cancelled'):
            outcome = status
        else:
            outcome = 'unknown'
        execution = 'tool_returned' if outcome == 'completed' else outcome
        detail = {
            'proposed': 'Tool proposed; no contextual enforcement',
            'completed': 'Tool returned successfully; side effects not independently verified',
            'blocked': 'Tool blocked before execution; not executed',
            'cancelled': 'Tool cancelled; execution and side effects unknown',
            'error': 'Tool reported an error; side effects unknown',
            'unknown': 'Tool outcome unknown; execution and side effects unknown',
        }[outcome]
        self._append('security-events.jsonl', {
            'schema': 1, 'id': event_id, 'time': time.time(), 'session_id': identifier(session_id),
            'turn_id': turn_id, 'tool_call_id': tool_call_id, 'api_request_id': api_request_id,
            'source': 'hermes', 'origin': 'traffic', 'tool': identifier(tool_name),
            'task_shape': task_shape(session_id, task_id, _in_review_fork()),
            'status': outcome, 'execution': execution, 'detail': detail,
            'reviewable': False,
        })

    def pre_tool_call(self, **kwargs):
        self._tool('pre', **kwargs)
        return None

    def post_tool_call(self, **kwargs):
        self._tool('post', **kwargs)
        return None


def register_observers(ctx, collector):
    def guarded(name):
        def observe(**kwargs):
            try:
                getattr(collector, name)(**kwargs)
            except Exception as exc:
                # Observation is fail-open by design, not a policy gate.
                LOG.warning('Security observation unavailable (%s); execution not intercepted', type(exc).__name__)
            return None
        return observe
    for event in ('pre_api_request', 'pre_tool_call', 'post_tool_call'):
        ctx.register_hook(event, guarded(event))
