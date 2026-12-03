"""Security observation plugin. Native approval extension is not installed/enabled."""
import os
from pathlib import Path

from .evidence import EvidenceCollector, register_evidence
from .telemetry import Telemetry, register_observers


def register(ctx):
    from hermes_constants import get_hermes_home
    # The current trial belongs to default only. Never inherit its records across profiles.
    if Path(get_hermes_home()).resolve() != (Path.home() / '.hermes').resolve():
        return
    directory = Path.home() / '.hermes' / 'hermes-safeagents' / 'trial' / 'private-observation'
    telemetry = Telemetry(directory)
    register_observers(ctx, telemetry)
    # Opt-in: the evidence store holds redacted user text, so it is off unless explicitly enabled.
    if os.environ.get('HERMES_SAFEAGENTS_EVIDENCE') == '1':
        register_evidence(ctx, EvidenceCollector(telemetry))
