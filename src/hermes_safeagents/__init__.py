"""Security observation plugin. Native approval extension is not installed/enabled."""
import os
from pathlib import Path

from .gate import bridge as gate_bridge
from .gate import hook as gate_hook
from .hooks.evidence import EvidenceCollector, redact, register_evidence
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
    # The gate's mode comes from its own owner-only config, never from the environment; off by default.
    gate_mode = gate_hook.configured_mode()
    collector = None
    # Opt-in: the evidence store holds redacted user text, so it is off unless explicitly enabled.
    if os.environ.get('HERMES_SAFEAGENTS_EVIDENCE') == '1':
        collector = EvidenceCollector(telemetry, injection_plugins=gate_bridge.injection_plugins)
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
    if gate_mode != 'off':
        if collector is None:
            # The gate needs the collector's in-memory authority evidence (arrivals, restrictions,
            # freshness), not the evidence store: rows are dropped unless evidence is enabled.
            collector = EvidenceCollector(_GateOnly(telemetry), injection_plugins=gate_bridge.injection_plugins)
            register_evidence(ctx, collector)
        gate_hook.register(ctx, telemetry, collector, redact=redact)


class _GateOnly:
    """Telemetry for a collector that serves only the gate: evidence rows are not stored."""

    def __init__(self, telemetry):
        self._telemetry = telemetry

    def append_evidence(self, row):
        return None
