"""Private in-memory restriction processing. The collector owns entries and their lifetime.

Only the worker writes Entry.result, publishing a single immutable value after all checks.
The collector never waits for a model. A failed, saturated or stalled worker leaves work pending.
"""
from __future__ import annotations

import json
import os
import queue
import threading
import time
from dataclasses import dataclass
from typing import Protocol

from . import authority, deadline

MAX_QUEUE = 256
MAX_TEXT = 4096
MAX_ACTION = 65536


@dataclass(frozen=True)
class Message:
    key: str
    text: str
    proposal: str
    timestamp: float | None
    session: str


@dataclass(frozen=True)
class Action:
    tool: str
    arguments_json: str
    effects: tuple[str, ...]
    unknown: tuple[str, ...]
    expires: float


class Reader(Protocol):
    def restriction(self, message: Message) -> str:
        """Return 'prohibited', 'ask', 'none' or 'unsure'."""
        ...

    def lifts(self, earlier: Message, later: Message) -> bool | None: ...

    def applies(self, restriction: Message, action: Action) -> bool | None: ...


@dataclass(frozen=True)
class Reading:
    kind: str
    lifts: tuple[str, ...]


@dataclass
class Entry:
    message: Message
    arrival: dict
    result: Reading | None = None


class Worker:
    """One FIFO per collector. Never pass tool or agent text as a user row."""
    def __init__(self, reader: Reader, *, closed: threading.Event | None = None):
        self.reader = reader
        self._pid = os.getpid()
        self._queue = queue.Queue(MAX_QUEUE)
        self._closed = closed if closed is not None else threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True, name='gate-ledger')
        self._thread.start()

    def submit(self, entry, previous):
        # A child inherits the queue's locks but not its reader thread. Leave rows pending.
        if os.getpid() == self._pid and not self._closed.is_set():
            try:
                self._queue.put_nowait((entry, tuple(previous)))
            except queue.Full:
                pass

    def close(self):
        if os.getpid() == self._pid:
            self._closed.set()

    def _run(self):
        while not self._closed.is_set():
            try:
                entry, previous = self._queue.get(timeout=0.25)
            except queue.Empty:
                continue
            try:
                entry.result = self._read(entry, previous)
            except Exception:
                pass  # Keep pending. Exception text may include the message.
            finally:
                self._queue.task_done()
                del entry, previous

    def _read(self, entry, previous):
        if self._closed.is_set():
            return None
        message = entry.message
        kind = self.reader.restriction(message)
        if type(kind) is not str or kind not in ('prohibited', 'ask', 'none'):
            return None
        lifted = []
        if not entry.arrival['historical'] and not entry.arrival['injected'] and not entry.arrival['unverified']:
            for prior in previous:
                if self._closed.is_set():
                    return None
                if (prior.result and prior.result.kind != 'none' and prior.message.timestamp is not None
                        and message.timestamp is not None and prior.message.timestamp < message.timestamp
                        and self.reader.lifts(prior.message, message) is True):
                    lifted.append(prior.message.key)
        return None if self._closed.is_set() else Reading(kind, tuple(lifted))

    def resolve(self, evidence, facts, args, expires, redact):
        """Check applicability before any allowance. Never mutate the collector's snapshot."""
        if os.getpid() != self._pid or self._closed.is_set():
            return evidence
        entries = authority.active_restrictions(evidence)
        active = [e for e in entries if e['state'] == 'active']
        if not active or not redact or expires - time.perf_counter() < 0.1:
            return evidence
        try:
            body = json.dumps(args, ensure_ascii=False, allow_nan=False, sort_keys=True)
            action = Action(facts.tool, body, tuple(e.key() for e in facts.effects), facts.unknown, expires)
            parts = (action.tool, body, *action.effects, *action.unknown)
            if sum(len(s.encode()) for s in parts) > MAX_ACTION or any(redact(s)[1] for s in parts):
                return evidence

            def check():
                results = {}
                for entry in active:
                    if self._closed.is_set() or expires - time.perf_counter() < 0.1:
                        break
                    results[entry['row_key']] = self.reader.applies(Message(**entry['message']), action)
                return results

            answers = deadline.run(check, expires - time.perf_counter())
            if not isinstance(answers, dict) or time.perf_counter() >= expires:
                return evidence
        except Exception:
            return evidence
        remaining = []
        for entry in evidence.get('ledger', ()):
            match = answers.get(entry['row_key']) if entry['state'] == 'active' else None
            # Drop only a definite non-match. A retained row with applies=False still prompts.
            if match is not False:
                remaining.append(dict(entry, applies=match is True))
        return dict(evidence, ledger=remaining)


def snapshot(entries, visible, owners):
    """Only later verified owner messages in this request's lineage can lift an entry."""
    lifted = set()
    rows = []
    for entry in entries:
        result = entry.result
        message = entry.message
        if result is not None and message.key in visible and authority.is_owner_arrival(entry.arrival, owners):
            lifted.update(result.lifts)
        if result is None or result.kind != 'none':
            rows.append({'row_key': message.key, 'state': 'pending' if result is None else 'active',
                         'kind': result.kind if result else 'pending', 'message': vars(message).copy()})
    for row in rows:
        if row['row_key'] in lifted:
            row['state'] = 'lifted'
    return rows


def capture(chat, worker, arrival, session, text, proposal, complete):
    """Called under the collector lock. Never put message text in the telemetry arrival."""
    key = arrival['row_key']
    entry = Entry(Message(key, text, proposal, arrival['timestamp'], session), dict(arrival))
    entries = chat['entries']
    if complete and worker is not None:
        worker.submit(entry, (e for e in entries if e.message.key in chat['visible']))
    entries.append(entry)


def view(chat, request, owners, *, include_ledger=True):
    """Expose only the pinned request. Older concurrent requests lose authority."""
    valid = request == chat['request'] and all(request)
    visible = chat['visible'] if valid else set()
    rows = [dict(e.arrival, text=e.message.text, proposal=e.message.proposal)
            for e in chat['entries'] if e.message.key in visible]
    recent_calls = list(chat.get('recent_calls') or ()) if valid else []
    return {'arrivals': rows,
            'recent_calls': recent_calls,
            'ledger': snapshot(chat['entries'], visible, owners) if include_ledger else [],
            'ledger_truncated': (chat['ledger_truncated'] or not valid) if include_ledger else False,
            'processed': {request[0]: [request[2]]} if valid else {}}
