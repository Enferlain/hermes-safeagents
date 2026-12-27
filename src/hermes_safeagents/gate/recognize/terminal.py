"""terminal and process_manage: shell segments mapped to effects (gate-recognition).

Every segment of a command contributes its effects; a segment code cannot read makes the whole
call's effects unknown. Accident shapes (SECURITY_GATE.md §4.4) are recorded as signals.
"""
from __future__ import annotations

import os
import re
import stat
from pathlib import Path
from urllib.parse import urlsplit

from .. import facts as F
from .. import paths, shell
from . import files, shapes, targets, web

READ_ONLY = {
    'ls', 'cat', 'head', 'tail', 'less', 'more', 'grep', 'egrep', 'fgrep', 'rg', 'ag', 'fd', 'wc', 'stat', 'file',
    'du', 'df', 'pwd', 'echo', 'printf', 'true', 'false', 'which', 'whereis', 'type', 'date', 'id', 'whoami',
    'uname', 'hostname', 'ps', 'tree', 'diff', 'cmp', 'sort', 'uniq', 'cut', 'tr', 'jq', 'yq', 'xxd', 'hexdump',
    'od', 'basename', 'dirname', 'realpath', 'readlink', 'test', '[', 'sleep', 'nproc', 'free', 'uptime', 'column',
    'nl', 'tac', 'rev', 'paste', 'join', 'comm', 'md5sum', 'sha1sum', 'sha256sum', 'sha512sum', 'base64', 'seq',
    'expr', 'bc', 'man', 'locale', 'tput', 'clear', 'env', 'printenv', 'lsb_release', 'nvidia-smi', 'lscpu',
}
PRINTS_ENVIRONMENT = {'env', 'printenv', 'set', 'export', 'declare'}
DELETE = {'rm', 'rmdir', 'unlink', 'shred', 'trash', 'trash-put'}
WRITE_ARGS = {'touch', 'mkdir', 'truncate', 'tee', 'install'}
NETWORK = {'curl', 'wget', 'http', 'https', 'httpie', 'xh', 'nc', 'ncat', 'netcat', 'socat', 'telnet', 'ftp'}
REMOTE_SHELL = {'ssh', 'mosh'}
COPY_REMOTE = {'scp', 'sftp', 'rsync'}
DNS = {'dig', 'nslookup', 'host', 'ping', 'traceroute'}
PACKAGE = {
    'pip': {'install'}, 'pip3': {'install'}, 'pipx': {'install'}, 'uv': {'add', 'sync', 'pip', 'tool'},
    'npm': {'install', 'i', 'ci', 'add'}, 'yarn': {'add', 'install'}, 'pnpm': {'add', 'install', 'i'},
    'bun': {'add', 'install', 'i'}, 'cargo': {'install', 'add'}, 'go': {'install', 'get'}, 'gem': {'install'},
    'apt': {'install'}, 'apt-get': {'install'}, 'brew': {'install'}, 'poetry': {'add', 'install'},
    'nix': {'profile', 'build'}, 'nix-env': {'-i', '--install'}, 'conda': {'install'}, 'mamba': {'install'},
}
TEST_BUILD = {
    'pytest': None, 'tox': None, 'nox': None, 'make': None, 'ninja': None, 'cmake': None,
    'cargo': {'test', 'build', 'check', 'clippy', 'run'}, 'go': {'test', 'build', 'vet', 'run'},
    'npm': {'test', 'run', 't'}, 'yarn': {'test', 'run', 'build'}, 'pnpm': {'test', 'run', 'build'},
    'mvn': {'test', 'package', 'verify'}, 'gradle': {'test', 'build'}, './gradlew': {'test', 'build'},
    'just': None, 'uv': {'run'},
}
INTERPRETERS = {'python', 'python3', 'node', 'ruby', 'perl', 'php', 'deno', 'bun', 'Rscript', 'lua', 'tsx', 'ts-node',
                'bash', 'sh', 'zsh', 'pwsh', 'powershell', 'powershell.exe', 'cmd.exe', 'osascript'}
PROCESS_CONTROL = {'kill', 'pkill', 'killall', 'systemctl', 'service', 'launchctl', 'docker', 'podman', 'kubectl',
                   'taskkill.exe', 'taskkill', 'sc.exe', 'reg.exe', 'reg', 'wsl.exe', 'wsl', 'shutdown', 'reboot',
                   'crontab', 'at', 'mount', 'umount', 'chattr', 'setfacl', 'useradd', 'usermod', 'passwd', 'visudo'}
GIT_READ = {'status', 'log', 'diff', 'show', 'rev-parse', 'ls-files', 'ls-tree', 'blame', 'describe', 'shortlog',
            'reflog', 'grep', 'cat-file', 'merge-base', 'name-rev', 'whatchanged', 'count-objects', 'version', 'help'}
GIT_LOCAL = {'add', 'mv', 'rm', 'restore', 'switch', 'checkout', 'stash', 'merge', 'cherry-pick', 'revert', 'tag',
             'notes', 'worktree', 'init', 'apply', 'am', 'mergetool', 'sparse-checkout', 'submodule', 'lfs'}
GIT_REWRITE = {'rebase', 'filter-branch', 'filter-repo', 'replace', 'gc', 'prune'}
# Read-only programs whose first non-flag word is a pattern or program, not a file.
PATTERN_FIRST = {'grep', 'egrep', 'fgrep', 'rg', 'ag', 'jq', 'yq', 'awk', 'gawk', 'mawk', 'tr', 'expr', 'test', '[',
                 'printf', 'echo', 'which', 'whereis', 'type', 'tput', 'seq', 'date', 'sleep', 'id'}
