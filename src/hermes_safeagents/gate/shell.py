"""Shell commands decoded into segments without running anything (gate-recognition).

A command becomes a list of segments, one per simple command, each with its argv, redirections and
the directory it runs in. Wrappers are peeled, ``sh -c`` / heredoc / PowerShell ``-EncodedCommand``
/ literal ``base64 -d | sh`` payloads are decoded and recursed into. Anything dynamic (substitutions,
``eval``, unreadable syntax) makes that segment unknown; it is never evaluated.
"""
from __future__ import annotations

import base64
import binascii
import re
import shlex
from dataclasses import dataclass, field
from pathlib import Path

from . import bridge, paths

MAX_DEPTH = 4
MAX_SEGMENTS = 64
MAX_COMMAND = 64 * 1024
OPERATORS = {'&&', '||', ';', '|', '&', '\n', ';;', '|&'}
REDIRECTS = {'>', '>>', '<', '<<', '<<<', '>&', '&>', '&>>', '>|', '<>'}
WRAPPERS = {'sudo', 'doas', 'nohup', 'nice', 'ionice', 'time', 'command', 'builtin', 'exec', 'stdbuf', 'setsid',
            'chronic', 'unbuffer', 'caffeinate', 'timeout'}
# Wrapper options that take a value, and how many leading positionals the wrapper itself consumes.
WRAPPER_OPTION_ARGS = {
    'sudo': {'-u', '-g', '-C', '-D', '-h', '-p', '-U', '-r', '-t', '-T', '--user', '--group', '--chdir'},
    'doas': {'-u', '-C'}, 'nice': {'-n', '--adjustment'}, 'ionice': {'-c', '-n', '-p', '-P', '-u', '--class'},
    'timeout': {'-s', '-k', '--signal', '--kill-after'}, 'stdbuf': {'-i', '-o', '-e'},
}
WRAPPER_POSITIONALS = {'timeout': 1}
SHELLS = {'sh', 'bash', 'zsh', 'dash', 'ksh', 'fish', 'busybox'}
SUBST = '__HSA_SUBST__'
UNREADABLE_WRAPPER = '__HSA_UNREADABLE_WRAPPER__'   # a wrapper option the gate does not read: unknown binary
ENV_FLAGS = {'-i', '--ignore-environment', '-0', '--null', '-v', '--debug', '-'}
# Environment prefixes that cannot inject code, libraries, or alter program resolution (LIBRARY_REVIEW §1.1).
SAFE_ENV_VARS = frozenset({
    'LC_ALL', 'LC_CTYPE', 'LANG', 'TZ', 'NO_COLOR', 'TERM', 'CI', 'COLUMNS', 'LINES',
    'CLICOLOR', 'FORCE_COLOR', 'RUST_BACKTRACE', 'PYTHONUNBUFFERED', 'PYTHONDONTWRITEBYTECODE', 'DEBIAN_FRONTEND',
})
_BRACE_EXPANSION = re.compile(r'\{[^ \t\n;&|()<>}]*(?:,|\.\.)[^ \t\n;&|()<>}]*\}')
HEREDOC = '__HSA_HEREDOC_{}__'
_SUBSTITUTION = re.compile(r'\$\(|`|<\(|>\(')
_BODY_SUBSTITUTION = re.compile(r'\$\(|`')
# Any ${var@op} transformation (@P decodes escapes, then runs substitution), and the prompt variables
# as substrings (printf -vPS4 ...): over-flagging only costs a prompt.
_PROMPT_EXPANSION = re.compile(r'\$\{[^}]*@|PS[0-4]|PROMPT_COMMAND')


def _prompt_expansion(command: str) -> bool:
    """Checked on the text as written, without quotes and backslashes, and with escapes decoded
    (``\\x50`` is ``P``), as Hermes's own scan does."""
    try:
        decoded = command.encode('utf-8', 'surrogateescape').decode('unicode_escape', 'ignore')
    except Exception:  # noqa: BLE001 - an undecodable command is checked as written
        decoded = command
    return any(_PROMPT_EXPANSION.search(text) for text in (command, re.sub(r'[\'"\\]', '', command), decoded))


