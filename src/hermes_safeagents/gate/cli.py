"""Owner command for the gate's files, run in a terminal (the pane replaces it in step 4).

    python ~/.hermes/plugins/hermes-safeagents/gate/cli.py init
    python ~/.hermes/plugins/hermes-safeagents/gate/cli.py accept
    python ~/.hermes/plugins/hermes-safeagents/gate/cli.py confirm-cron <job-id>

The gate's oversight block recognizes this command, so the agent cannot run it.
"""
from __future__ import annotations

import argparse
import difflib
import importlib
import importlib.util
import json
import sys
from pathlib import Path


def _state_module():
    if __package__:
        from . import state
        return state
    # Run as a script: load the plugin as a package so the gate's relative imports work.
    plugin = Path(__file__).resolve().parents[1]
    name = '_hermes_safeagents_gate_cli'
    if name not in sys.modules:
        spec = importlib.util.spec_from_file_location(name, plugin / '__init__.py',
                                                      submodule_search_locations=[str(plugin)])
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        spec.loader.exec_module(module)
    return importlib.import_module(f'{name}.gate.state')


def _render(value) -> list:
    return json.dumps(value, sort_keys=True, indent=2).splitlines()


def main(argv=None, root=None) -> int:
    parser = argparse.ArgumentParser(description='Owner command for the security gate\'s files.')
    sub = parser.add_subparsers(dest='command', required=True)
    sub.add_parser('init', help='create missing files with defaults and accept the current files')
    accept = sub.add_parser('accept', help='show changes made outside the gate and accept them')
    accept.add_argument('--yes', action='store_true', help='accept without asking')
    confirm = sub.add_parser('confirm-cron', help='give an existing cron job the owner\'s authority')
    confirm.add_argument('job_id')
    args = parser.parse_args(argv)
    state = _state_module()
    store = state.GateState(root or state.DEFAULT_ROOT)

    if args.command == 'init':
        store.init()
        print(f'Gate files ready in {store.root} (mode: {store.load().mode}).')
        return 0
    if args.command == 'accept':
        changes = store.pending_changes()
        if not changes:
            print('No changes to accept.')
            return 0
        for name, (accepted, current) in changes.items():
            print(f'--- {name} (accepted)\n+++ {name} (on disk)')
            for line in difflib.unified_diff(_render(accepted), _render(current), lineterm='', n=2):
                if not line.startswith(('---', '+++')):
                    print(line)
        if not args.yes and input('Accept these changes? [y/N] ').strip().lower() != 'y':
            print('Nothing accepted.')
            return 1
        store.accept()
        print('Accepted.')
        return 0
    if args.command == 'confirm-cron':
        store.set_cron_authority(args.job_id, {'source': 'owner-confirmed', 'chat': None, 'effects': None})
        print(f'Cron job {args.job_id} now carries the owner\'s confirmation.')
        return 0
    return 2


if __name__ == '__main__':
    raise SystemExit(main())
