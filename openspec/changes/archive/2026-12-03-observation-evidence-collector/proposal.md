# Proposal

## Why

The offline authorization benchmark (safeagents-eval change `authorization-benchmark`) needs to know whether richer authorization evidence improves ALLOW/ASK/DENY decisions. Any later live seam (decision safeagents-eval-c2j) needs that evidence collected from native Hermes events, because approval decisions are not persisted anywhere today. Phase 0 (safeagents-eval `docs/AUTHORIZATION_EVIDENCE_FINDINGS.md`) established the viable public seams and the failure-containment constraints. This change adds the smallest observation-only collector on those seams.

## What Changes

- A new opt-in observer, disabled unless explicitly enabled, that records per API request (`pre_api_request`) a bounded, classified snapshot of authorization evidence:
  - the user-role projection hash the proxy will judge;
  - Hermes-classified real user rows (deterministic selection, redacted);
  - the harness-fork marker (`task_id != session_id`);
  - user-role wire text that is not a real user row (counted and hashed only).
- Persistence of the native approval decision stream (`pre/post_approval_*`) with surface, decider, pattern keys and the real granularity, plus compaction rotation links, session lifecycle and dispatch-time identity (`pre_tool_call`: tool, tool_call_id, argument hash; enqueue only).
- Writes reuse the hardened non-blocking telemetry writer: owner-only store, bounded queue, size-capped retention with one rotation. Observers never return a value, so nothing is injected and no directive is issued.
- Explicit missing-evidence records (unknown approval mode, events not emitted, classification unavailable).
- No change to enforcement, approvals, prompts, the judge or the proxy. Nothing is deployed or enabled by this change.

## Capabilities

### New Capabilities
- `evidence-collection`: what the observation-only authorization evidence collector records, when, with which isolation, privacy, retention and failure-containment guarantees.

### Modified Capabilities
- None.

## Impact

- New `src/hermes_safeagents/evidence.py`, registration in `__init__.py` behind an explicit opt-in, and tests in `tests/test_evidence_collector.py`.
- New store file `authorization-evidence.jsonl` (plus one rotated file) in the existing owner-only private observation directory, written only when enabled.