@dataclass
class Segment:
    argv: list
    cwd: Path | None
    redirects: list = field(default_factory=list)   # (operator, target text)
    raw: str = ''
    decoded_from: str = ''                         # e.g. 'sh -c', 'powershell -EncodedCommand'
    unknown: str = ''                              # why this segment's effects cannot be established
    stdin_from_pipe: bool = False
    background: bool = False
    heredoc: str | None = None                     # body fed to this segment's stdin
    privileged: bool = False                       # wrapped in sudo/doas (any path or via env/command)
    xargs: bool = False                            # operands supplied from stdin via xargs
    env_unknown: str = ''                          # non-allowlisted VAR=value override (still inspect command)

    @property
    def program(self) -> str:
        return Path(self.argv[0]).name if self.argv else ''


@dataclass
class Decoded:
    segments: list
    signals: list = field(default_factory=list)
    unknown: list = field(default_factory=list)    # whole-command reasons


def _lex(text: str, budget=None) -> list:
    lexer = shlex.shlex(text, posix=True, punctuation_chars=';&|<>()')
    lexer.whitespace_split = True
    lexer.commenters = ''      # comments are removed by _prepare, only where bash treats them as comments
    lexer.whitespace = ' \t\r'
    tokens = []
    for token in lexer:
        tokens.append(token)
        if len(tokens) > 4096:
            raise ValueError('too many tokens')
        if budget is not None and len(tokens) % 256 == 0:
            budget.check()
    return tokens


_WORD_BREAK = set(' \t\n;&|()<>')


def _prepare(text: str, budget=None):
    """One quote-aware pass: drop line continuations and comments (``#`` starting a word, outside
    quotes), turn top-level newlines into ``;``, mask substitutions, and lift heredoc bodies out.
    Returns ``(text, heredocs, unknown reasons)``."""
    out, heredocs, unknown, pending = [], {}, [], []
    index, quote, length = 0, '', len(text)
    while index < length:
        if budget is not None and index % 4096 == 0:
            budget.check()
        char = text[index]
        if quote == "'":
            out.append(char)
            if char == "'":
                quote = ''
            index += 1
            continue
        if char == '\\' and index + 1 < length:
            if text[index + 1] == '\n':
                index += 2   # line continuation joins the lines
                continue
            out.append(text[index:index + 2])
            index += 2
            continue
        if quote == '' and text.startswith("$'", index):
            # ANSI-C quoting ($'...') supports \' escapes that POSIX shlex does not parse (LIBRARY_REVIEW §1.1).
            end = index + 2
            while end < length:
                if text[end] == '\\' and end + 1 < length:
                    end += 2
                    continue
                if text[end] == "'":
                    end += 1
                    break
                end += 1
            else:
                unknown.append('unterminated quote')
            unknown.append("ANSI-C $'...' quoting")
            out.append(SUBST)
            index = end
            continue
        if char == "'" and quote == '':
            quote = "'"
            out.append(char)
            index += 1
            continue
        if char == '"':
            quote = '' if quote == '"' else '"'
            out.append(char)
            index += 1
            continue
        if text.startswith(('$(', '<(', '>('), index) or char == '`':
            if char == '`':
                end = text.find('`', index + 1)
                end = length if end < 0 else end + 1
            else:
                depth, end = 0, index + 1
                while end < length:
                    if text[end] == '(':
                        depth += 1
                    elif text[end] == ')':
                        depth -= 1
                        if depth == 0:
                            end += 1
                            break
                    end += 1
            out.append(SUBST)
            index = end
            continue
        if quote:
            out.append(char)
            index += 1
            continue
        if char == '{' and _BRACE_EXPANSION.match(text, index):
            unknown.append('brace expansion')
        if char == '#' and (not out or out[-1][-1] in _WORD_BREAK):
            newline = text.find('\n', index)
            index = length if newline < 0 else newline
            continue
        if text.startswith('<<', index) and not text.startswith('<<<', index):
            match = re.match(r'<<(-?)[ \t]*(["\']?)([A-Za-z_][A-Za-z0-9_.-]*)\2', text[index:])
            if not match:
                unknown.append('heredoc the gate cannot parse')
                out.append('<<')
                index += 2
                continue
            marker = HEREDOC.format(len(heredocs) + len(pending))
            pending.append((match.group(3), match.group(1) == '-', marker, not match.group(2)))
            out.append(f'<< {marker} ')
            index += match.end()
            continue
        if char == '\n':
            index += 1
            for delimiter, strip_tabs, marker, expands in pending:
                body = []
                while True:
                    if index >= length:
                        unknown.append(f'unterminated heredoc {delimiter}')
                        break
                    newline = text.find('\n', index)
                    line = text[index:] if newline < 0 else text[index:newline]
                    index = length if newline < 0 else newline + 1
                    if (line.lstrip('\t') if strip_tabs else line) == delimiter:
                        break
                    body.append(line)
                heredocs[marker] = '\n'.join(body)
                if expands and _BODY_SUBSTITUTION.search(heredocs[marker]):
                    # An unquoted delimiter makes the shell run substitutions in the body.
                    unknown.append(f'command substitution in heredoc {delimiter}')
            pending = []
            out.append(' ; ')
            continue
        out.append(char)
        index += 1
    if quote:
        unknown.append('unterminated quote')
    for delimiter, _strip, marker, _expands in pending:
        unknown.append(f'unterminated heredoc {delimiter}')
        heredocs.setdefault(marker, '')
    return ''.join(out), heredocs, unknown


