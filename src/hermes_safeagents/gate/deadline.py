"""Enforced deadline for recognition (gate-decisions, design 3).

The hook does not wait for stalled work: recognition runs on a daemon thread under a copy of the
caller's context, and past the deadline the hook returns without its result. At most
``MAX_ABANDONED`` late workers may still be running; beyond that recognition is skipped.
"""
from __future__ import annotations

import contextvars
import threading

MAX_ABANDONED = 2
SKIPPED = object()
LATE = object()

_lock = threading.Lock()
_abandoned: set = set()


def abandoned() -> int:
    with _lock:
        _abandoned.difference_update({thread for thread in _abandoned if not thread.is_alive()})
        return len(_abandoned)


def run(fn, seconds: float):
    """``fn()``'s result, ``LATE`` if it did not finish in ``seconds``, or ``SKIPPED`` when too many
    earlier workers are still stuck. Exceptions from ``fn`` propagate to the caller."""
    if abandoned() >= MAX_ABANDONED:
        return SKIPPED
    context = contextvars.copy_context()
    box = {}
    done = threading.Event()

    def worker():
        try:
            box['value'] = context.run(fn)
        except BaseException as exc:  # handed back to the caller below
            box['error'] = exc
        finally:
            done.set()

    thread = threading.Thread(target=worker, name='hermes-safeagents-gate', daemon=True)
    thread.start()
    if not done.wait(max(0.0, seconds)):
        with _lock:
            _abandoned.add(thread)
        return LATE
    if 'error' in box:
        raise box['error']
    return box.get('value')