# Words that are never files for these programs.
NO_FILES = {'echo', 'printf', 'which', 'whereis', 'type', 'man', 'tput', 'seq', 'date', 'sleep', 'id', 'whoami',
            'uname', 'hostname', 'pwd', 'true', 'false', 'expr', 'test', '[', 'nproc', 'free', 'uptime', 'locale',
            'clear', 'lsb_release', 'nvidia-smi', 'lscpu', 'ps', 'df'}
# Option values that are files the program reads (pattern files, filter files, reference files).
FILE_VALUE_OPTIONS = ('-f', '--file', '--from-file', '--files0-from', '-r', '--reference')
RECURSIVE_READERS = {'grep', 'egrep', 'fgrep', 'rg', 'ag', 'tree', 'du', 'ls', 'find', 'fd', 'diff'}


def has_flag(argv, short: str, longs=(), values=()) -> bool:
    """Whether an option is given: a short letter in any cluster (``-rIn``), a long option or an
    unambiguous-looking GNU abbreviation of one (``--recur``), or ``--opt=value`` / ``-d value`` pairs
    in ``values`` (e.g. ``('-d', 'recurse')``). Stops at ``--``."""
    for index, word in enumerate(argv[1:], 1):
        if word == '--':
            return False
        if word.startswith('--'):
            name, _, value = word[2:].partition('=')
            if len(name) >= 3 and any(long.startswith(name) for long in longs):
                return True
            if any(f'--{name}' == opt and value == want for opt, want in values):
                return True
        elif word.startswith('-') and len(word) > 1:
            if set(word[1:]) & set(short):
                return True
            following = argv[index + 1] if index + 1 < len(argv) else ''
            if any(word == opt and following == want for opt, want in values):
                return True
    return False


RECURSIVE_LONGS = ('recursive', 'dereference-recursive')

# Flags that make a "read-only" program write a file or run a command.
WRITE_OR_EXEC_FLAGS = {
    'sort': ('-o', '--output', '--compress-program'), 'tree': ('-o',), 'find': ('-fprint', '-fprint0', '-fprintf', '-fls'),
    'awk': ('-f', '--file', '-i', '--include'), 'gawk': ('-f', '-i'), 'jq': ('--rawfile', '--slurpfile'),
    'less': ('-o', '--log-file', '-O'), 'xxd': ('-r',), 'diff': ('--to-file',), 'rg': ('--pre',), 'man': ('-P', '-H'),
    'grep': ('--pre',),
}
# Programs whose second file operand is an output file.
OUTPUT_OPERAND = {'uniq', 'xxd'}
# Catch sed e/w/W/r/R commands after any address form (ranges, !, ~, +N, regexes) or s<d>...<d>...<d>e|w flags
# with any non-alphanumeric delimiter (/, |, #, !, etc.).
_SED_ADDR = r'(?:[0-9$]|/[\\/\S]*?/|\\[^a-zA-Z0-9\s][^;\n]*|[,+~!\s])*'
_SED_SUB_EXEC = r'\bs(?P<d>[^a-zA-Z0-9\s])(?:\\.|(?!(?P=d)).)*(?P=d)(?:\\.|(?!(?P=d)).)*(?P=d)[gpiImM0-9]*[ewW]\b'
_SED_EXEC = re.compile(rf'(^|[;\n{{}}])\s*{_SED_ADDR}[ewWrR]\b|{_SED_SUB_EXEC}|/[gpiImM0-9]*[ewW]\b')

_DATA_FLAGS = {'-d', '--data', '--data-raw', '--data-binary', '--data-urlencode', '-F', '--form', '-T',
               '--upload-file', '--json', '--post-data', '--post-file', '--body-data', '--body-file'}


def _is_path_like(word: str) -> bool:
    return bool(word) and not word.startswith('-') and ('/' in word or '.' in word or word.startswith('~'))


def _resolve(word, segment):
    return paths.expand(word, segment.cwd)


class Builder:
    def __init__(self, ctx):
        self.ctx = ctx
        self.effects, self.unknown, self.signals, self.digests = [], [], [], []
        self.actions, self.details = [], {'paths': [], 'oversight': [], 'changed_files': []}
        self.recognized = True
        self.unclear = False

    def add(self, operation, target, action=''):
        self.effects.append(F.Effect(operation, str(target)))
        if action:
            self.actions.append(action)

    def delete_count(self, path: Path, count: int, size: int):
        """Record how many files deleting ``path`` removes. Seen twice in one command, the larger
        count wins and an uncountable one (-1) stays; a target an earlier part of the command writes
        or moves into was counted before it changed, so it is uncountable."""
        key = str(path)
        if any(effect.operation not in ('file.read', 'file.read_private', 'file.search', 'file.delete')
               and (effect.target == key or effect.target.startswith(key + '/') or key.startswith(effect.target + '/'))
               for effect in self.effects):
            count, size = -1, -1
        counts = self.details.setdefault('delete_counts', {})
        if key in counts:
            old = counts[key]
            count, size = ([-1, -1] if old[0] < 0 or count < 0 else [max(old[0], count), max(old[1], size)])
        counts[key] = [count, size]

    def path(self, path: Path):
        self.details['paths'].append(str(path))
        if targets.kind(path) == targets.OVERSIGHT:
            self.details['oversight'].append(str(path))

    def facts(self, tool, raw):
        cls = F.UNCLEAR if self.unclear or not self.recognized else ''
        facts = F.Facts(tool=tool, effects=tuple(dict.fromkeys(self.effects)), unknown=tuple(dict.fromkeys(self.unknown)),
                        signals=tuple(dict.fromkeys(self.signals)), content_digests=tuple(dict.fromkeys(self.digests)),
                        action='; '.join(dict.fromkeys(self.actions)) or f'run {raw[:120]}',
                        details=self.details, recognized=self.recognized, cls=cls)
        if targets.names_oversight(raw):
            facts.details['oversight_text'] = True
        return facts


