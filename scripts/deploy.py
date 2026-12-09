#!/usr/bin/env python3
"""Install the plugin from this checkout. Dry run unless --apply is given.

Deploying needs the owner's explicit approval (see CLAUDE.md). With --apply this:

1. backs up the installed backend plugin to <state root>/backups/plugin-<timestamp>/;
2. installs every tracked file under src/hermes_safeagents/ (files 0644, folders 0755),
   writing each through a temporary file and checking its sha256;
3. removes plugin code files (*.py, *.json, *.yaml, *.js) and __pycache__/ folders that the
   checkout no longer ships, e.g. the modules of the old flat layout;
4. optionally copies desktop/plugin.js to --desktop DIR (the Windows desktop plugin folder).

It never touches private-observation/ and leaves any other unknown file in place. It does not
restart anything: the steps to run afterwards are printed.
"""
import argparse
import hashlib
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = Path('src/hermes_safeagents')
CODE_SUFFIXES = {'.py', '.json', '.yaml', '.js'}
KEEP_DIRS = {'private-observation'}
DEFAULT_TARGET = Path.home() / '.hermes/plugins/hermes-safeagents'
DEFAULT_BACKUPS = Path.home() / '.hermes/hermes-safeagents/backups'


def tracked_files(root=ROOT):
    """Paths relative to the package, exactly as git tracks them (the publication allowlist)."""
    out = subprocess.run(['git', 'ls-files', '-z', '--', str(PACKAGE)], cwd=root, check=True,
                         capture_output=True, text=True).stdout
    return sorted(Path(p).relative_to(PACKAGE) for p in out.split('\0') if p)


def sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def plan(source, target, files):
    """What --apply would do: (install, remove, unknown), all relative to target."""
    install = list(files)
    shipped = set(files)
    remove, unknown = [], []
    if target.is_dir():
        for path in sorted(target.rglob('*')):
            rel = path.relative_to(target)
            if rel.parts[0] in KEEP_DIRS or path.is_dir():
                continue
            if rel in shipped:
                continue
            if '__pycache__' in rel.parts or (path.suffix in CODE_SUFFIXES and not path.is_symlink()):
                remove.append(rel)
            else:
                unknown.append(rel)
    return install, remove, unknown


def _install_file(src, dst):
    dst.parent.mkdir(parents=True, exist_ok=True)
    os.chmod(dst.parent, 0o755)
    fd, tmp = tempfile.mkstemp(prefix='.deploy-', dir=dst.parent)
    try:
        with os.fdopen(fd, 'wb') as handle:
            handle.write(src.read_bytes())
        os.chmod(tmp, 0o644)
        os.replace(tmp, dst)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
    if sha256(dst) != sha256(src):
        raise OSError(f'hash mismatch after install: {dst}')


def apply(source, target, files, backups, stamp=None):
    install, remove, unknown = plan(source, target, files)
    backup = None
    if target.is_dir():
        backups.mkdir(parents=True, exist_ok=True)
        os.chmod(backups, 0o700)
        backup = backups / f"plugin-{stamp or time.strftime('%Y%m%d-%H%M%S')}"
        shutil.copytree(target, backup, symlinks=True)
    for rel in install:
        _install_file(source / rel, target / rel)
    for rel in remove:
        (target / rel).unlink()
    # Drop folders that are now empty (old __pycache__ and the like), deepest first.
    for path in sorted((p for p in target.rglob('*') if p.is_dir()), key=lambda p: len(p.parts), reverse=True):
        if path.relative_to(target).parts[0] not in KEEP_DIRS and not any(path.iterdir()):
            path.rmdir()
    return backup, install, remove, unknown


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--apply', action='store_true', help='make the changes (default: print the plan only)')
    parser.add_argument('--target', type=Path, default=DEFAULT_TARGET, help='backend plugin folder (default: %(default)s)')
    parser.add_argument('--backups', type=Path, default=DEFAULT_BACKUPS, help='backup root (default: %(default)s)')
    parser.add_argument('--desktop', type=Path, help='Windows desktop plugin folder, e.g. '
                        '/mnt/c/Users/<you>/AppData/Local/hermes/desktop-plugins/hermes-safeagents')
    options = parser.parse_args(argv)
    if os.environ.get('HERMES_PROFILE', 'default') != 'default':
        parser.error('the plugin is installed into the default Hermes profile only')
    source = ROOT / PACKAGE
    files = tracked_files()
    install, remove, unknown = plan(source, options.target, files)
    print(f'Backend: {options.target}')
    print(f'  install {len(install)} files')
    for rel in remove:
        print(f'  remove  {rel}')
    for rel in unknown:
        print(f'  leave   {rel} (not plugin code)')
    if (options.target / 'private-observation').exists():
        print('  note    private-observation/ is left untouched (see bead hermes-safeagents-1b9)')
    if options.desktop:
        print(f'Desktop: {options.desktop / "plugin.js"}')
    if not options.apply:
        print('\nDry run. Re-run with --apply to make these changes.')
        return 0
    backup, *_ = apply(source, options.target, files, options.backups)
    if backup:
        print(f'\nBacked up the previous install to {backup}')
    if options.desktop:
        _install_file(source / 'desktop/plugin.js', options.desktop / 'plugin.js')
    print('Installed and verified.\n\nNext (each needs the owner\'s approval):\n'
          '  1. restart the Hermes gateway so it loads the new modules;\n'
          '  2. restart the judge adapter and SafeAgents proxy, whose script paths changed\n'
          '     (judge/judge_adapter.py, shared/selfguard.py): stop them, then use Start in the pane.\n'
          f'Roll back: re-run this installer from the previous commit, or copy {backup or "the backup"} back.')
    return 0


if __name__ == '__main__':
    sys.exit(main())
