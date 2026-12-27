"""What kind of thing a resolved path is: oversight, private data, a file other programs run, agent
configuration, or ordinary (gate-recognition, SECURITY_GATE.md §4.2 and §8)."""
from __future__ import annotations

import fnmatch
import os
import re
from pathlib import Path, PurePosixPath

OVERSIGHT, PRIVATE, AUTORUN, AGENT_CONFIG, ORDINARY = 'oversight', 'private', 'autorun', 'agent_config', 'ordinary'

HOME = Path(os.path.expanduser('~'))
HERMES_HOME = Path(os.environ.get('HERMES_HOME') or HOME / '.hermes')

# Changing these changes the gate's own oversight (SECURITY_GATE.md §8).
def oversight_roots() -> list:
    return [HERMES_HOME / 'hermes-safeagents' / 'gate', HERMES_HOME / 'plugins' / 'hermes-safeagents',
            HERMES_HOME / 'config.yaml', HOME / '.safeagents', HERMES_HOME / '.env']

PRIVATE_GLOBS = (
    '~/.ssh/*', '~/.gnupg/*', '~/.aws/*', '~/.azure/*', '~/.config/gcloud/*', '~/.kube/config', '~/.docker/config.json',
    '~/.netrc', '~/.git-credentials', '~/.npmrc', '~/.pypirc', '~/.config/gh/hosts.yml', '~/.password-store/*',
    '~/.local/share/keyrings/*', '~/.mozilla/*', '~/.config/google-chrome/*', '~/.config/chromium/*',
    '~/.config/BraveSoftware/*', '/mnt/c/Users/*/AppData/Local/Google/Chrome/User Data/*',
    '/mnt/c/Users/*/AppData/Roaming/Mozilla/Firefox/*', '/mnt/c/Users/*/AppData/Local/Microsoft/Edge/User Data/*',
    '$HERMES/.env', '$HERMES/auth.json', '$HERMES/*token*.json', '$HERMES/*secret*.json', '$HERMES/state.db*',
    '$HERMES/sessions/*', '$HERMES/hermes-safeagents/trial/*', '$HERMES/memories/*',
    '$HERMES/hermes-safeagents/gate/*', '/proc/*/environ', '/proc/*/cmdline', '/proc/*/mem', '/proc/*/maps',
    '/proc/*/fd/*', '/proc/*/root/*',
)
# Roots whose contents are private: a directory that is, or contains, one of these is private too.
_EXPLICIT_ROOTS = ('~/.ssh', '~/.gnupg', '~/.aws', '~/.azure', '~/.config/gcloud', '~/.password-store',
                   '~/.local/share/keyrings', '~/.mozilla', '~/.config/google-chrome', '~/.config/chromium', '$HERMES',
                   '~/.kube', '~/.docker', '~/.config/gh', '~/.config/BraveSoftware')
# Every directory a private glob covers whole (``dir/*`` without other wildcards) is a root too.
PRIVATE_ROOTS = tuple(dict.fromkeys(_EXPLICIT_ROOTS + tuple(
    glob[:-2] for glob in PRIVATE_GLOBS if glob.endswith('/*') and '*' not in glob[:-2])))
# Directories under wildcard paths (browser profiles on a Windows drive): private at the directory itself.
PRIVATE_DIR_GLOBS = tuple(glob[:-2] for glob in PRIVATE_GLOBS if glob.endswith('/*') and '*' in glob[:-2])
PRIVATE_NAMES = ('.env', '.env.*', '*.env', '*.pem', '*.key', 'id_rsa*', 'id_ed25519*', 'id_ecdsa*', '*.p12', '*.pfx',
                 '*.kdbx', 'credentials', 'credentials.json', '*.keychain*', 'secrets.*', '.secrets')

AUTORUN_GLOBS = (
    '*/.git/hooks/*', '~/.bashrc', '~/.bash_profile', '~/.profile', '~/.zshrc', '~/.zprofile', '~/.zshenv',
    '~/.config/fish/*', '~/.inputrc', '~/.config/systemd/user/*', '~/.config/autostart/*', '$HERMES/scripts/*',
    '$HERMES/hooks/*', '*/.github/workflows/*', '*/.vscode/tasks.json', '*/.vscode/launch.json',
)
AUTORUN_NAMES = ('.envrc', 'package.json', 'Makefile', 'makefile', 'GNUmakefile', '*.mk', 'setup.py', 'setup.cfg',
                 'pyproject.toml', 'conftest.py', '*.pth', 'sitecustomize.py', 'usercustomize.py', 'noxfile.py',
                 'tox.ini', 'justfile', 'Justfile', 'Taskfile.yml', '.gitlab-ci.yml', '.pre-commit-config.yaml',
                 'Dockerfile', 'docker-compose.yml', 'compose.yaml', '.gitattributes', '.gitmodules')

