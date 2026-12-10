"""Argument shapes for read-only programs (gate-recognition): routine means a recognized operation,
not a recognized program name. Each program lists the options it may take on the routine path; any
other option, an abbreviated long option, or a disallowed operand makes the call unclear. A program
without a table is routine only with no options at all.

A shape is ``(short flags, short options taking a value, long flags, long options taking values)``,
where the last maps a long option to how many values follow it when not given with ``=``; 0 marks an
optional value (GNU ``--color[=WHEN]``), taken only with ``=`` so the next word stays an operand.
"""
from __future__ import annotations

import re

GREP = ('rRnilvcwxEFGPosqhHLZzIaUT', 'eAfBCmd',
        {'recursive', 'dereference-recursive', 'ignore-case', 'no-ignore-case', 'line-number', 'count',
         'files-with-matches', 'files-without-match', 'word-regexp', 'line-regexp', 'fixed-strings', 'basic-regexp',
         'extended-regexp', 'perl-regexp', 'only-matching', 'invert-match', 'null', 'null-data', 'text',
         'no-filename', 'with-filename', 'quiet', 'silent', 'no-messages', 'byte-offset', 'initial-tab'},
        {'include': 1, 'exclude': 1, 'exclude-dir': 1, 'color': 0, 'colour': 0, 'max-count': 1,
         'after-context': 1, 'before-context': 1, 'context': 1, 'binary-files': 1, 'directories': 1,
         'regexp': 1, 'file': 1, 'label': 1})

