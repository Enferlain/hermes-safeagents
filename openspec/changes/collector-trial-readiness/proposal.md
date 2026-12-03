# Proposal

## Why

A narrow pre-trial review asked for four checks before a collector-only trial:

1. **Unbounded digest copy.** `_args_digest` copied the whole argument structure, with each string capped at 1 MiB, before applying the byte cap. With up to 50,000 items that is up to about 50 GB of copying on the hook thread.
2. **Harness by content.** A task was classified `harness` from content alone: a user message starting with a pinned review prompt was enough. An authentic user pasting the prompt, or a `/background` task, could therefore be labelled harness.
3. **Snapshot fallback.** When the dispatching request had no snapshot, the shadow substituted the task's latest one. That snapshot could hold evidence from a later request, or another provenance, while the envelope claimed exact identity.
4. **Unredacted arguments.** Shadow tool arguments reached the renderer and the loopback model without credential redaction.

The owner also asked for a collector-only trial procedure covering rollback, hook latency, dropped records, provenance correctness and snapshot coverage, with the scorer kept disabled.

## What Changes

- The digest copy walks in canonical order and stops once the hashed prefix is decided. Total copying is bounded, and the digest is unchanged.
- `harness` additionally requires:
  - a uuid4 task id (Hermes's review-fork shape) that is neither the session's own task nor its compaction continuation;
  - an observed turn of the session's own task;
  - the exact message Hermes composes for a review fork;
  - no other user-role row in the history starting with the prompt.

  A rejected match is recorded as `harness_prompt_unverified`. The report cross-checks harness snapshots against logged review turns.
- No snapshot is ever substituted. Without the dispatching request's own snapshot, the evidence has no rows, its provenance is unknown, and the gap is `session_snapshot: unavailable`.
- Shadow arguments are redacted before rendering, queueing or transmission:
  - strings and keys, with the collector's patterns and straddle margin;
  - credential-named keys and flags;
  - a second pass over the rendered JSON text.

  The flag and count come from the rendered output.
- Trial instrumentation, counts only:
  - per-row `hook_us` (callback start to row queued);
  - per-process `process` and `seq`, so missing sequence numbers show dropped rows;
  - `task_shape` on snapshots.

  `evidence-report` adds latency percentiles, dropped rows, provenance by task shape and snapshot coverage.
- `docs/COLLECTOR_TRIAL.md`: the deploy, check and rollback procedure. Nothing is executed by this change.

## Capabilities

### Modified Capabilities
- `evidence-collection`: bounded digest copy, structural harness authorship, trial instrumentation.
- `shadow-scoring`: no substituted snapshots, redacted arguments.

## Impact

`evidence.py`, `shadow.py`, tests and docs. The scorer stays disabled. Nothing is deployed, enabled or restarted.