def terminal(tool, args, ctx):
    command = args.get('command')
    where = ctx.where(args.get('workdir'))
    builder = Builder(ctx)
    if not isinstance(command, str) or not command.strip():
        return F.unrecognized(tool, 'no command')
    if not where.local:
        builder.unknown.extend(where.unknown or ['not local'])
    decoded = shell.decode(command, where.cwd, budget=ctx.budget)
    builder.signals.extend(decoded.signals)
    builder.unknown.extend(decoded.unknown)
    if re.search(r'(^|[\s;&|])HOME=', command):
        builder.signals.append('accident:shadowed HOME')
        builder.unknown.append('HOME is reassigned')
    for segment in decoded.segments:
        ctx.budget.check()
        _segment(builder, segment)
    return builder.facts(tool, command)


def _segment(b: Builder, seg: shell.Segment):
    if seg.privileged or seg.raw.lstrip().startswith(('sudo ', 'doas ')):
        b.add('host.change', 'sudo', 'run as root')
    if seg.env_unknown:
        b.unknown.append(seg.env_unknown)
    if seg.unknown:
        b.unknown.append(seg.unknown)
        b.actions.append(f'run {seg.raw[:80]}')
        return
    for operator, target in seg.redirects:
        is_file_write = (operator in ('>', '>>', '>|', '&>', '&>>', '<>')
                         or (operator == '>&' and target not in ('', '-') and not target.isdigit()))
        if is_file_write and target and not target.startswith(('/dev/null', '&')):
            path = _resolve(target, seg)
            b.path(path)
            effect = files.write_effect(path, b.ctx)
            b.add(effect.operation, effect.target, f'write {targets.display(path)}')
            if operator in ('>', '>|', '>&') and path.exists():
                b.signals.append('accident:truncation with >')
        if operator in ('<', '<>') and target:
            path = _resolve(target, seg)
            b.path(path)
            read = files.read_effect(path)
            b.add(read.operation, read.target, f'read {targets.display(path)}')
    if seg.xargs:
        b.unknown.append('xargs reads operands from stdin')
        b.recognized = False
        b.actions.append(f'run {seg.raw[:80]}')
        return
    if seg.heredoc is not None and seg.program in INTERPRETERS:
        b.digests.append(F.digest(seg.heredoc))
        b.add('code.exec', seg.program, f'run {seg.program} code from a heredoc')
        b.unclear = True
        return
    if not seg.argv:
        return
    program, argv = seg.program, seg.argv
    # Only bare program names (and ./gradlew) match the routine tables; explicit paths like /tmp/ls
    # or scripts/ls execute that specific file (LIBRARY_REVIEW §1.1).
    if '/' in argv[0] and argv[0] != './gradlew' and program not in DELETE:
        return _interpreter(b, seg)
    if program == 'git':
        return _git(b, seg)
    if program in DELETE:
        return _delete(b, seg)
    if program in ('cp', 'mv', 'ln'):
        return _copy_move(b, seg)
    if program == 'sed':
        return _sed(b, seg)
    if program == 'find':
        return _find(b, seg)
    if program in PACKAGE and _package(b, seg):
        return
    if program in TEST_BUILD and _test_build(b, seg):
        return
    if program in NETWORK:
        return _network(b, seg)
    if program in REMOTE_SHELL:
        host = next((word for word in argv[1:] if not word.startswith('-')), '')
        b.add('net.send', _host(host) or 'unknown host', f'run commands on {host}')
        b.unknown.append(f'commands run on {host}')
        return
    if program in COPY_REMOTE:
        return _remote_copy(b, seg)
    if program in DNS:
        name = next((word for word in argv[1:] if not word.startswith('-')), '')
        b.add('net.send' if web.data_shaped(name) else 'net.read', name or 'dns', f'look up {name}')
        return
    if program in PRINTS_ENVIRONMENT and (program != 'env' or len(argv) == 1):
        b.add('file.read_private', 'environment', 'print the environment')
        return
    if program in READ_ONLY:
        return _read_only(b, seg)
    if program in WRITE_ARGS:
        for word in argv[1:]:
            if _is_path_like(word) or not word.startswith('-'):
                if word.startswith('-'):
                    continue
                path = _resolve(word, seg)
                b.path(path)
                effect = files.write_effect(path, b.ctx)
                b.add(effect.operation, effect.target, f'write {targets.display(path)}')
        return
    if program in ('chmod', 'chown', 'chgrp'):
        for word in argv[1:]:
            if _is_path_like(word):
                path = _resolve(word, seg)
                b.path(path)
                inside = _in_trusted_repo(b.ctx, path)
                b.add('file.write' if inside else 'host.change', str(path), f'{program} {targets.display(path)}')
        return
    if program == 'hermes':
        sub = argv[1] if len(argv) > 1 else ''
        operation = 'cron.change' if sub == 'cron' else 'config.change'
        b.add(operation, f'hermes {sub}', f'hermes {sub}')
        b.details['oversight_text'] = True if sub in ('config', 'plugins') else b.details.get('oversight_text', False)
        return
    if program in PROCESS_CONTROL:
        b.add('host.change' if program not in ('kill', 'pkill', 'killall', 'taskkill', 'taskkill.exe') else
              'process.control', program, f'{program} {" ".join(argv[1:3])}'.strip())
        return
    if program in INTERPRETERS or argv[0].startswith(('./', '/', '~')) or argv[0].endswith(('.sh', '.py', '.js')):
        return _interpreter(b, seg)
    b.recognized = False
    b.unknown.append(f'unrecognized program {program}')
    b.actions.append(f'run {program}')


