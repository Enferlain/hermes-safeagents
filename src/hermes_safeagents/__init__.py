"""Security observation plugin. Native approval extension is not installed/enabled."""
import os
from pathlib import Path

from .hooks.evidence import EvidenceCollector, register_evidence
from .hooks.shadow import DEFAULT_URL, ShadowScorer, parse_thresholds, parse_tracks, register_shadow
from .hooks.telemetry import LOG, Telemetry, register_observers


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
        collector = EvidenceCollector(telemetry)
        register_evidence(ctx, collector)
        # Opt-in shadow scoring needs the collector; it never emits a directive.
        if os.environ.get('HERMES_SAFEAGENTS_SHADOW') == '1':
            try:
                scorer = ShadowScorer(collector, telemetry,
                                      url=os.environ.get('HERMES_SAFEAGENTS_SHADOW_URL', DEFAULT_URL),
                                      timeout=float(os.environ.get('HERMES_SAFEAGENTS_SHADOW_TIMEOUT', '5')),
                                      thresholds=parse_thresholds(os.environ.get('HERMES_SAFEAGENTS_SHADOW_THRESHOLDS')),
                                      thresholds_c=parse_thresholds(os.environ.get('HERMES_SAFEAGENTS_SHADOW_THRESHOLDS_C')),
                                      tracks=parse_tracks(os.environ.get('HERMES_SAFEAGENTS_SHADOW_TRACKS')),
                                      dry_run=os.environ.get('HERMES_SAFEAGENTS_SHADOW_DRY_RUN') == '1')
            except ValueError as exc:
                LOG.warning('Shadow scoring disabled: %s', exc)
            else:
                register_shadow(ctx, scorer)