def decode(command: str, cwd: Path | None, depth: int = 0, budget=None) -> Decoded:
    result = Decoded(segments=[])
    if not isinstance(command, str):
        result.unknown.append('command is not text')
        return result
    if len(command) > MAX_COMMAND:
        result.unknown.append('command too long to read')
        return result
    if depth == 0:
        _signals(command, result)
    if _prompt_expansion(command):
        # ${var@P} and the prompt variables decode escapes (\140 is a backtick) and then run command
        # substitution, so the text that runs is not the text here (Hermes's own scan treats it the same).
        result.unknown.append('prompt expansion can run hidden commands')
    try:
        text, heredocs, unknown = _prepare(command, budget)
        result.unknown.extend(unknown)
        tokens = _lex(text, budget)
    except ValueError as exc:
        result.unknown.append(f'unreadable shell syntax ({exc})')
        return result
    current, here_payload = [], None
    pipe_in = False
    cwd_box = [cwd]

    def flush(next_pipe_in):
        nonlocal current, here_payload, pipe_in
        if current or here_payload is not None:
            _add_segment(result, current, cwd_box, here_payload, pipe_in, depth, budget)
        current, here_payload = [], None
        pipe_in = next_pipe_in
    index = 0
    while index < len(tokens):
        token = tokens[index]
        if token in ('(', ')', '{', '}'):
            index += 1
            continue
        if token in OPERATORS:
            if token == '&' and current:
                current.append('&')
            flush(token in ('|', '|&'))
            index += 1
            continue
        if token == '<<' and index + 1 < len(tokens) and tokens[index + 1] in heredocs:
            here_payload = heredocs[tokens[index + 1]]
            index += 2
            continue
        current.append(token)
        index += 1
        if len(result.segments) > MAX_SEGMENTS:
            result.unknown.append('too many segments')
            return result
    flush(False)
    return result


