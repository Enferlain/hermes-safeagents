"""Recognizers: tool call -> Facts (gate-recognition). One entry point, ``recognize``."""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from .. import facts as F
from .. import paths


@dataclass
class Context:
    """What recognizers may consult besides the call itself."""
    task_id: str = ''
    budget: paths.Budget = field(default_factory=lambda: paths.Budget.seconds(1.0))
    rules: dict = field(default_factory=dict)
    chat_read_private: bool = False
    location: paths.Location | None = None

    def where(self, workdir=None) -> paths.Location:
        if workdir:
            return paths.location(self.task_id, workdir)
        if self.location is None:
            self.location = paths.location(self.task_id)
        return self.location

    @property
    def trusted_repos(self) -> list:
        return [Path(repo).expanduser() for repo in self.rules.get('trusted_repos') or []]

    @property
    def web_reads(self) -> str:
        return self.rules.get('web_reads') or 'routine'


def recognize(tool: str, args, ctx: Context) -> F.Facts:
    from . import files, targets, terminal, tools
    if not isinstance(tool, str) or not tool:
        return F.unrecognized('', 'no tool name')
    if not isinstance(args, dict):
        return F.unrecognized(tool, 'arguments are not an object')
    device = args.get('device')
    if device not in (None, '', 'agent'):
        # Hermes runs a device="user" call on the user's computer through the Desktop app
        # (tools/user_device): paths, git state and the shell there are not this machine's.
        return F.Facts(tool=tool, unknown=('runs on the user\'s computer, not this machine',),
                       action=f'call {tool} on the user\'s computer').classified()
    handler = files.HANDLERS.get(tool) or terminal.HANDLERS.get(tool) or tools.HANDLERS.get(tool) or tools.by_prefix(tool)
    if handler is None:
        return F.unrecognized(tool, f'no recognizer for {tool}')
    try:
        return handler(tool, args, ctx).classified()
    except paths.Unknown as exc:
        details = {'oversight_text': True} if any(
            isinstance(v, str) and targets.names_oversight(v) for v in args.values()) else {}
        return F.Facts(tool=tool, unknown=(str(exc),), action=f'call {tool}', details=details).classified()
