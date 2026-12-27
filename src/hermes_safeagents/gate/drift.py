"""Hermes contract check: verify the exact modules and symbols ``bridge.py`` relies on.

Replaces the brittle 44-file SHA-256 hash lock (which turned prompting off on every Hermes update)
with targeted runtime contract checks. A broken approval-critical contract turns prompting off
(fail-closed to block); a broken non-approval contract is recorded while prompting stays allowed.
Full dispatch verification runs in ``scripts/check.py --suite hermes``.
"""
from __future__ import annotations

import importlib
import re

from . import bridge

# Approval-critical Hermes contracts: if any of these go missing or stop being callable, prompting
# is disabled (fail-closed) so the gate cannot accidentally let Hermes auto-approve.
APPROVAL_CONTRACTS: dict[str, tuple[str, ...]] = {
    'approval.gate': ('_presence', '_yolo_active'),
    'approval.context': ('_get_approval_mode', '_get_session_platform', 'prompt_authority', '_get_approval_config'),
    'agent.turn_facade': ('detached_fork_origin',),
    'hermes_cli.plugins': ('get_plugin_manager', '_resolve_hook_callback_timeout'),
    'gateway.session_context': ('get_session_env',),
    'gateway.slash_access': ('policy_for_chat_type',),
    'hermes_cli.config': ('load_config_readonly',),
}

# Non-approval Hermes contracts used by bridge.py (detection, cwd, message classification, cron).
RUNTIME_CONTRACTS: dict[str, tuple[str, ...]] = {
    'approval.detection.patterns': ('detect_dangerous_command', 'detect_hardline_command', 'hardline_scan_incomplete'),
    'approval.detection.remote_vcs': ('detect_remote_writes',),
    'approval.threat_patterns': ('scan_for_threats',),
    'tools.terminal_tool': ('tool_session_cwd',),
    'terminal_backends.lifecycle': ('get_active_env',),
    'agent.conversation_compression': ('_is_real_user_message',),
    'cron.execution_identity': ('current_cron_execution',),
    'agent.session_worktrees': ('_calling_agent',),
}

# Symbols that are data/ContextVars rather than callables.
NON_CALLABLE_SYMBOLS = frozenset({'_calling_agent'})

# Kept for legacy tests/records that reference approval-sensitive paths.
APPROVAL_FILES = frozenset({
    'approval/gate.py', 'approval/context.py', 'approval/gateway_wait.py', 'approval/prompt.py',
    'gateway/approval_actor.py', 'gateway/session_finite.py', 'hermes_cli/plugins.py',
    'hermes_cli/plugins_dispatch.py', 'agent/turn_facade.py',
})
_ROW = re.compile(r'^\| `([^`]+)` \| `([0-9a-f]{64})` \|$', re.M)


def parse_inventory(text: str) -> dict:
    """The cited-files table of GATE_INVENTORY.md as ``{path: sha256}``."""
    return dict(_ROW.findall(text))


def check(contracts: dict[str, tuple[str, ...]] | None = None, *, importer=None) -> list:
    """Verify every Hermes module and symbol required by ``bridge.py``.

    Returns a sorted list of missing or broken contracts (empty when all match).
    When Hermes is not importable at all, every approval contract counts as drifted.
    """
    use_default = contracts is None and importer is None
    if use_default and bridge.hermes_root() is None:
        return sorted(APPROVAL_CONTRACTS)
    load = importlib.import_module if importer is None else importer
    target = {**APPROVAL_CONTRACTS, **RUNTIME_CONTRACTS} if contracts is None else contracts
    drifted = []
    for module_name, symbols in sorted(target.items()):
        try:
            module = load(module_name)
        except Exception:
            drifted.append(module_name)
            continue
        for symbol in symbols:
            if not hasattr(module, symbol):
                drifted.append(f'{module_name}:{symbol}')
            elif symbol not in NON_CALLABLE_SYMBOLS and not callable(getattr(module, symbol)):
                drifted.append(f'{module_name}:{symbol}')
    return drifted


def prompting_allowed(drifted) -> bool:
    for entry in drifted:
        module = entry.split(':', 1)[0]
        if module in APPROVAL_CONTRACTS or entry in APPROVAL_FILES or entry.startswith('<'):
            return False
    return True