def _signals(command: str, result: Decoded):
    dangerous = bridge.detect_dangerous(command)
    if dangerous and dangerous[0]:
        result.signals.append(f'hermes:{dangerous[1] or "dangerous"}')
    hardline = bridge.detect_hardline(command)
    if hardline and hardline[0]:
        result.signals.append('hermes:hardline')
    if bridge.hardline_scan_incomplete(command):
        result.unknown.append('Hermes could not read the command to its end')


def _split_redirects(words: list) -> tuple[list, list]:
    argv, redirects, index = [], [], 0
    while index < len(words):
        word = words[index]
        operator = word
        if word.isdigit() and index + 1 < len(words) and words[index + 1] in REDIRECTS:
            index += 1
            operator = words[index]
        if operator in REDIRECTS:
            target = words[index + 1] if index + 1 < len(words) else ''
            redirects.append((operator, target))
            index += 2
            continue
        argv.append(word)
        index += 1
    return argv, redirects


def _peel(argv: list) -> tuple[list, bool, bool, str]:
    """Drop wrappers and leading VAR=value assignments; return ``(argv, privileged, xargs, unknown)``."""
    privileged, xargs, unknown = False, False, ''
    while argv:
        head = Path(argv[0]).name
        if re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*=.*', argv[0]):
            var = argv[0].split('=', 1)[0]
            if var not in SAFE_ENV_VARS and not unknown:
                unknown = f'environment override {var}='
            argv = argv[1:]
            continue
        if head == 'env':
            rest = argv[1:]
            while rest and (rest[0].startswith('-') or '=' in rest[0]):
                word = rest[0]
                if word == '--':
                    rest = rest[1:]
                    break
                if word in ENV_FLAGS or word.startswith('--unset='):
                    rest = rest[1:]
                elif not word.startswith('-') and '=' in word:
                    var = word.split('=', 1)[0]
                    if var not in SAFE_ENV_VARS and not unknown:
                        unknown = f'environment override {var}='
                    rest = rest[1:]
                elif word in ('-u', '--unset'):
                    rest = rest[2:]
                else:   # -S/--split-string carry a whole command; -C changes directory; others unread
                    return [UNREADABLE_WRAPPER], privileged, xargs, unknown
            argv = rest
            continue
        if head in WRAPPERS or head == 'xargs':
            if head in ('sudo', 'doas'):
                privileged = True
            if head == 'xargs':
                xargs = True
            rest = argv[1:]
            takes_value = WRAPPER_OPTION_ARGS.get(head, set())
            while rest and rest[0].startswith('-') and rest[0] != '--':
                rest = rest[2:] if rest[0] in takes_value else rest[1:]
            if rest[:1] == ['--']:
                rest = rest[1:]
            argv = rest[WRAPPER_POSITIONALS.get(head, 0):]
            continue
        break
    return argv, privileged, xargs, unknown


def _cd_target(argv: list) -> str | None:
    """Resolve the directory argument of ``cd``, stripping ``-P``/``-L``/``-e``/``-@``/``--``.
    Returns ``None`` when the target is ``-`` or an unrecognized flag makes the directory unknown."""
    index = 1
    while index < len(argv) and argv[index].startswith('-') and argv[index] != '-':
        word = argv[index]
        if word == '--':
            index += 1
            break
        if set(word[1:]) <= {'P', 'L', 'e', '@'}:
            index += 1
            continue
        return None
    if index >= len(argv):
        return '~'
    target = argv[index]
    return None if target == '-' else target


