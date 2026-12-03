# Tasks

## 1. Shadow scorer

- [x] 1.1 Keep a bounded per-session in-memory view (latest snapshot and recent approvals, LRU of 64 sessions) in the collector. Verify with tests for eviction and session isolation.
- [x] 1.2 Add `src/hermes_safeagents/shadow.py` (enqueue-only hook, bounded worker, timeout, vendored renderer and question with pinned hash, rows via the shared writer to `authorization-shadow.jsonl`). Verify with RED→GREEN tests for every spec scenario using a fake loopback decision server.
- [x] 1.3 Register behind `HERMES_SAFEAGENTS_SHADOW=1` plus the collector. Document it in `docs/OBSERVATION.md` and the CHANGELOG. Verify that `scripts/check.py` passes.
