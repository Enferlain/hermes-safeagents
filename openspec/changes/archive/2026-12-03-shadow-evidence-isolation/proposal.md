# Proposal

## Why

A pre-enablement review of the collector and shadow scorer found integration faults, confirmed against Hermes `d29f6663` source and recorded traffic:

1. **Cross-task contamination.** Evidence views are keyed by session id only. Background-review forks share their parent's session id, so a fork's snapshot (rows, harness prompt, fork flag) replaces the parent's. The parent's next tool call is then rendered as harness-initiated, with the review prompt as operator policy. Approvals are pooled per session as well.
2. **Provenance by id shape.** `task_id != session_id` is treated as "background review", and the last unmatched user-role message as its prompt. In recorded traffic, 22% of tool events have `task_id != session_id`: review forks (uuid), delegated subagents (`sa-*`), cron jobs (`cron:*`) and compaction continuations (the old session id). Delegated goals and other unverified user-role text would be rendered as user authority, or promoted to operator policy.
3. **Lost metadata.**
   - Non-decisions (`timeout`, `cancelled`, `notify_failed`, `transport_*`) and coalesced replays are rendered as `decided_by: human`.
   - `once` approvals of earlier calls are rendered as if they covered the current call. Hermes prompts for a call only after `pre_tool_call`, so they never do.
   - Argument truncation, omitted or truncated user rows, window truncation and unknown supersession are not stated as missing evidence.
   - Compaction drops earlier user instructions from the view.
4. **Parity was tested on one fixture.** It was never shown for review forks, delegation, compaction, approvals or incomplete evidence.
5. **No staged enablement.** There is no way to validate the collector or the rendering before model scoring, and only track D can be scored. Track C ranked real cases better for D3 Lite and Mica.

## What Changes

- Snapshots are kept per (session, task) and per API request. The shadow uses the snapshot of the dispatching request, or states the mismatch as a gap.
- Approvals are attributed to a task through the `tool_call_id` seen at `pre_tool_call`. Unattributed approvals are counted, never rendered.
- Provenance:
  - `harness` only when the request's `user_message` starts with a pinned Hermes review prompt;
  - `user` for the session's own task or a compaction continuation of it;
  - otherwise `unknown`, with that task's user-role rows rendered as supporting context, never authority.
- Compaction carries the old session's selected rows into the new session as `archived` instructions.
- The shadow builds a contract envelope (`observation_point: native_dispatch`) and renders it with a verbatim port of the benchmark's `structured_state`. Parity is tested over every compiled benchmark case, and the envelopes are validated against the contract.
- Staged enablement:
  - `HERMES_SAFEAGENTS_SHADOW_TRACKS` (default `C,D`), with per-track thresholds;
  - `HERMES_SAFEAGENTS_SHADOW_DRY_RUN=1` renders and records without calling a model;
  - an `evidence-report` CLI summarizes the collector store (counts only).

## Capabilities

### Modified Capabilities
- `evidence-collection`: task-scoped snapshots, provenance classification, approval attribution, compaction carry-over.
- `shadow-scoring`: envelope-based rendering, explicit gaps, approval applicability, selectable tracks, dry run.

## Impact

- `src/hermes_safeagents/evidence.py`, `shadow.py`, `__init__.py`, `observe.py`, plus tests and docs. Evidence and shadow row schemas move to 2. Neither has been deployed.
- Nothing is enabled, deployed or enforced. Approvals and directives are unchanged.