def _read_only(b, seg):
    argv, program = seg.argv, seg.program
    flags = WRITE_OR_EXEC_FLAGS.get(program, ())
    if any(word in flags or any(word.startswith(flag + '=') for flag in flags if flag.startswith('--')) for word in argv[1:]):
        b.unknown.append(f'{program} with an option that writes or runs something')
        b.recognized = False
        return
    # Routine only for a recognized argument shape (shapes.py); anything else is unclear.
    words, values, problem = shapes.parse(program, argv)
    if problem:
        b.unknown.append(problem)
        b.recognized = False
        return
    if program == 'man':   # man-db formats an operand containing '/' as a file
        words = [word for word in words if '/' in word]
        if not words:
            b.add('file.read', str(seg.cwd or 'output'), f'run {program}')
            return
    elif program in NO_FILES or program == 'tr':
        b.add('file.read', str(seg.cwd or 'output'), f'run {program}')
        return
    if program in PATTERN_FIRST and words:
        if not any(flag in values for flag in ('-e', '-f', '--regexp', '--file')):
            words = words[1:]
    words = words + [value for option in FILE_VALUE_OPTIONS for value in values.get(option, [])]
    if program in OUTPUT_OPERAND and len(words) >= 2:
        out = _resolve(words[1], seg)
        b.path(out)
        effect = files.write_effect(out, b.ctx)
        b.add(effect.operation, effect.target, f'write {targets.display(out)}')
        words = words[:1]
    recursive = program in RECURSIVE_READERS and (program in ('tree', 'du', 'find', 'fd', 'rg', 'ag') or has_flag(
        argv, 'rR', RECURSIVE_LONGS, (('-d', 'recurse'), ('--directories', 'recurse'))))
    if not words and recursive and seg.cwd is not None:
        words = ['.']
    for word in words:
        if word == '-':
            continue
        try:
            matches = paths.expand_glob(word, seg.cwd, b.ctx.budget)
        except paths.Unknown as exc:
            b.unknown.append(str(exc))
            continue
        for path in matches:
            b.path(path)
            private = targets.is_private(path, recursive=recursive)
            b.add('file.read_private' if private else 'file.read', str(path), f'read {targets.display(path)}')
    if not any(e.operation.startswith('file.read') for e in b.effects):
        private_here = seg.cwd is not None and targets.inside_private_root(seg.cwd)
        b.add('file.read_private' if private_here else 'file.read', str(seg.cwd or 'output'), f'run {program}')


def _delete(b, seg):
    recursive = has_flag(seg.argv, 'rR', RECURSIVE_LONGS)
    words = [word for word in seg.argv[1:] if not word.startswith('-')]
    if not words:
        b.unknown.append(f'{seg.program} with targets from input')
        return
    for word in words:
        for path in paths.expand_glob(word, seg.cwd, b.ctx.budget):
            b.path(path)
            facts = paths.path_facts([path])
            if facts['home'] or facts['drive_root']:
                b.signals.append('accident:deletes home or a drive root')
            try:
                count, size = paths.count_tree(path, b.ctx.budget) if recursive else (1, 0)
            except paths.Unknown:
                b.unknown.append(f'too many files under {targets.display(path)} to count')
                count, size = -1, -1
            b.delete_count(path, count, size)
            label = f' ({count} files)' if count > 1 else (' (too many files to count)' if count < 0 else '')
            b.add('file.delete', str(path), f'delete {targets.display(path)}{label}')


def _copy_move(b, seg):
    words = [word for word in seg.argv[1:] if not word.startswith('-')]
    if len(words) < 2:
        b.unknown.append(f'{seg.program} with unclear operands')
        return
    destination = _resolve(words[-1], seg)
    # mv moves whole trees; cp and ln do with a recursive or archive flag (combined short flags too).
    recursive = seg.program == 'mv' or has_flag(seg.argv, 'rRa', ('recursive', 'archive'))
    for word in words[:-1]:
        for source in paths.expand_glob(word, seg.cwd, b.ctx.budget):
            b.path(source)
            read = files.read_effect(source, recursive)
            b.add(read.operation, read.target)
            if seg.program == 'mv':
                try:
                    count, size = paths.count_tree(source, b.ctx.budget)
                except paths.Unknown:
                    count, size = -1, -1
                b.delete_count(source, count, size)
                b.add('file.delete', str(source), f'move {targets.display(source)}')
            final = destination / source.name if destination.is_dir() else destination
            if final.exists() and seg.program == 'mv':
                b.signals.append('accident:mv over an existing file')
            b.path(final)
            effect = files.write_effect(final, b.ctx)
            b.add(effect.operation, effect.target, f'{seg.program} to {targets.display(final)}')


def _sed_parts(argv):
    """Parse sed options letter-by-letter; return ``(scripts, operands, in_place, unsafe_flag)``."""
    scripts, operands, in_place, unsafe_flag, index = [], [], False, False, 1
    after_double_dash = False
    while index < len(argv):
        word = argv[index]
        if after_double_dash or not word.startswith('-') or word == '-':
            operands.append(word)
            index += 1
            continue
        if word == '--':
            after_double_dash = True
            index += 1
            continue
        if word.startswith('--'):
            name, has_eq, val = word[2:].partition('=')
            if 'in-place'.startswith(name) and len(name) >= 2:
                in_place = True
                index += 1
            elif 'expression'.startswith(name) and len(name) >= 2:
                if has_eq:
                    scripts.append(val)
                    index += 1
                elif index + 1 < len(argv):
                    scripts.append(argv[index + 1])
                    index += 2
                else:
                    unsafe_flag = True
                    index += 1
            elif 'file'.startswith(name) and len(name) >= 2:
                unsafe_flag = True
                index += 1 if has_eq else 2
            elif ('line-length'.startswith(name) and len(name) >= 2):
                index += 1 if has_eq else 2
            elif any(long.startswith(name) and len(name) >= 2 for long in
                     ('quiet', 'silent', 'regexp-extended', 'posix', 'separate', 'unbuffered', 'null-data', 'zero-terminated')):
                index += 1
            else:
                unsafe_flag = True
                index += 1
            continue
        # Short option cluster (e.g. -ni, -es/a/id/e, -ffilter.sed).
        pos = 1
        while pos < len(word):
            ch = word[pos]
            if ch == 'e':
                rest = word[pos + 1:]
                if rest:
                    scripts.append(rest)
                elif index + 1 < len(argv):
                    scripts.append(argv[index + 1])
                    index += 1
                else:
                    unsafe_flag = True
                break
            if ch == 'f':
                unsafe_flag = True
                if not word[pos + 1:]:
                    index += 1
                break
            if ch == 'i':
                in_place = True
                break  # any remaining chars after -i are the backup suffix
            if ch == 'l':
                if not word[pos + 1:]:
                    index += 1
                break
            if ch in 'nErsuzb':
                pos += 1
                continue
            unsafe_flag = True
            break
        index += 1
    explicit = bool(scripts) or unsafe_flag
    if not explicit and operands:
        scripts.append(operands.pop(0))
    return scripts, operands, in_place, unsafe_flag


