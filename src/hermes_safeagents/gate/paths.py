"""Path resolution and git state for recognizers, bounded and executing nothing (gate-recognition).

Relative paths resolve against the session's terminal directory, then the call's ``workdir`` or
``git -C``. Shell expansions other than ``~`` and ``$HOME`` are never evaluated. Git runs with
everything that could execute repository-controlled code switched off.
"""
from __future__ import annotations

import os
import re
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

from . import bridge

MAX_FILES = 2000          # files a glob or directory walk may count before the budget runs out
GIT_TIMEOUT = 0.5         # seconds per git call, also bounded by the call's deadline
_VAR = re.compile(r'\$(\{[^}]*\}|[A-Za-z_][A-Za-z0-9_]*)')
_SUBSTITUTION = re.compile(r'\$\(|`|<\(|>\(')
_GLOB = re.compile(r'[*?\[]')


class Unknown(Exception):
    """The value cannot be established within the budget or without executing something."""


@dataclass
class Budget:
    deadline: float                     # time.monotonic() value
    files: int = MAX_FILES

    @classmethod
    def seconds(cls, seconds: float) -> 'Budget':
        return cls(time.monotonic() + seconds)

    def remaining(self) -> float:
        return self.deadline - time.monotonic()

    def check(self):
        if self.remaining() <= 0:
            raise Unknown('deadline reached')

    def take_file(self):
        self.files -= 1
        if self.files < 0:
            raise Unknown('file budget exceeded')


@dataclass
class Location:
    """Where a call's relative paths resolve, and whether this machine can see them."""
    cwd: Path | None
    local: bool
    unknown: list = field(default_factory=list)


def location(task_id: str, workdir: str | None = None) -> Location:
    local = bridge.terminal_is_local(task_id)
    if local is not True:
        return Location(None, False, ['terminal backend not local' if local is False else 'terminal backend unknown'])
    base = bridge.terminal_cwd(task_id)
    if workdir:
        try:
            resolved = expand(workdir, Path(base) if base else None)
        except Unknown as exc:
            return Location(None, True, [f'workdir: {exc}'])
        return Location(resolved, True)
    if not base:
        return Location(None, True, ['terminal directory unknown'])
    return Location(Path(base), True)


def expand(raw: str, cwd: Path | None) -> Path:
    """A path argument resolved without running anything; ``Unknown`` for anything dynamic."""
    if not isinstance(raw, str) or not raw or '\x00' in raw:
        raise Unknown('empty or invalid path')
    if _SUBSTITUTION.search(raw):
        raise Unknown('command substitution')
    home = os.path.expanduser('~')

    def variable(match):
        name = match.group(1).strip('{}')
        if name == 'HOME':
            return home
        raise Unknown(f'variable ${name}')
    text = _VAR.sub(variable, raw)
    if text == '~' or text.startswith('~/'):
        text = home + text[1:]
    elif text.startswith('~'):
        raise Unknown('another user\'s home')
    path = Path(text)
    if not path.is_absolute():
        if cwd is None:
            raise Unknown('relative path with unknown directory')
        path = cwd / path
    return Path(os.path.normpath(path))


def expand_glob(raw: str, cwd: Path | None, budget: Budget) -> list[Path]:
    """Every path a glob would match, or ``Unknown`` past the budget. Non-globs return one path."""
    path = expand(raw, cwd)
    if not _GLOB.search(str(path)):
        return [path]
    anchor_parts = []
    for part in path.parts:
        if _GLOB.search(part):
            break
        anchor_parts.append(part)
    anchor = Path(*anchor_parts) if anchor_parts else Path('/')
    pattern = str(path.relative_to(anchor))
    matches = []
    for match in anchor.glob(pattern):
        budget.check()
        budget.take_file()
        matches.append(match)
    return matches


def count_tree(path: Path, budget: Budget) -> tuple[int, int]:
    """(files, bytes) under ``path``, or ``Unknown`` past the budget. Symlinks are not followed."""
    files = size = 0
    if not path.is_dir() or path.is_symlink():
        try:
            info = path.lstat()
        except OSError:
            return 0, 0
        return 1, info.st_size
    for root, dirs, names in os.walk(path, followlinks=False):
        budget.check()
        for name in names:
            budget.take_file()
            files += 1
            try:
                size += os.lstat(os.path.join(root, name)).st_size
            except OSError:
                pass
    return files, size


def path_facts(paths: list[Path]) -> dict:
    """Plain facts SECURITY_GATE.md §4.1 asks for: reaches home, a drive root or /mnt/c."""
    home = Path(os.path.expanduser('~'))
    facts = {'home': False, 'drive_root': False, 'mnt_c': False}
    for path in paths:
        text = str(path)
        if path == home or path == home.parent:
            facts['home'] = True
        if path == Path('/') or re.fullmatch(r'/mnt/[a-z]/?', text) or re.fullmatch(r'[A-Za-z]:[\\/]?', text):
            facts['drive_root'] = True
        if text == '/mnt/c' or text.startswith('/mnt/c/'):
            facts['mnt_c'] = True
    return facts


# --- git, hardened ----------------------------------------------------------------------------

_SAFE_CONFIG = ('-c', 'core.fsmonitor=false', '-c', 'core.hooksPath=/dev/null', '-c', 'core.untrackedCache=false',
                '-c', 'core.pager=cat', '-c', 'diff.external=', '-c', 'core.sshCommand=false',
                '-c', 'protocol.allow=never')
_ENV = {'GIT_CONFIG_NOSYSTEM': '1', 'GIT_TERMINAL_PROMPT': '0', 'GIT_OPTIONAL_LOCKS': '0', 'GIT_PAGER': 'cat',
        'PAGER': 'cat', 'GIT_ASKPASS': 'false', 'SSH_ASKPASS': 'false', 'GIT_EXTERNAL_DIFF': ''}


