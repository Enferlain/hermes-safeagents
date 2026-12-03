# Tasks

## 1. Fixes

- [x] 1.1 Bounded canonical-order digest copy. Test: 40,000 large strings stay bounded; the digest equals the reference.
- [x] 1.2 Structural harness authorship and the `harness_prompt_unverified` gap. Tests: a pasted prompt in the session task, `/background`, delegation, and a fork whose own message is classified real.
- [x] 1.3 No substituted snapshots. Tests updated.
- [x] 1.4 Shadow argument redaction. Tests: model request, shadow row, straddling secret, contract validity.

## 2. Trial

- [x] 2.1 `hook_us`, `process` and `seq` on rows, and `task_shape` on snapshots. The report gains latency, dropped rows, provenance and coverage. Test included.
- [x] 2.2 `docs/COLLECTOR_TRIAL.md`, OBSERVATION.md and the CHANGELOG. `scripts/check.py` passes, and a Sonnet review runs before the commit.

## 3. Second review round

- [x] 3.1 Structured-secret redaction: whole values under strong and weak credential names, name/value pairs, flags, and shadow-only command patterns. Counts stay visible. Tests: leak shapes, plus secret-free arguments render unchanged.
- [x] 3.2 Exact Hermes fork composition and an observed parent for `harness`; all user-role rows scanned. The report gains the agent-log cross-check and `logs_unreadable`. The runbook gains a clean-tree gate and a limits section.
