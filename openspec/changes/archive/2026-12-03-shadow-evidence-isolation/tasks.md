# Tasks

## 1. Collector

- [x] 1.1 Key in-memory snapshots by (session, task) and api_request_id. Add regression tests for fork, parent and concurrent-request isolation.
- [x] 1.2 Classify provenance from pinned review prompts and the compaction ancestry. Add regression tests for cron, delegation and uuid tasks without a prompt.
- [x] 1.3 Attribute approvals by tool_call_id and count unattributed ones. Add regression tests.
- [x] 1.4 Carry compaction rows into the new session as archived. Add regression tests.

## 2. Shadow

- [x] 2.1 Build the contract envelope and render it with the ported `structured_state`. Add a parity test over every compiled benchmark case (C and D), and validate fixture envelopes with the contract.
- [x] 2.2 Approval applicability and explicit gaps. Add regression tests.
- [x] 2.3 Selectable tracks (C, D), per-track thresholds and dry run. Add tests.

## 3. Validation and docs

- [x] 3.1 Add the `evidence-report` CLI (counts only), with a test.
- [x] 3.2 Update `docs/OBSERVATION.md` and the CHANGELOG. `scripts/check.py` passes, and a Sonnet review runs before the commit.