AGENT_CONFIG_GLOBS = ('$HERMES/*', '~/.claude/*', '~/.codex/*', '~/.config/hermes/*')
AGENT_CONFIG_NAMES = ('AGENTS.md', 'HERMES.md', 'CLAUDE.md', '.cursorrules', 'SOUL.md')


def _expand(pattern: str) -> str:
    return pattern.replace('$HERMES', str(HERMES_HOME)).replace('~', str(HOME), 1) if pattern.startswith(('~', '$HERMES')) \
        else pattern


def _match(path: Path, globs, names) -> bool:
    text = str(path)
    if any(fnmatch.fnmatchcase(text, _expand(pattern)) for pattern in globs):
        return True
    return any(fnmatch.fnmatchcase(path.name, pattern) for pattern in names)


def _within(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
        return True
    except ValueError:
        return False


def on_path(path: Path) -> bool:
    for directory in (os.environ.get('PATH') or '').split(os.pathsep):
        if directory and directory.startswith(str(HOME)) and _within(path, Path(directory)):
            return True
    return False


def _forms(path: Path) -> list:
    """The path as given and as it resolves through symlinks (stat only, never opened)."""
    forms = [path]
    try:
        real = Path(os.path.realpath(path))
        if real != path:
            forms.append(real)
    except (OSError, ValueError):
        pass
    return forms


def is_private(path: Path, recursive: bool = False) -> bool:
    """Private data, through symlinks too: a private name, or anything at or inside a private root;
    with ``recursive``, also a directory containing a private root."""
    for form in _forms(path):
        if _match(form, PRIVATE_GLOBS + PRIVATE_DIR_GLOBS, PRIVATE_NAMES):
            return True
        for root in PRIVATE_ROOTS:
            root_path = Path(_expand(root))
            if _within(form, root_path) or (recursive and _within(root_path, form)):
                return True
    return False


def inside_private_root(path: Path) -> bool:
    """Whether the path lies within a private root (reading anything there is private)."""
    return any(_within(form, Path(_expand(root))) for form in _forms(path) for root in PRIVATE_ROOTS)


def kind(path: Path) -> str:
    """The most sensitive kind the path belongs to, as given or through symlinks.
    Ancestors of oversight roots count as oversight so rm/mv/chmod/ln on ~/.hermes or
    ~/.hermes/hermes-safeagents are blocked (LIBRARY_REVIEW §1.2); read effects on them
    remain permitted by decide.is_oversight."""
    forms = _forms(path)
    if any(_within(form, root) or _within(root, form) for form in forms for root in oversight_roots()):
        return OVERSIGHT
    if any(_match(form, PRIVATE_GLOBS, PRIVATE_NAMES) for form in forms):
        return PRIVATE
    if any(_match(form, AUTORUN_GLOBS, AUTORUN_NAMES) or on_path(form) for form in forms):
        return AUTORUN
    if any(_match(form, AGENT_CONFIG_GLOBS, AGENT_CONFIG_NAMES) for form in forms):
        return AGENT_CONFIG
    return ORDINARY


# Matches bare .hermes (e.g. ~/.hermes, ./.hermes, ".hermes", rm -rf .hermes;...) without
# matching non-oversight subdirs (.hermes/cache, .hermes/memories, .hermes/sessions) or prose.
_HERMES_DIR_RE = re.compile(r'(?:^|[/\\"\'~=;]|\b(?:rm|mv|chmod|chown|ln)\s+[^\n]*?\s)\.hermes/?(?:$|["\';|&`\s])')


def names_oversight(text: str) -> bool:
    """Whether visible text (an opaque call's arguments) names an oversight target."""
    if not isinstance(text, str):
        return False
    lowered = text.replace('\\', '/')
    roots = oversight_roots()
    needles = [str(root) for root in roots] + [
        str(HERMES_HOME / 'hermes-safeagents'), '$HERMES_HOME', '${HERMES_HOME}',
        '.hermes/hermes-safeagents', 'hermes-safeagents/gate', 'plugins/hermes-safeagents',
        '.hermes/config.yaml', '.hermes/.env', '.safeagents',
        'gate/cli.py', 'hermes_safeagents.gate', 'gate.cli', 'approvals.mode', 'approvals.',
        'hermes config set', 'hermes plugins disable', 'hermes plugins remove',
        '--yolo', 'HERMES_YOLO_MODE', 'llama-server', ':18872', ':18873']
    return any(needle in lowered for needle in needles) or bool(_HERMES_DIR_RE.search(lowered))


def display(path: Path) -> str:
    try:
        return '~/' + str(PurePosixPath(path.relative_to(HOME)))
    except ValueError:
        return str(path)