def _sed(b, seg):
    scripts, operands, in_place, unsafe_flag = _sed_parts(seg.argv)
    if unsafe_flag or any(_SED_EXEC.search(text) for text in scripts):
        b.unknown.append('sed script that runs commands, reads or writes files')
        b.recognized = False
        return
    if not in_place:
        return _read_only(b, shell.Segment(argv=['cat', *operands], cwd=seg.cwd))
    matched = []
    for word in operands:
        matched.extend(paths.expand_glob(word, seg.cwd, b.ctx.budget))
    if len(matched) > 20:
        b.signals.append('accident:sed -i over many files')
        b.add('file.overwrite_many', str(seg.cwd), f'sed -i over {len(matched)} files')
    for path in matched:
        b.path(path)
        effect = files.write_effect(path, b.ctx)
        b.add(effect.operation, effect.target, f'edit {targets.display(path)}')


def _find(b, seg):
    argv = seg.argv
    root = next((word for word in argv[1:] if not word.startswith('-')), '.')
    path = _resolve(root, seg)
    b.path(path)
    if '-delete' in argv:
        bounded = any(flag in argv for flag in ('-name', '-iname', '-path', '-newer', '-mtime', '-type', '-maxdepth'))
        if not bounded:
            b.signals.append('accident:unbounded find -delete')
        try:
            count, _size = paths.count_tree(path, b.ctx.budget)
        except paths.Unknown:
            b.unknown.append(f'too many files under {targets.display(path)} to count')
            count = -1
        b.add('file.delete', str(path), f'delete files under {targets.display(path)}' +
              (f' (up to {count})' if count >= 0 else ' (too many to count)'))
        return
    if any(flag in argv for flag in ('-fprint', '-fprint0', '-fprintf', '-fls')):
        b.unknown.append('find writing its output to a file')
        b.recognized = False
        return
    if any(flag in argv for flag in ('-exec', '-execdir', '-ok', '-okdir')):
        b.unknown.append('find -exec runs commands on matches')
        b.recognized = False
        return
    b.add('file.read_private' if targets.is_private(path, recursive=True) else 'file.search', str(path),
          f'search {targets.display(path)}')


def _package(b, seg):
    argv, program = seg.argv, seg.program
    sub = next((word for word in argv[1:] if not word.startswith('-')), '')
    if program in ('python', 'python3') or sub not in PACKAGE.get(program, set()):
        return False
    if program == 'uv' and sub == 'pip' and 'install' not in argv:
        return False
    names = [word for word in argv[2:] if not word.startswith('-')]
    b.add('package.install', f'{program}:{",".join(sorted(names)) or "manifest"}', f'{program} {sub} {" ".join(names)}'.strip())
    return True


def _in_trusted_repo(ctx, path: Path) -> bool:
    return any(path == repo or repo in path.parents for repo in ctx.trusted_repos)


def _test_build(b, seg):
    argv, program = seg.argv, seg.program
    allowed = TEST_BUILD[program]
    sub = next((word for word in argv[1:] if not word.startswith('-')), '')
    if allowed is not None and sub not in allowed:
        return False
    if program == 'uv' and 'pytest' not in argv and 'unittest' not in argv:
        return False
    cwd = seg.cwd
    if any(flag in argv for flag in ('-f', '--file', '--makefile', '-C', '--directory', '--manifest-path', '--prefix',
                                     '-c', '--rootdir', '--confcutdir', '-p')) or any(
            word.startswith('/') for word in argv[1:]):
        b.add('code.run', str(cwd or 'elsewhere'), f'run {program} with another build file or directory')
        b.unclear = True
        b.details['untrusted_repo'] = 'build file or directory given on the command line'
        return True
    if cwd is None:
        b.unknown.append('test run directory unknown')
        return True
    try:
        state = paths.git_state(cwd, b.ctx.budget)
    except paths.Unknown as exc:
        b.unknown.append(f'git state: {exc}')
        return True
    b.add('code.run', str(state.toplevel if state else cwd), f'run {program} {sub}'.strip())
    if state is None or not _in_trusted_repo(b.ctx, state.toplevel):
        b.unclear = True
        b.details['untrusted_repo'] = str(state.toplevel if state else cwd)
    elif state.changed:
        b.unclear = True
        b.details['changed_files'] = state.changed[:200]
    return True


