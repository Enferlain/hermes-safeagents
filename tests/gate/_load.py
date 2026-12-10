"""Load the plugin as a package under a test name, so gate modules use their relative imports."""
import importlib
import importlib.util
import sys
from pathlib import Path

PLUGIN = Path(__file__).resolve().parents[2] / 'src' / 'hermes_safeagents'
NAME = 'hsa_gate_under_test'


def package():
    if NAME not in sys.modules:
        spec = importlib.util.spec_from_file_location(NAME, PLUGIN / '__init__.py',
                                                      submodule_search_locations=[str(PLUGIN)])
        module = importlib.util.module_from_spec(spec)
        sys.modules[NAME] = module
        spec.loader.exec_module(module)
    return sys.modules[NAME]


def gate(name):
    package()
    return importlib.import_module(f'{NAME}.gate.{name}')
