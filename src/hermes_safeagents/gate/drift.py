"""Hermes drift: compare the installed Hermes files the gate relies on with the hashes recorded in
docs/GATE_INVENTORY.md (shipped as ``hermes_hashes.py``). Drift in an approval-related file turns
prompting off (gate-decisions)."""
from __future__ import annotations

import hashlib
import re
from pathlib import Path

from . import bridge
from .hermes_hashes import HASHES

# Files whose change could alter whether a gate prompt reaches the owner alone.
APPROVAL_FILES = frozenset({
    'approval/gate.py', 'approval/context.py', 'approval/gateway_wait.py', 'approval/prompt.py',
    'gateway/approval_actor.py', 'gateway/session_finite.py', 'hermes_cli/plugins.py',
    'hermes_cli/plugins_dispatch.py', 'agent/turn_facade.py',
})
_ROW = re.compile(r'^\| `([^`]+)` \| `([0-9a-f]{64})` \|$', re.M)


def parse_inventory(text: str) -> dict:
    """The cited-files table of GATE_INVENTORY.md as ``{path: sha256}``."""
    return dict(_ROW.findall(text))


def check(root=None, hashes=None) -> list:
    """Paths whose installed content differs from the recorded hash, or that are missing.
    When Hermes itself cannot be located, every approval file counts as drifted."""
    hashes = HASHES if hashes is None else hashes
    root = bridge.hermes_root() if root is None else Path(root)
    if root is None:
        return sorted(path for path in hashes if path in APPROVAL_FILES) or ['<hermes not found>']
    drifted = []
    for path, expected in sorted(hashes.items()):
        try:
            actual = hashlib.sha256((Path(root) / path).read_bytes()).hexdigest()
        except OSError:
            actual = None
        if actual != expected:
            drifted.append(path)
    return drifted


def prompting_allowed(drifted) -> bool:
    return not any(path in APPROVAL_FILES or path.startswith('<') for path in drifted)
