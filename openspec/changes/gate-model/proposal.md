# Proposal

## Why

The unsandboxed Hermes agent needs a judgment about the proposed action in context. A command catalogue cannot tell whether “go ahead” covered this recipient, this content or this extra effect. The previous proposal also made one experimental question set part of the gate itself. That made every model comparison a redesign.

## What Changes

- Keep the existing deterministic controls and narrow allowances. Send remaining calls, including unfamiliar tools, to one replaceable classifier that interprets the action and authorization together.
- Configure the Hermes plugin's inference interface and local route in the gate's owner-approved settings. Preserve one security request and verdict contract across structured chat and native choices. The service owns model loading, routing and context reuse.
- Enforce restrictions, authority freshness, failures and prompt reachability in code. Compare verdicts separately from eligible outcomes.
- After the offline probe, support model observation in Hermes hooks with separate owner consent. Record what the gate would decide. Keep command catalogue expansion, deployment, model selection for enforcement and enforcement itself outside this change.

## Capabilities

### New Capabilities

- `gate-questions` defines the classifier interface, evidence, adapter behavior and records.
- `gate-calibration` defines comparison and qualification, including adapters without fitted thresholds.

### Modified Capabilities

- `gate-decisions` integrates classifier outcomes with existing checks and fallbacks.
- `gate-authority` processes pending restrictions and preserves owner-only lifts and autonomous-run limits.

## Impact

Changes will affect gate decision and hook code, the collector handoff, records, owner configuration and offline tests. Model serving and historical evaluation stay in safeagents-eval. The plugin stays off by default. Private records stay local. See [the security design](../../../docs/SECURITY_GATE.md) §§3–10 and Beads hermes-safeagents-2o9.3.
