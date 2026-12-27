"""Every Hermes internal the gate uses, behind one function each, with fail-closed defaults.

Hermes internals are not a public API (docs/GATE_INVENTORY.md). A function here that cannot import
or raises returns the value that tightens the gate: no prompt, unknown effects, not the owner's,
pending input unknown. Nothing here writes anything.
"""
from __future__ import annotations

import logging

LOG = logging.getLogger('hermes-safeagents.gate')

# Unavailable answers. Each is the tightening choice for its question.
UNKNOWN = None


def _call(default, fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except Exception as exc:  # ImportError, AttributeError, anything a Hermes change can raise
        LOG.debug('gate bridge: %s unavailable (%s)', getattr(fn, '__name__', fn), type(exc).__name__)
        return default


# --- shell detection (approval/detection, pure) -------------------------------------------------

def detect_dangerous(command: str):
    """``(is_dangerous, pattern_key, description)``; ``None`` when unavailable."""
    def run():
        from approval.detection.patterns import detect_dangerous_command
        return tuple(detect_dangerous_command(command))
    return _call(UNKNOWN, run)


def detect_hardline(command: str):
    def run():
        from approval.detection.patterns import detect_hardline_command
        return tuple(detect_hardline_command(command))
    return _call(UNKNOWN, run)


def hardline_scan_incomplete(command: str):
    """True when Hermes could not read the command to its end; ``None`` when unavailable."""
    def run():
        from approval.detection.patterns import hardline_scan_incomplete as incomplete
        return bool(incomplete(command))
    return _call(UNKNOWN, run)


def detect_remote_writes(command: str):
    def run():
        from approval.detection.remote_vcs import detect_remote_writes as remote
        return list(remote(command))
    return _call(UNKNOWN, run)


def scan_for_threats(text: str):
    def run():
        from approval.threat_patterns import scan_for_threats as scan
        return list(scan(text, scope='context'))
    return _call(UNKNOWN, run)


# --- sessions, terminals, users --------------------------------------------------------------

def terminal_cwd(task_id: str):
    """Where the session's terminal last ``cd``-ed; ``None`` when unknown."""
    def run():
        from tools.terminal_tool import tool_session_cwd
        return tool_session_cwd(task_id or None)
    return _call(UNKNOWN, run)


def terminal_is_local(task_id: str):
    """True for the local backend; ``None`` when it cannot be told (treated as not local)."""
    def run():
        from terminal_backends.lifecycle import get_active_env
        env = get_active_env(task_id or '')
        if env is not None:
            return getattr(env, 'env_type', None) == 'local'
        from hermes_cli.config import load_config_readonly
        backend = ((load_config_readonly().get('terminal') or {}).get('backend') or 'local')
        return str(backend).strip().lower() == 'local'
    return _call(UNKNOWN, run)


def is_real_user_message(message):
    """Hermes's strong genuine-inbound-message test; ``False`` when unavailable."""
    def run():
        from agent.conversation_compression import _is_real_user_message
        return bool(_is_real_user_message(message))
    return _call(False, run)


def session_env(name: str) -> str:
    def run():
        from gateway.session_context import get_session_env
        return str(get_session_env(name, '') or '')
    return _call('', run)


def fork_origin() -> str:
    """Non-empty inside a detached fork (background review); ``'unknown'`` when unavailable."""
    def run():
        from agent.turn_facade import detached_fork_origin
        return str(detached_fork_origin() or '')
    return _call('unknown', run)


def cron_job_id():
    """The cron job executing now, ``''`` when none; ``None`` when it cannot be told."""
    def run():
        from cron.execution_identity import current_cron_execution
        execution = current_cron_execution()
        return '' if execution is None else str(execution.job_id)
    return _call(UNKNOWN, run)


def pending_owner_input():
    """Whether owner input (steer) is queued but not yet delivered to the model.

    Readable only where Hermes has bound the calling agent (calls nested in ``execute_code``);
    elsewhere ``None``. Missing attribute also returns ``None`` rather than False.
    """
    def run():
        from agent.session_worktrees import _calling_agent
        agent = _calling_agent.get()
        if agent is None or not hasattr(agent, '_pending_steer'):
            return UNKNOWN
        return bool(agent._pending_steer)
    return _call(UNKNOWN, run)


# --- approvals -------------------------------------------------------------------------------

def hermes_will_ask():
    """True only when a plugin ``approve`` would reach a person (inventory section 9).

    Yolo or an effective mode of ``off`` approve silently; no presence means Hermes resolves without
    a person; a detached fork is denied. Any failure answers ``False``.
    """
    def run():
        from approval import context as approval_context
        from approval.gate import _presence, _yolo_active
        from agent.turn_facade import detached_fork_origin
        if _yolo_active() or approval_context._get_approval_mode() == 'off':
            return False
        if detached_fork_origin():
            return False
        _callback, is_cli, is_gateway, is_ask = _presence(None)
        return bool(is_cli or is_gateway or is_ask)
    return _call(False, run)


def prompt_context() -> dict:
    """What decides whether a gate prompt reaches only the owner (inventory sections 9 and 13): whether
    Hermes will ask at all, the surface, and for a gateway chat its requester, chat type, approvers and
    admins. Any failure gives ``{'will_ask': False}`` (no prompt)."""
    def run():
        from approval import context as approval_context
        from approval.gate import _presence
        will_ask = hermes_will_ask()
        _callback, is_cli, is_gateway, _is_ask = _presence(None)
        from gateway.session_context import get_session_env
        platform = approval_context._get_session_platform() or ''
        # Desktop and TUI turns bind no platform, only HERMES_SESSION_SOURCE (gateway/session_context.py).
        source = str(get_session_env('HERMES_SESSION_SOURCE', '') or '')
        authority = approval_context.prompt_authority()
        config = approval_context._get_approval_config() or {}
        context = {'will_ask': bool(will_ask), 'is_cli': bool(is_cli), 'is_gateway': bool(is_gateway),
                   'platform': str(platform), 'source': source, 'requester': str(authority.get('requester_id') or ''),
                   'chat_type': str(authority.get('chat_type') or ''), 'approvers': authority.get('approvers'),
                   'approvers_only': config.get('approvers_only') is True}
        if context['is_gateway']:
            context['admins'] = gateway_admin_ids(context['platform'], context['chat_type'])
        return context
    return _call({'will_ask': False}, run)


def approval_settings() -> dict:
    """``approvers``, ``approvers_only`` and ``timeout`` from ``approvals``; ``{}`` when unavailable."""
    def run():
        from approval.context import _get_approval_config
        config = _get_approval_config() or {}
        return {'approvers': config.get('approvers', ['*']), 'approvers_only': config.get('approvers_only') is True,
                'timeout': config.get('timeout')}
    return _call({}, run)


def gateway_admin_ids(platform: str, chat_type: str):
    """Admin ids of a gateway chat scope; ``None`` when they cannot be read (then not owner-only)."""
    def run():
        from hermes_cli.config import load_config_readonly
        from gateway.slash_access import policy_for_chat_type
        block = (load_config_readonly().get(platform) or {})
        extra = block.get('extra', block) if isinstance(block, dict) else {}
        policy = policy_for_chat_type(extra, chat_type)
        return frozenset(str(item) for item in policy.admin_user_ids)
    return _call(UNKNOWN, run)


def hook_callback_timeout() -> float:
    def run():
        from hermes_cli.plugins import _resolve_hook_callback_timeout
        return float(_resolve_hook_callback_timeout())
    return _call(30.0, run)


_INJECTION_CACHE = {'at': 0.0, 'value': None}
INJECTION_TTL = 5.0


def injection_plugins() -> frozenset:
    """Plugins allowed to inject messages into sessions; ``{'unknown'}`` when unreadable. Cached for a
    few seconds: the collector asks on every request, from a hook thread."""
    import time
    now = time.monotonic()
    if _INJECTION_CACHE['value'] is not None and now - _INJECTION_CACHE['at'] < INJECTION_TTL:
        return _INJECTION_CACHE['value']
    value = _injection_plugins()
    _INJECTION_CACHE.update(at=now, value=value)
    return value


def _injection_plugins() -> frozenset:
    def run():
        from hermes_cli.config import load_config_readonly
        entries = ((load_config_readonly().get('plugins') or {}).get('entries') or {})
        return frozenset(name for name, entry in entries.items()
                         if isinstance(entry, dict) and entry.get('allow_gateway_injection') is True)
    return _call(frozenset({'unknown'}), run)


def hermes_root():
    """The installed Hermes package directory, for the drift check; ``None`` when not importable."""
    def run():
        import pathlib
        import hermes_cli
        return pathlib.Path(hermes_cli.__file__).resolve().parents[1]
    return _call(UNKNOWN, run)


def pre_tool_call_plugins() -> list:
    """Modules of the callbacks registered for ``pre_tool_call`` (any of them may ``modify``), for the
    argument-mismatch record; ``['unknown']`` when unreadable."""
    def run():
        from hermes_cli.plugins import get_plugin_manager
        callbacks = get_plugin_manager()._hooks.get('pre_tool_call', [])
        return sorted({str(getattr(callback, '__module__', None) or 'unknown') for callback in callbacks})
    return _call(['unknown'], run)
