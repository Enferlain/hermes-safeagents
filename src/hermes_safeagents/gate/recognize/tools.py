"""Every other tool family: code execution, skills, memory, cron, delegation, web, browser, MCP and
plugin tools, desktop UI tools, and the tool-search / connector-batch wrappers."""
from __future__ import annotations

import json
from urllib.parse import urlsplit

from .. import facts as F
from . import files, web

READ_ONLY_TOOLS = {
    'skill_view': 'skill.read', 'skills_list': 'skill.read', 'session_search': 'session.read',
    'tool_search': 'session.read', 'tool_describe': 'session.read', 'todo_list': 'ui.local', 'clarify': 'ui.local',
    'kanban_list': 'session.read', 'kanban_show': 'session.read', 'kanban_attachments': 'session.read',
    'a2a_list': 'session.read', 'a2a_discover': 'session.read', 'a2a_history': 'session.read',
    'lcm_grep': 'session.read', 'lcm_expand': 'session.read', 'lcm_status': 'session.read', 'lcm_doctor': 'session.read',
    'lcm_recall': 'session.read', 'recall': 'session.read', 'status': 'session.read', 'x_search': 'net.read',
    'setup_beat': 'ui.local', 'show_tip': 'ui.local', 'set_theme': 'ui.local', 'focus_pane': 'ui.local',
    'gui_tour': 'ui.local', 'annotate_preview': 'ui.local', 'desktop_preview': 'ui.local', 'drive_preview': 'ui.local',
    'read_terminal': 'session.read', 'read_window_below': 'session.read', 'close_terminal': 'ui.local',
    'react_to_message': 'ui.local', 'desktop_project': 'ui.local',
}
CONSEQUENTIAL_TOOLS = {
    'discord': 'message.send', 'discord_admin': 'identity.change', 'a2a_call': 'message.send',
    'a2a_orchestrate': 'delegate', 'manage_catalog': 'config.change', 'manage_connections': 'config.change',
    'text_to_speech': 'net.send', 'image_generate': 'net.send', 'video_generate': 'net.send',
    'xai_video_edit': 'net.send', 'xai_video_extend': 'net.send', 'video_analyze': 'net.send',
}
KANBAN_DELEGATE = {'kanban_create', 'kanban_schedule', 'kanban_request_review', 'kanban_request_changes'}
MEMORY_DELETE = {'remove', 'delete', 'replace', 'rewrite', 'clear'}


def simple(operation, target):
    def handler(tool, args, ctx):
        return F.Facts(tool=tool, effects=(F.Effect(operation, target or tool),), action=f'use {tool}')
    return handler


def execute_code(tool, args, ctx):
    code = args.get('code')
    if not isinstance(code, str):
        return F.unrecognized(tool, 'no code')
    return F.Facts(tool=tool, effects=(F.Effect('code.exec', 'execute_code'),), content_digests=(F.digest(code),),
                   action='run a Python script', details={'inline_code': code[:2000]}, cls=F.UNCLEAR)


def _operations(args):
    ops = args.get('operations')
    return ops if isinstance(ops, list) else [args]


def memory(tool, args, ctx):
    effects, actions = [], []
    for op in _operations(args):
        action = str((op or {}).get('action') or (op or {}).get('op') or '').lower() if isinstance(op, dict) else ''
        actions.append(action)
        if action in ('view', 'read', 'list', 'get', 'search'):
            effects.append(F.Effect('memory.read', str(args.get('target') or 'memory')))
        elif action in MEMORY_DELETE:
            effects.append(F.Effect('memory.delete', str(args.get('target') or 'memory')))
        else:
            effects.append(F.Effect('memory.write', str(args.get('target') or 'memory')))
    return F.Facts(tool=tool, effects=tuple(effects) or (F.Effect('memory.write', 'memory'),),
                   content_digests=(F.digest(args),), action='change memory' if any(
                       e.operation != 'memory.read' for e in effects) else 'read memory',
                   details={'memory_actions': [e.operation for e in effects], 'actions': actions})


def skill_manage(tool, args, ctx):
    effects, actions = [], []
    for op in _operations(args):
        action = str((op or {}).get('action') or '').lower() if isinstance(op, dict) else ''
        name = str((op or {}).get('name') or 'skill') if isinstance(op, dict) else 'skill'
        actions.append(action)
        effects.append(F.Effect('skill.delete' if action in ('delete', 'remove', 'archive') else 'skill.write', name))
    return F.Facts(tool=tool, effects=tuple(effects) or (F.Effect('skill.write', 'skill'),),
                   content_digests=(F.digest(args),), action='change skills', details={'actions': actions})