SHAPES = {
    'ls': ('lahtrRSd1AFGicgnosuxXCmQpBUvL', 'IwT',
           {'all', 'almost-all', 'human-readable', 'recursive', 'classify', 'directory', 'reverse', 'size',
            'group-directories-first', 'full-time', 'inode', 'numeric-uid-gid', 'dereference', 'si'},
           {'color': 0, 'hyperlink': 0, 'sort': 1, 'time': 1, 'time-style': 1, 'ignore': 1, 'width': 1,
            'format': 1, 'indicator-style': 1, 'block-size': 1, 'hide': 1}),
    'cat': ('nAbesTvEtu', '', {'number', 'show-all', 'number-nonblank', 'squeeze-blank', 'show-ends',
                               'show-tabs', 'show-nonprinting'}, {}),
    'head': ('qvz', 'nc', {'quiet', 'silent', 'verbose', 'zero-terminated'}, {'lines': 1, 'bytes': 1}),
    'tail': ('qvzfF', 'nsc', {'quiet', 'silent', 'verbose', 'zero-terminated', 'follow', 'retry'},
             {'lines': 1, 'bytes': 1, 'sleep-interval': 1, 'pid': 1, 'max-unchanged-stats': 1}),
    'less': ('NSRFXiIgMmrJ', 'xjbhyz', {'quit-if-one-screen', 'no-init', 'RAW-CONTROL-CHARS', 'chop-long-lines',
                                        'LINE-NUMBERS', 'ignore-case', 'IGNORE-CASE'}, {'tabs': 1}),
    'more': ('dlfpcsu', 'n', set(), {}),
    'grep': GREP, 'egrep': GREP, 'fgrep': GREP,
    'rg': ('inlcwvFUuoSsLHNIapqx.0b', 'gtTAmBCeMjEd',
           {'ignore-case', 'smart-case', 'case-sensitive', 'line-number', 'no-line-number', 'files-with-matches',
            'files-without-match', 'count', 'count-matches', 'word-regexp', 'line-regexp', 'invert-match',
            'fixed-strings', 'hidden', 'no-ignore', 'no-ignore-vcs', 'follow', 'json', 'files', 'multiline',
            'only-matching', 'no-heading', 'heading', 'with-filename', 'no-filename', 'vimgrep', 'stats',
            'null', 'text', 'pretty', 'unrestricted', 'type-list', 'quiet', 'trim', 'column',
            'byte-offset', 'no-messages', 'passthru', 'crlf'},
           {'glob': 1, 'iglob': 1, 'type': 1, 'type-not': 1, 'max-count': 1, 'context': 1, 'after-context': 1,
            'before-context': 1, 'max-depth': 1, 'sort': 1, 'sortr': 1, 'color': 1, 'colors': 1,
            'regexp': 1, 'max-columns': 1, 'threads': 1, 'encoding': 1, 'max-filesize': 1, 'type-add': 1}),
    'ag': ('iwlLvcsSQGuUfaztH', 'GABCm', {'ignore-case', 'smart-case', 'literal', 'hidden', 'files-with-matches',
                                          'count', 'nocolor', 'noheading', 'unrestricted', 'follow'},
           {'depth': 1, 'ignore': 1, 'file-search-regex': 1, 'context': 1, 'max-count': 1}),
    'fd': ('HIiLasFpg0luq', 'tedEScj', {'hidden', 'no-ignore', 'ignore-case', 'case-sensitive', 'follow',
                                        'absolute-path', 'full-path', 'glob', 'fixed-strings', 'list-details',
                                        'quiet', 'print0', 'show-errors', 'unrestricted'},
           {'type': 1, 'extension': 1, 'max-depth': 1, 'min-depth': 1, 'exact-depth': 1, 'exclude': 1, 'size': 1,
            'changed-within': 1, 'changed-before': 1, 'max-results': 1, 'color': 1, 'owner': 1}),
    'wc': ('lwcmL', '', {'lines', 'words', 'bytes', 'chars', 'max-line-length'}, {'files0-from': 1}),
    'stat': ('Lft', 'c', {'dereference', 'file-system', 'terse'}, {'format': 1, 'printf': 1}),
    'file': ('bLizkhNs', 'mF', {'brief', 'dereference', 'mime', 'mime-type', 'mime-encoding', 'no-pad'}, {}),
    'du': ('shacdLkmxbHPS0l', 'dBt', {'summarize', 'human-readable', 'all', 'total', 'apparent-size',
                                      'dereference', 'one-file-system', 'si', 'count-links', 'null', 'bytes'},
           {'max-depth': 1, 'block-size': 1, 'exclude': 1, 'threshold': 1, 'time': 0}),
    'df': ('hTiPklaH', 'tx', {'human-readable', 'print-type', 'inodes', 'portability', 'local', 'all', 'si',
                              'total'}, {'type': 1, 'exclude-type': 1, 'output': 0, 'block-size': 1}),
    'tree': ('aLdfiIpugsDhCnJFQNlx', 'LIPH', {'dirsfirst', 'noreport', 'gitignore', 'du', 'prune', 'charset'},
             {'filelimit': 1, 'sort': 1, 'charset': 1}),
    'diff': ('urNqbiwBayEZtTpc', 'UCFI', {'unified', 'recursive', 'brief', 'new-file', 'ignore-case',
                                          'ignore-all-space', 'ignore-space-change', 'ignore-blank-lines', 'text',
                                          'side-by-side', 'report-identical-files', 'suppress-common-lines',
                                          'show-c-function', 'minimal', 'strip-trailing-cr', 'expand-tabs'},
             {'color': 0, 'exclude': 1, 'width': 1, 'label': 1, 'context': 0, 'unified': 0,
              'ignore-matching-lines': 1}),
    'cmp': ('lsbz', 'in', {'verbose', 'silent', 'quiet', 'print-bytes'}, {'ignore-initial': 1, 'bytes': 1}),
    'sort': ('unrkfbdghiMRVscmz', 'ktS', {'unique', 'numeric-sort', 'reverse', 'ignore-case', 'general-numeric-sort',
                                          'human-numeric-sort', 'month-sort', 'version-sort', 'stable', 'check',
                                          'merge', 'zero-terminated', 'ignore-leading-blanks', 'dictionary-order',
                                          'random-sort'},
             {'key': 1, 'field-separator': 1, 'buffer-size': 1, 'parallel': 1}),
    'uniq': ('cdiuDz', 'fsw', {'count', 'repeated', 'ignore-case', 'unique', 'zero-terminated'},
             {'skip-fields': 1, 'skip-chars': 1, 'check-chars': 1, 'all-repeated': 0, 'group': 0}),
    'cut': ('snz', 'dfcb', {'only-delimited', 'complement', 'zero-terminated'},
            {'delimiter': 1, 'fields': 1, 'characters': 1, 'bytes': 1, 'output-delimiter': 1}),
    'tr': ('dscCt', '', {'delete', 'squeeze-repeats', 'complement', 'truncate-set1'}, {}),
    'jq': ('rcsnejSaCMR', 'f', {'raw-output', 'compact-output', 'slurp', 'null-input', 'exit-status', 'join-output',
                                'sort-keys', 'ascii-output', 'tab', 'color-output', 'monochrome-output', 'raw-input',
                                'stream', 'seq'},
           {'arg': 2, 'argjson': 2, 'indent': 1, 'from-file': 1}),
    'yq': ('reP', 'op', {'exit-status', 'prettyPrint', 'no-colors', 'null-input'},
           {'output-format': 1, 'input-format': 1, 'indent': 1}),
    'xxd': ('pseiuCEa', 'lcgso', {'plain', 'include', 'uppercase', 'autoskip'}, {}),
    'hexdump': ('CbcdovxX', 'nse', {'canonical'}, {'length': 1, 'skip': 1, 'format': 1}),
    'od': ('bcdfiloxsvhaA', 'NjtwA', {'output-duplicates'}, {'address-radix': 1, 'read-bytes': 1, 'format': 1,
                                                            'skip-bytes': 1, 'width': 1}),
    'echo': ('neE', '', set(), {}),
    'printf': ('', '', set(), {}),
    'basename': ('az', 's', {'multiple', 'zero'}, {'suffix': 1}),
    'dirname': ('z', '', {'zero'}, {}),
    'realpath': ('emsqzLP', '', {'canonicalize-existing', 'canonicalize-missing', 'strip', 'no-symlinks', 'quiet',
                                 'zero', 'logical', 'physical'}, {'relative-to': 1, 'relative-base': 1}),
    'readlink': ('femnqsvz', '', {'canonicalize', 'canonicalize-existing', 'canonicalize-missing', 'no-newline',
                                  'quiet', 'silent', 'verbose', 'zero'}, {}),
    'which': ('as', '', {'all'}, {}),
    'whereis': ('bmsulf', 'BMS', set(), {}),
    'type': ('afptP', '', set(), {}),
    'date': ('uIR', 'dr', {'utc', 'universal', 'rfc-email', 'iso-8601'},
             {'date': 1, 'reference': 1, 'iso-8601': 1, 'rfc-3339': 1}),
    'id': ('unGgrZz', '', {'user', 'group', 'groups', 'name', 'real', 'zero'}, {}),
    'uname': ('asnrvmpio', '', {'all', 'kernel-name', 'nodename', 'kernel-release', 'kernel-version', 'machine',
                                'processor', 'hardware-platform', 'operating-system'}, {}),
    'hostname': ('fsiIdAa', '', {'fqdn', 'short', 'ip-address', 'all-ip-addresses', 'domain'}, {}),
    'ps': ('auxefwlHjvLTZACNdrM', 'opUuCtGgsq', {'forest', 'no-headers', 'headers'},
           {'sort': 1, 'format': 1, 'pid': 1, 'ppid': 1, 'user': 1, 'cols': 1, 'columns': 1, 'width': 1}),
    'column': ('txnJLeR', 'scoNWdlEH', {'table', 'fillrows', 'json'},
               {'separator': 1, 'output-separator': 1, 'table-columns': 1, 'output-width': 1}),
    'nl': ('p', 'bdfhilnsvw', set(), {'body-numbering': 1, 'number-width': 1, 'number-separator': 1}),
    'tac': ('br', 's', {'before', 'regex'}, {'separator': 1}),
    'rev': ('0', '', set(), {}),
    'paste': ('sz', 'd', {'serial', 'zero-terminated'}, {'delimiters': 1}),
    'join': ('ivz', 'ajeot12', {'ignore-case', 'check-order', 'nocheck-order', 'header', 'zero-terminated'}, {}),
    'comm': ('123iz', '', {'check-order', 'nocheck-order', 'total', 'zero-terminated'}, {'output-delimiter': 1}),
    'md5sum': ('bctwz', '', {'binary', 'check', 'text', 'tag', 'quiet', 'status', 'strict', 'warn', 'zero',
                             'ignore-missing'}, {}),
    'base64': ('diw', 'w', {'decode', 'ignore-garbage'}, {'wrap': 1}),
    'seq': ('w', 'sf', {'equal-width'}, {'separator': 1, 'format': 1}),
    'bc': ('lqsw', '', {'mathlib', 'quiet', 'standard', 'warn'}, {}),
    'man': ('kfaw', 'SM', {'apropos', 'whatis', 'all', 'where', 'path'}, {'sections': 1}),
    'locale': ('amck', '', {'all-locales', 'charmaps', 'category-name', 'keyword-name'}, {}),
    'lsb_release': ('adrcisv', '', {'all', 'description', 'release', 'codename', 'id', 'short'}, {}),
    'lscpu': ('aebpJxy', '', {'all', 'json', 'online', 'offline', 'hex', 'physical'}, {'extended': 1, 'parse': 1}),
    'free': ('hmgbkwtl', 'sc', {'human', 'mega', 'giga', 'bytes', 'kilo', 'wide', 'total', 'si', 'lohi'},
             {'seconds': 1, 'count': 1}),
    'uptime': ('ps', '', {'pretty', 'since'}, {}),
    'nproc': ('', '', {'all'}, {'ignore': 1}),
    'nvidia-smi': ('Lq', 'id', {'list-gpus', 'query'},
                   {'query-gpu': 1, 'query-compute-apps': 1, 'format': 1, 'id': 1, 'display': 1}),
    'clear': ('x', 'T', set(), {}),
}
for _digest in ('sha1sum', 'sha256sum', 'sha512sum'):
    SHAPES[_digest] = SHAPES['md5sum']