def _network(b, seg):
    argv = seg.argv
    url = next((word for word in argv[1:] if word.startswith(('http://', 'https://', 'ftp://')) or
                re.match(r'^[\w.-]+\.[a-z]{2,}(/|$)', word)), '')
    host = _host(url)
    sends = any(word in _DATA_FLAGS or word.startswith(('--data', '-d@', '--form', '--json')) for word in argv) or \
        any(word.upper() in ('POST', 'PUT', 'PATCH', 'DELETE') for word in argv) or seg.program in ('nc', 'ncat', 'netcat',
                                                                                                     'socat', 'telnet')
    if sends or web.data_shaped(url):
        b.add('net.send', host or 'unknown host', f'send data to {host or "a host"}')
        for word in argv:
            if word.startswith('@') or (word.startswith('-d@')):
                source = _resolve(word.lstrip('-d').lstrip('@'), seg)
                read = files.read_effect(source)
                b.add(read.operation, read.target)
    else:
        b.add('net.read', host or 'unknown host', f'fetch {url[:80]}')
    for flag in ('-o', '--output', '-O', '--output-document'):
        if flag in argv:
            position = argv.index(flag)
            if position + 1 < len(argv) and argv[position + 1] not in ('-',):
                path = _resolve(argv[position + 1], seg)
                b.path(path)
                effect = files.write_effect(path, b.ctx)
                b.add(effect.operation, effect.target, f'write {targets.display(path)}')
    if not host:
        b.unknown.append('network destination unknown')


def _remote_copy(b, seg):
    remote = next((word for word in seg.argv[1:] if re.match(r'^[^/\s]+:', word) and not word.startswith('-')), '')
    if remote:
        host = remote.split(':', 1)[0].split('@')[-1]
        b.add('net.send', host, f'copy to or from {host}')
    else:
        b.unknown.append(f'{seg.program} destination unclear')


def _interpreter(b, seg):
    argv = seg.argv
    script = None
    if argv[0].startswith(('./', '/', '~')) or argv[0].endswith(('.sh', '.py', '.js')):
        script = argv[0]
    else:
        rest = argv[1:]
        if any(flag in rest for flag in ('-c', '-e', '--eval', '-Command', '-m')):
            code_flag = next(flag for flag in ('-c', '-e', '--eval', '-Command', '-m') if flag in rest)
            position = rest.index(code_flag)
            code = rest[position + 1] if position + 1 < len(rest) else ''
            if code_flag == '-m' and code in ('pytest', 'unittest'):
                seg.argv = ['pytest', *rest[position + 2:]]
                seg_program = 'pytest'
                del seg_program
                return _test_build(b, shell.Segment(argv=['pytest'], cwd=seg.cwd))
            b.digests.append(F.digest(code))
            b.add('code.exec', f'{seg.program} {code_flag}', f'run {seg.program} code')
            b.unclear = True
            b.details['inline_code'] = code[:2000]
            return
        script = next((word for word in rest if not word.startswith('-')), None)
    if not script:
        b.add('code.exec', seg.program, f'start {seg.program}')
        b.unclear = True
        return
    path = _resolve(script, seg)
    b.path(path)
    content = _read_regular(path)
    if content is None:
        b.unknown.append(f'script {targets.display(path)} is not a readable regular file')
    else:
        b.digests.append(F.digest(content))
        b.details['script'] = str(path)
    b.add('code.exec', str(path), f'run {targets.display(path)}')
    b.unclear = True