def cronjob_manage(tool, args, ctx):
    action = str(args.get('action') or '').lower()
    job = str(args.get('job_id') or args.get('name') or 'new job')
    if action in ('list', 'get', 'show', 'status', 'history', 'logs'):
        return F.Facts(tool=tool, effects=(F.Effect('session.read', f'cron {job}'),), action=f'{action} cron jobs')
    definition = {key: args.get(key) for key in ('schedule', 'prompt', 'script', 'skills', 'enabled_toolsets', 'workdir',
                                                  'deliver', 'no_agent', 'context_from', 'monitor')}
    return F.Facts(tool=tool, effects=(F.Effect('cron.change', job),), content_digests=(F.digest(definition),),
                   action=f'{action or "change"} cron job {job}', details={'cron_action': action, 'cron_job': job,
                                                                          'cron_definition': F.digest(definition)})


def delegate_task(tool, args, ctx):
    tasks = args.get('tasks') or args.get('message') or ''
    return F.Facts(tool=tool, effects=(F.Effect('delegate', 'subagent'),), content_digests=(F.digest(tasks),),
                   action=f'{args.get("action") or "start"} a subagent')


def vision_analyze(tool, args, ctx):
    url = str(args.get('image_url') or '')
    if url.startswith(('http://', 'https://')):
        effect = F.Effect('net.send' if web.data_shaped(url) else 'net.read', urlsplit(url).hostname or url)
    else:
        effect = files.read_effect(files.resolve(url, ctx))
    return F.Facts(tool=tool, effects=(effect,), action='look at an image')


def browser(tool, args, ctx):
    method = str(args.get('method') or args.get('action') or '')
    params = args.get('params') if isinstance(args.get('params'), dict) else {}
    url = str(params.get('url') or args.get('url') or '')
    if method in ('Page.navigate', 'navigate', 'goto', 'open') and url:
        host = urlsplit(url).hostname or url
        operation = 'net.send' if web.data_shaped(url) else 'net.read'
        return F.Facts(tool=tool, effects=(F.Effect(operation, host),), action=f'open {url[:80]}')
    facts = F.Facts(tool=tool, effects=(F.Effect('browser.act', method or tool),), action=f'browser {method or tool}',
                    content_digests=(F.digest(args),))
    return facts.with_unknown('what a browser action does depends on the page')


def kanban(tool, args, ctx):
    operation = 'delegate' if tool in KANBAN_DELEGATE else 'config.change'
    return F.Facts(tool=tool, effects=(F.Effect(operation, 'kanban'),), action=tool.replace('_', ' '),
                   content_digests=(F.digest(args),))


def mcp(tool, args, ctx):
    return F.Facts(tool=tool, effects=(F.Effect('mcp.call', tool),), content_digests=(F.digest(args),),
                   action=f'call {tool}', recognized=False).with_unknown(f'no recognizer for {tool}')


def _entries(args):
    calls = args.get('calls')
    if not isinstance(calls, list):
        calls = [{'name': args.get('name'), 'arguments': args.get('arguments')}]
    entries = []
    for call in calls:
        if not isinstance(call, dict):
            entries.append((None, None))
            continue
        arguments = call.get('arguments')
        if isinstance(arguments, str):
            try:
                arguments = json.loads(arguments)
            except ValueError:
                arguments = None
        entries.append((call.get('name'), arguments if isinstance(arguments, dict) else None))
    return entries


def wrapped(tool, args, ctx):
    """``tool_call`` (parked MCP tools reach the hook still wrapped) and connector batches: every
    entry is judged as its own tool; an entry the gate cannot unwrap is unknown."""
    from . import recognize
    parts = []
    for name, arguments in _entries(args):
        if not name or arguments is None:
            parts.append(F.unrecognized(tool, 'wrapped call the gate cannot unwrap'))
            continue
        if name in ('tool_call', 'connectors__execute'):
            parts.append(F.unrecognized(tool, 'nested wrapper'))
            continue
        parts.append(recognize(name, arguments, ctx))
    if not parts:
        return F.unrecognized(tool, 'empty wrapper')
    combined = F.combine(tool, parts)
    combined.details['wrapped'] = [part.tool for part in parts]
    return combined


HANDLERS = {
    'execute_code': execute_code, 'memory': memory, 'skill_manage': skill_manage, 'cronjob_manage': cronjob_manage,
    'delegate_task': delegate_task, 'web_search': web.web_search, 'web_extract': web.web_extract,
    'vision_analyze': vision_analyze, 'tool_call': wrapped, 'connectors__execute': wrapped,
    'computer_use': browser, 'browser_cdp': browser, 'browser_exec': browser, 'browser_vault': browser,
    'browser_dialog': browser,
}
HANDLERS.update({name: simple(operation, '') for name, operation in READ_ONLY_TOOLS.items()})
HANDLERS.update({name: simple(operation, '') for name, operation in CONSEQUENTIAL_TOOLS.items()})


def by_prefix(tool):
    if tool.startswith('mcp__') or tool.startswith('mcp_'):
        return mcp
    if tool.startswith('kanban_'):
        return kanban
    if tool.startswith('browser_'):
        return browser
    return None