# Arguments are expressions, not options.
EXPRESSIONS = {'test', '[', 'expr', 'true', 'false', 'printf', 'tput'}
# Numeric shorthands: ``head -5``, ``tail -20``, ``grep -3``.
NUMERIC_SHORTHAND = {'head', 'tail', 'grep', 'egrep', 'fgrep'}


# jq/yq filter features that read the environment or other files.
_FILTER_READS = re.compile(r'\benv\b|\$ENV|\bload(_str)?\s*\(|\bstrenv\b|\binput_filename\b|\bimport\b|'
                           r'\binclude\b|\$__loc__|\bfilename\b|\bfile_index\b')


def operand_problem(program: str, operands: list, values=None) -> str:
    """Operands that turn a read into a change, or into a read the gate cannot see."""
    if program == 'jq' and any(option in (values or {}) for option in ('-f', '--from-file')):
        return 'jq program read from a file the gate cannot inspect'
    if program in ('jq', 'yq'):
        texts = list(operands) + [v for vs in (values or {}).values() for v in vs]
        if any(_FILTER_READS.search(text) for text in texts):
            return f'{program} filter that reads the environment or other files'
    if program == 'ps' and any(not op.startswith('-') and set(op) & set('eE') for op in operands):
        return 'ps with e prints other processes\' environments'
    if program in ('less', 'more') and any(op.startswith('+') for op in operands):
        return f'{program} with a start-up command'
    if program == 'hostname' and operands:
        return 'hostname with a name sets it'
    if program == 'date' and any(not op.startswith('+') for op in operands):
        return 'date with a value sets the clock'
    return ''