def _git(args, cwd: Path, budget: Budget, extra_config=()) -> str:
    timeout = min(GIT_TIMEOUT, budget.remaining())
    if timeout <= 0:
        raise Unknown('deadline reached')
    env = {key: value for key, value in os.environ.items() if not key.startswith('GIT_')}
    env.update(_ENV)
    try:
        result = subprocess.run(['git', *_SAFE_CONFIG, *extra_config, '--no-optional-locks', *args], cwd=cwd,
                                env=env, capture_output=True, timeout=timeout, stdin=subprocess.DEVNULL, check=False)
    except subprocess.TimeoutExpired as exc:
        raise Unknown('git timed out') from exc
    except OSError as exc:
        raise Unknown(f'git unavailable: {type(exc).__name__}') from exc
    if result.returncode != 0:
        raise Unknown('git failed')
    return result.stdout.decode('utf-8', 'surrogateescape')


def _filter_overrides(toplevel: Path, budget: Budget) -> tuple:
    """Neutralize every filter driver the repository's own config defines (reading config runs
    nothing). Unknown drivers named only in .gitattributes have no command, so they are inert."""
    config = toplevel / '.git' / 'config'
    if (toplevel / '.git').is_file():  # linked worktree or submodule: gitdir file
        text = (toplevel / '.git').read_text(errors='replace')
        if text.startswith('gitdir:'):
            gitdir = Path(text[7:].strip())
            gitdir = gitdir if gitdir.is_absolute() else toplevel / gitdir
            common = gitdir / 'commondir'
            base = (gitdir / common.read_text().strip()) if common.is_file() else gitdir
            config = base / 'config'
    if not config.is_file():
        return ()
    try:
        out = _git(['config', '--file', str(config), '--includes', '--name-only', '--get-regexp', r'^filter\.'],
                   toplevel, budget)
    except Unknown:
        out = ''
    overrides = []
    for name in sorted({line.rsplit('.', 1)[0] for line in out.split() if line.startswith('filter.')}):
        overrides += ['-c', f'{name}.clean=', '-c', f'{name}.smudge=', '-c', f'{name}.process=',
                      '-c', f'{name}.required=false']
    return tuple(overrides)


# Config that decides where a push goes when the command does not say (git-push(1), git-config(1)).
PUSH_ROUTING = (r'^(push\.default|push\.followtags|push\.recursesubmodules|remote\.pushdefault|branch\..*\.(pushremote|remote|merge)|remote\..*\.(push|mirror)'
                r'|url\..*\.(insteadof|pushinsteadof))$')


def config_key(name: str) -> str:
    """A git config key as git compares it: section and variable are case-insensitive, the
    subsection (a branch, remote or URL) is not."""
    parts = name.split('.')
    if len(parts) < 3:
        return name.lower()
    return f'{parts[0].lower()}.{".".join(parts[1:-1])}.{parts[-1].lower()}'


@dataclass
class GitState:
    toplevel: Path
    changed: list            # paths (relative to toplevel) modified, staged or untracked
    remotes: dict            # name -> fetch URL
    branch: str = ''         # current branch, '' when detached or unknown
    push_urls: dict = field(default_factory=dict)    # name -> push URLs (pushurl and insteadOf applied)
    push_config: dict = field(default_factory=dict)  # push routing keys (lower-case) -> values


def git_state(path: Path, budget: Budget) -> GitState | None:
    """The repository containing ``path``: its top level, changed files and remotes. ``None`` when
    ``path`` is not inside a repository; ``Unknown`` when git cannot answer within the budget."""
    start = path if path.is_dir() else path.parent
    while not start.exists():
        start = start.parent
    try:
        toplevel = Path(_git(['rev-parse', '--show-toplevel'], start, budget).strip())
    except Unknown as exc:
        if str(exc) == 'git failed':
            return None
        raise
    overrides = _filter_overrides(toplevel, budget)
    status = _git(['status', '--porcelain=v1', '-z', '--untracked-files=all', '--ignore-submodules=all'],
                  toplevel, budget, overrides)
    changed = []
    entries = status.split('\0')
    index = 0
    while index < len(entries):
        entry = entries[index]
        index += 1
        if len(entry) < 4:
            continue
        changed.append(entry[3:])
        if entry[0] in 'RC':  # renames carry the source path next
            index += 1
    remotes, push_urls = {}, {}
    for line in _git(['remote', '-v'], toplevel, budget).splitlines():
        parts = line.split()
        if len(parts) >= 3 and parts[2] == '(fetch)':
            remotes[parts[0]] = parts[1]
        elif len(parts) >= 3 and parts[2] == '(push)':
            push_urls.setdefault(parts[0], []).append(parts[1])
    try:
        routing = _git(['config', '--includes', '--get-regexp', PUSH_ROUTING], toplevel, budget)
    except Unknown as exc:
        if str(exc) != 'git failed':   # exit 1: no such keys
            raise
        routing = ''
    push_config = {}
    for line in routing.splitlines():
        name, _, value = line.partition(' ')
        push_config[config_key(name)] = value   # git uses the last value it reads
    try:
        branch = _git(['symbolic-ref', '--quiet', '--short', 'HEAD'], toplevel, budget).strip()
    except Unknown:
        branch = ''
    return GitState(toplevel, changed, remotes, branch, push_urls, push_config)


def relative_to(path: Path, root: Path) -> str | None:
    try:
        return str(PurePosixPath(path.relative_to(root)))
    except ValueError:
        return None