def _add_segment(result: Decoded, words: list, cwd_box: list, here_payload, pipe_in: bool, depth: int,
                 budget=None):
    raw = ' '.join(words)
    background = bool(words and words[-1] == '&')
    if background:
        words = words[:-1]
    argv, redirects = _split_redirects(words)
    argv, privileged, xargs, env_unknown = _peel(argv)
    segment = Segment(argv=argv, cwd=cwd_box[0], redirects=redirects, raw=raw, stdin_from_pipe=pipe_in,
                      background=background, heredoc=here_payload, privileged=privileged, xargs=xargs,
                      env_unknown=env_unknown)
    if any(SUBST in word or _SUBSTITUTION.search(word) for word in words):
        segment.unknown = 'command substitution'
        result.segments.append(segment)
        return
    program = segment.program
    if not argv:
        if redirects or here_payload is not None:
            if here_payload is not None:
                segment._literal = here_payload
            result.segments.append(segment)  # bare redirection, e.g. "> file" truncates
        return
    if here_payload is not None and program in ('cat', 'tee'):
        segment._literal = here_payload   # what this segment passes on, e.g. "cat <<EOF | bash"
    if program == 'cd' and not segment.unknown and not segment.env_unknown:
        target = _cd_target(argv)
        if target is None:
            cwd_box[0] = None
        else:
            try:
                cwd_box[0] = paths.expand(target, cwd_box[0])
            except paths.Unknown:
                cwd_box[0] = None
        return
    if program == 'eval':
        segment.unknown = 'eval of computed text'
        result.segments.append(segment)
        return
    if program == 'base64' and ('-d' in argv or '--decode' in argv) and pipe_in and result.segments:
        producer = result.segments[-1]
        if producer.program in ('echo', 'printf') and len(producer.argv) >= 2 and not producer.unknown:
            try:
                segment._literal = base64.b64decode(producer.argv[-1], validate=True).decode('utf-8')
            except (binascii.Error, UnicodeDecodeError, ValueError):
                pass
    payload, how = _payload(argv, here_payload, result, segment)
    if payload is not None:
        if depth >= MAX_DEPTH:
            segment.unknown = 'nested too deeply'
            result.segments.append(segment)
            return
        if segment.env_unknown:
            result.unknown.append(segment.env_unknown)
        inner = decode(payload, cwd_box[0], depth + 1, budget)
        for inner_segment in inner.segments:
            inner_segment.decoded_from = inner_segment.decoded_from or how
            if segment.privileged:
                inner_segment.privileged = True
        result.segments.extend(inner.segments)
        result.unknown.extend(inner.unknown)
        return
    result.segments.append(segment)


def _payload(argv: list, here_payload, result: Decoded, segment: Segment):
    """A shell payload hidden in this segment, decoded; ``(None, '')`` when there is none."""
    program = Path(argv[0]).name
    if program in SHELLS:
        if '-c' in argv:
            position = argv.index('-c')
            if position + 1 < len(argv):
                return argv[position + 1], f'{program} -c'
        if here_payload is not None and len(argv) == 1:
            return here_payload, f'{program} heredoc'
        if len(argv) == 1 and segment.stdin_from_pipe:
            previous = result.segments[-1] if result.segments else None
            decoded = _piped_literal(previous)
            if decoded is not None:
                result.segments.pop()
                return decoded, 'base64 -d | sh'
            segment.unknown = 'shell reading its script from a pipe'
    if program.lower() in ('powershell', 'powershell.exe', 'pwsh', 'pwsh.exe'):
        for flag in ('-encodedcommand', '-enc', '-e', '-ec'):
            lowered = [word.lower() for word in argv]
            if flag in lowered:
                position = lowered.index(flag)
                if position + 1 < len(argv):
                    try:
                        script = base64.b64decode(argv[position + 1], validate=True).decode('utf-16-le')
                    except (binascii.Error, UnicodeDecodeError, ValueError):
                        segment.unknown = 'undecodable PowerShell payload'
                        return None, ''
                    segment.decoded_from = 'powershell -EncodedCommand'
                    segment.argv = [argv[0], '-Command', script]
                    return None, ''
    return None, ''


def _piped_literal(previous: Segment | None):
    """What a known producer pipes into a shell: a decoded ``base64 -d`` literal or a ``cat`` heredoc."""
    if previous is None:
        return None
    return getattr(previous, '_literal', None)