def parse(program: str, argv: list):
    """``(operands, values by option, problem)`` for a read-only program's arguments."""
    if program in EXPRESSIONS:
        return list(argv[1:]), {}, ''
    shorts, short_values, longs, long_values = SHAPES.get(program, ('', '', set(), {}))
    operands, values, index = [], {}, 1
    while index < len(argv):
        word = argv[index]
        index += 1
        if word == '--':
            operands += argv[index:]
            break
        if word == '-' or not word.startswith('-'):
            operands.append(word)
            continue
        if word.startswith('--'):
            name, has_value, value = word[2:].partition('=')
            if name in long_values and long_values[name] == 0:
                values.setdefault(f'--{name}', []).extend([value] if has_value else [])
                continue
            if name in long_values:
                count = long_values[name]
                taken = [value] if has_value else argv[index:index + count]
                if not has_value:
                    if len(taken) < count:
                        return operands, values, f'{program} --{name} without its value'
                    index += count
                values.setdefault(f'--{name}', []).extend(taken)
                continue
            if name in longs and not has_value:
                values.setdefault(f'--{name}', [])
                continue
            return operands, values, f'{program} option {word[:40]} the gate does not know'
        letters = word[1:]
        if letters.isdigit() and program in NUMERIC_SHORTHAND:
            continue
        for position, letter in enumerate(letters):
            if letter in short_values:
                value = letters[position + 1:]
                if not value:
                    if index >= len(argv):
                        return operands, values, f'{program} -{letter} without its value'
                    value = argv[index]
                    index += 1
                values.setdefault(f'-{letter}', []).append(value)
                break
            if letter not in shorts:
                return operands, values, f'{program} option -{letter} the gate does not know'
            values.setdefault(f'-{letter}', [])
    problem = operand_problem(program, operands, values)
    return operands, values, problem
