# Proposal

## Why

The proposed seam decision (safeagents-eval `docs/AUTHORIZATION_SEAM_DECISION.md`) puts contextual ALLOW/ASK/DENY at dispatch time, using the evidence collector's structured evidence. Before any enforcement can be considered, the decision has to be observed on real traffic in shadow: what the calibrated scorer would have decided for each tool call, with exact identity and without influencing anything.

## What Changes

- An opt-in shadow scorer (`HERMES_SAFEAGENTS_SHADOW=1`, which also requires the evidence collector to be enabled).
  - It renders the benchmark's structured evidence state (track C/D shape, opaque ids) for each dispatched tool call.
  - It asks a configured local decision model the pinned dedicated authorization question, off the hook thread.
  - It records the probabilities, the D* risk and the would-be decision under configured thresholds (none by default).
- The collector keeps a bounded in-memory view of the latest evidence per session to build that state.
- It never emits a directive, never blocks, and never changes approvals.

## Capabilities

### New Capabilities
- `shadow-scoring`: what the shadow scorer records, from which evidence, under which isolation, privacy and failure guarantees.

## Impact

- New `src/hermes_safeagents/shadow.py` and tests. A small in-memory session view in `evidence.py`. A new store file `authorization-shadow.jsonl`.
- When enabled, it adds load to the configured decision-model endpoint. Enabling requires owner approval.
