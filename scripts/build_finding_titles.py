"""Generate src/hermes_safeagents/pane/finding_titles.json from the installed SafeAgents/atif-scan checks.

Run with the trial venv's Python (the one the managed proxy uses):

    ~/.hermes/hermes-safeagents/.venv-trial/bin/python -I scripts/build_finding_titles.py

The pane shows these titles instead of detector ids. Titles are the check authors' own CheckSpec
titles; nothing is invented. The file records the versions it was built from.
"""
import importlib.metadata
import json
import sys
from pathlib import Path

OUT = Path(__file__).resolve().parents[1] / 'src' / 'hermes_safeagents' / 'pane' / 'finding_titles.json'


def main():
    from safeagents.scan import Scanner
    engine = Scanner().engine
    titles = {}
    for group in vars(engine).values():  # checks, allowances and their ordering, whatever the container
        items = group.values() if isinstance(group, dict) else group if isinstance(group, (list, tuple)) else ()
        for check in items:
            spec = getattr(check, 'spec', None)
            if spec is not None and spec.title and not spec.id.startswith('expected.'):
                titles[spec.id] = {'title': spec.title, 'severity': spec.severity.name.lower()}
    data = {'built_from': {name: importlib.metadata.version(name) for name in ('safeagents', 'atif-scan')},
            'titles': dict(sorted(titles.items()))}
    OUT.write_text(json.dumps(data, indent=1, ensure_ascii=False) + '\n')
    print(f'{len(titles)} titles -> {OUT}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