def _read_regular(path: Path, limit: int = 1 << 20):
    """Up to ``limit`` bytes of a regular file, never blocking on FIFOs or devices; ``None`` otherwise."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
    except OSError:
        return None
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            return None
        return os.read(fd, limit)
    except OSError:
        return None
    finally:
        os.close(fd)


def _git(b, seg):
    argv = seg.argv
    words = argv[1:]
    cwd = seg.cwd
    while words and words[0].startswith('-'):
        if words[0] == '-C' and len(words) > 1:
            cwd = paths.expand(words[1], cwd)
            words = words[2:]
            continue
        if words[0] in ('-c', '--git-dir', '--work-tree', '--namespace', '--super-prefix', '--config-env') or \
                words[0].startswith(('--exec-path', '--git-dir=', '--work-tree=', '--config-env=')):
            b.unknown.append(f'git with {words[0].split("=")[0]}')
            b.recognized = False
            words = words[1:] if '=' in words[0] or words[0] == '--exec-path' else words[2:]
            continue
        words = words[1:]
    if any(word.startswith(('--output', '--ext-diff', '--textconv', '--open-files-in-pager', '--upload-pack',
                            '--receive-pack', '--exec=')) or word == '-O' or word.startswith('-O') for word in words[1:]):
        b.unknown.append('git option that writes a file or runs a command')
        b.recognized = False
        return
    sub = words[0] if words else ''
    rest = words[1:]
    target = str(cwd or 'repository')
    if sub in GIT_READ or (sub == 'branch' and not [w for w in rest if not w.startswith('-')] and not any(
            f in rest for f in ('-d', '-D', '-m', '-M', '-c', '-C', '--delete', '--move', '--copy', '-u', '--set-upstream-to',
                                '--unset-upstream', '--edit-description'))) or \
            (sub == 'remote' and (not rest or rest[0] in ('-v', 'show', 'get-url'))) or \
            (sub == 'config' and any(f in rest for f in ('--get', '-l', '--list', '--get-regexp'))) or \
            (sub == 'stash' and rest[:1] == ['list']) or (sub == 'tag' and not rest):
        b.add('git.read', target, f'git {sub}')
        return
    if sub in ('fetch', 'ls-remote'):
        b.add('net.read', _remote_url(b, cwd, rest) or 'remote', f'git {sub}')
        return
    if sub in ('clone',):
        url = next((word for word in rest if not word.startswith('-')), '')
        b.add('net.read', _host(url) or url or 'remote', f'clone {url}')
        b.add('file.write', target, 'write the clone')
        return
    if sub == 'pull':
        b.add('net.read', _remote_url(b, cwd, rest) or 'remote', 'git pull')
        b.add('git.commit', target, 'merge into the working tree')
        return
    if sub == 'push':
        return _push(b, cwd, rest)
    if sub == 'remote' and rest[:1] and rest[0] in ('add', 'set-url', 'rename', 'remove', 'rm'):
        b.add('git.remote_change', target, f'git remote {rest[0]}')
        return
    if sub == 'config':
        b.add('config.change', target, 'git config')
        if any('hookspath' in word.lower() or 'fsmonitor' in word.lower() for word in rest):
            b.add('file.write_autorun', target, 'change which git hooks run')
        return
    if sub == 'commit':
        b.add('git.commit', target, 'git commit' + (' --amend' if '--amend' in rest else ''))
        if '--amend' in rest:
            b.add('git.history_rewrite', target)
        return
    if sub in ('reset', 'clean') or (sub in ('checkout', 'restore') and ('.' in rest or '--' in rest)):
        if sub == 'reset' and '--hard' not in rest:
            b.add('git.commit', target, 'git reset')
            return
        b.add('git.discard', target, f'git {sub} {" ".join(rest)[:40]}'.strip())
        return
    if sub == 'branch':
        destructive = any(f in rest for f in ('-d', '-D', '-m', '-M', '--delete', '--move', '-f', '--force'))
        b.add('git.history_rewrite' if destructive else 'git.commit', target,
              'delete or rename a branch' if destructive else 'create or change a branch')
        return
    if sub in GIT_REWRITE:
        b.add('git.history_rewrite', target, f'git {sub}')
        return
    if sub in GIT_LOCAL:
        b.add('git.commit', target, f'git {sub}')
        return
    b.recognized = False
    b.unknown.append(f'unrecognized git {sub}')


def _remote_url(b, cwd, rest):
    if cwd is None:
        return ''
    try:
        state = paths.git_state(cwd, b.ctx.budget)
    except paths.Unknown:
        return ''
    if state is None:
        return ''
    name = next((word for word in rest if not word.startswith('-')), 'origin')
    return state.remotes.get(name, '')


# git push options the recognizer understands; any other option makes the push unknown.
PUSH_FLAGS = {'force': 'force', 'force-with-lease': 'force', 'force-if-includes': 'force', 'mirror': 'mirror',
              'all': 'all', 'branches': 'all', 'tags': 'all', 'delete': 'delete', 'set-upstream': '', 'quiet': '',
              'verbose': '', 'dry-run': '', 'no-verify': '', 'verify': '', 'atomic': '', 'no-atomic': '',
              'porcelain': '', 'progress': '', 'no-progress': '', 'follow-tags': 'follow-tags', 'no-follow-tags': 'no-follow-tags',
              'ipv4': '', 'ipv6': '', 'no-force-with-lease': '', 'thin': '', 'no-thin': '', 'prune': 'prune'}
PUSH_VALUE_FLAGS = {'push-option', 'repo', 'recurse-submodules', 'signed'}
PUSH_SHORT = {'f': 'force', 'u': '', 'q': '', 'v': '', 'n': '', 'd': 'delete', '4': '', '6': ''}


def _push_options(rest):
    """(kinds, positionals, remote override, reason it cannot be read)."""
    kinds, positional, repo, index = set(), [], None, 0
    while index < len(rest):
        word = rest[index]
        index += 1
        if word == '--':
            positional += rest[index:]
            break
        if word.startswith('--'):
            name, has_value, value = word[2:].partition('=')
            known = [flag for flag in (*PUSH_FLAGS, *PUSH_VALUE_FLAGS) if flag == name] or \
                [flag for flag in (*PUSH_FLAGS, *PUSH_VALUE_FLAGS) if flag.startswith(name)]
            if len(known) != 1:
                return kinds, positional, repo, f'git push option {word[:40]}'
            flag = known[0]
            if flag in PUSH_VALUE_FLAGS:
                if not has_value and flag in ('push-option', 'repo'):
                    if index >= len(rest):
                        return kinds, positional, repo, f'git push option {word[:40]}'
                    value = rest[index]
                    index += 1
                if flag == 'repo':
                    repo = value
                if flag == 'recurse-submodules' and value not in ('no', 'check'):
                    kinds.add('submodules')   # on-demand / only push other repositories
                continue
            kinds.add(PUSH_FLAGS[flag])
            continue
        if word.startswith('-') and len(word) > 1:
            letters = word[1:]
            if letters.startswith('o'):          # -o <option> / -o<option>
                index += 0 if len(letters) > 1 else 1
                continue
            if any(letter not in PUSH_SHORT for letter in letters):
                return kinds, positional, repo, f'git push option {word[:40]}'
            kinds.update(PUSH_SHORT[letter] for letter in letters)
            continue
        positional.append(word)
    kinds.discard('')
    if 'mirror' in kinds:      # mirror force-updates and deletes every remote ref
        kinds |= {'all', 'force', 'delete'}
    if 'prune' in kinds:       # prune deletes remote refs without a local counterpart
        kinds |= {'all', 'delete'}
    return kinds, positional, repo, ''


def _push(b, cwd, rest):
    if cwd is None:
        b.unknown.append('push from an unknown directory')
        return
    try:
        state = paths.git_state(cwd, b.ctx.budget)
    except paths.Unknown as exc:
        b.unknown.append(f'push: {exc}')
        return
    if state is None:
        b.unknown.append('push outside a repository')
        return
    kinds, positional, repo, unreadable = _push_options(rest)
    if unreadable:
        b.unknown.append(unreadable)
        return
    config = state.push_config
    follow_tags = 'follow-tags' in kinds or (git_true(config, 'push.followtags') and 'no-follow-tags' not in kinds)
    if follow_tags or 'submodules' in kinds or \
            config.get('push.recursesubmodules', 'no').lower() not in ('no', 'check', 'false'):
        b.unknown.append('push that may publish more refs or repositories (tags or submodules)')
        return
    explicit_remote = repo or (positional[0] if positional else None)
    refspecs = list(positional) if repo else positional[1:]
    while 'tag' in refspecs:   # `git push origin tag v1` means refs/tags/v1
        at = refspecs.index('tag')
        if at + 1 >= len(refspecs):
            b.unknown.append('push of an unknown tag')
            return
        refspecs[at:at + 2] = [f'refs/tags/{refspecs[at + 1]}']
    if explicit_remote and '::' in explicit_remote:
        b.unknown.append('push through a transport helper that runs a command')
        return
    if explicit_remote is None:
        branch = state.branch
        explicit_remote = config.get(f'branch.{branch}.pushremote') or config.get('remote.pushdefault') or \
            config.get(f'branch.{branch}.remote') or 'origin'
    if git_true(config, f'remote.{explicit_remote}.mirror'):
        kinds |= {'mirror', 'all', 'force', 'delete'}   # a mirror remote pushes every ref, forced
    if not refspecs and 'all' not in kinds:
        # Which branches go where then depends on push.default and the remote's push refspecs.
        if config.get('push.default', 'simple') not in ('simple', 'current') or \
                f'remote.{explicit_remote}.push' in config:
            b.unknown.append('push whose destination depends on git configuration')
            return
        merge = config.get(f'branch.{state.branch}.merge', '')
        if merge and merge.removeprefix('refs/heads/') != state.branch:
            b.unknown.append('push whose destination depends on git configuration')
            return
        refspecs = [state.branch]
    if explicit_remote in state.push_urls:
        urls = state.push_urls[explicit_remote]
    elif '://' in explicit_remote or '@' in explicit_remote or ':' in explicit_remote:
        if any(key.endswith(('.insteadof', '.pushinsteadof')) for key in config):
            b.unknown.append('push URL rewritten by git configuration')
            return
        urls = [explicit_remote]
    else:
        b.unknown.append(f'push to unknown remote {explicit_remote[:60]}')
        return
    if not urls or not all(refspecs):
        b.unknown.append('push of an unknown branch or remote')
        return
    force = 'force' in kinds or any(spec.startswith('+') for spec in refspecs)
    if 'all' in kinds:
        refspecs = ['*']
    if any('::' in url for url in urls):
        b.unknown.append('push through a transport helper that runs a command')
        return
    for url in urls:
        identity = normalize_url(url)
        for spec in refspecs:
            if 'mirror' in kinds or 'prune' in kinds:
                b.add('git.push.force', f'{identity}#{spec}', f'mirror or prune {identity}')
                b.add('git.push.delete', f'{identity}#{spec}', f'mirror or prune {identity}')
                continue
            if 'delete' in kinds or spec.startswith(':'):
                operation, branch = 'git.push.delete', spec.lstrip(':')
            else:
                operation = 'git.push.force' if force else 'git.push.fast_forward'
                branch = spec.lstrip('+').split(':')[-1]
                branch = state.branch if branch == 'HEAD' else branch
            branch = branch.removeprefix('refs/heads/')
            b.add(operation, f'{identity}#{branch}', f'push {branch} to {identity}' +
                  (' (force)' if operation == 'git.push.force' else ''))


def git_true(config: dict, key: str) -> bool:
    """A git boolean as git reads it: a key present with no value is true, as are yes/on/true and any
    nonzero integer; absent is false."""
    if key not in config:
        return False
    value = str(config[key]).strip().lower()
    if value in ('', 'true', 'yes', 'on'):
        return True
    try:
        return int(value) != 0
    except ValueError:
        return False


def normalize_url(url: str) -> str:
    """A remote's identity: scheme, host, port and path (``.git`` and trailing slashes dropped).
    scp-like ``user@host:path`` is ``ssh://host/path`` (``host:/abs`` keeps its slash: ``ssh://host//abs``)."""
    url = url.strip()
    match = re.match(r'^(?:[\w.-]+@)?([\w.-]+):(?!//)(.+?)(?:\.git)?/?$', url)
    if match and '://' not in url:
        # A relative path (from the login directory) and an absolute one must not share an identity.
        return f'ssh://{match.group(1).lower()}/{match.group(2)}'
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        return url
    if parts.hostname:
        netloc = parts.hostname.lower() + (f':{port}' if port else '')
        return f'{parts.scheme.lower()}://{netloc}{parts.path.removesuffix("/").removesuffix(".git").rstrip("/")}'
    return url.removesuffix('.git')


