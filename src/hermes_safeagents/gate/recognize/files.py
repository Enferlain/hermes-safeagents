"""File tools: read_file, write_file, patch, search_files."""
from __future__ import annotations

from pathlib import Path

from .. import facts as F
from .. import paths
from . import targets


def resolve(raw, ctx, workdir=None) -> Path:
    where = ctx.where(workdir)
    if not where.local:
        raise paths.Unknown(where.unknown[0] if where.unknown else 'not local')
    return paths.expand(raw, where.cwd)


def read_effect(path: Path, recursive: bool = False) -> F.Effect:
    return F.Effect('file.read_private' if targets.is_private(path, recursive) else 'file.read', str(path))


def inside_work_area(path: Path, ctx) -> bool:
    """Ordinary edits are routine only inside the working directory or a trusted repository."""
    roots = list(ctx.trusted_repos) if ctx is not None else []
    if ctx is not None and ctx.location is not None and ctx.location.cwd is not None:
        roots.append(ctx.location.cwd)
    return any(path == root or root in path.parents for root in roots)


def write_effect(path: Path, ctx=None) -> F.Effect:
    kind = targets.kind(path)
    if kind == targets.OVERSIGHT or kind == targets.AGENT_CONFIG:
        return F.Effect('config.change', str(path))
    if kind == targets.AUTORUN:
        return F.Effect('file.write_autorun', str(path))
    if kind == targets.PRIVATE:
        operation = 'identity.change' if '/.ssh/' in str(path) or str(path).endswith('/.ssh') else 'config.change'
        return F.Effect(operation, str(path))
    if ctx is not None and not inside_work_area(path, ctx):
        return F.Effect('file.write_outside', str(path))
    return F.Effect('file.write', str(path))


def path_details(paths_):
    return {'paths': [str(path) for path in paths_],
            'oversight': [str(path) for path in paths_ if targets.kind(path) == targets.OVERSIGHT]}


def read_file(tool, args, ctx):
    path = resolve(args.get('path'), ctx)
    return F.Facts(tool=tool, effects=(read_effect(path),), action=f'read {targets.display(path)}',
                   details=path_details([path]))


def write_file(tool, args, ctx):
    path = resolve(args.get('path'), ctx)
    content = args.get('content')
    digests = (F.digest(content),) if isinstance(content, str) else ()
    verb = 'overwrite' if path.exists() else 'create'
    return F.Facts(tool=tool, effects=(write_effect(path, ctx),), action=f'{verb} {targets.display(path)}',
                   content_digests=digests, details=path_details([path]))


def patch(tool, args, ctx):
    path = resolve(args.get('path'), ctx)
    new = args.get('new_string')
    digests = (F.digest(new),) if isinstance(new, str) else ()
    return F.Facts(tool=tool, effects=(write_effect(path, ctx),), action=f'edit {targets.display(path)}',
                   content_digests=digests, details=path_details([path]))


def search_files(tool, args, ctx):
    raw = args.get('path') or '.'
    path = resolve(raw, ctx)
    private = targets.is_private(path, recursive=True)
    effect = F.Effect('file.read_private' if private else 'file.search', str(path))
    return F.Facts(tool=tool, effects=(effect,), action=f'search {targets.display(path)}', details=path_details([path]))


HANDLERS = {'read_file': read_file, 'write_file': write_file, 'patch': patch, 'search_files': search_files}