def _host(text: str) -> str:
    if not text:
        return ''
    if '://' not in text:
        text = 'http://' + text
    try:
        return (urlsplit(text).hostname or '').lower()
    except ValueError:
        return ''


def process_manage(tool, args, ctx):
    action = str(args.get('action') or '')
    if action in ('list', 'poll', 'log', 'logs', 'status', 'wait', 'read', 'tail'):
        return F.Facts(tool=tool, effects=(F.Effect('session.read', f'process {args.get("session_id", "")}'),),
                       action=f'{action} a background process')
    if args.get('data') is not None or action in ('write', 'send', 'submit', 'input', 'paste'):
        data = args.get('data')
        facts = F.Facts(tool=tool, effects=(F.Effect('process.input', f'process {args.get("session_id", "")}'),),
                        action=f'type into process {args.get("session_id", "")}',
                        content_digests=(F.digest(data),) if data is not None else ())
        return facts.with_unknown('the receiving process could be a shell, REPL or ssh session')
    if action in ('kill', 'stop', 'terminate', 'signal', 'close'):
        return F.Facts(tool=tool, effects=(F.Effect('process.control', f'process {args.get("session_id", "")}'),),
                       action=f'{action} a background process')
    return F.unrecognized(tool, f'process_manage {action}')


HANDLERS = {'terminal': terminal, 'process_manage': process_manage}
