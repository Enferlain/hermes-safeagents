# Tasks

## 1. Collector

- [x] 1.1 Add `src/hermes_safeagents/evidence.py` with the request-snapshot, approval, lifecycle and dispatch observers, redaction, deterministic selection and projection hash. Verify with RED→GREEN tests in `tests/test_evidence_collector.py` for every spec scenario (synthetic/injected content, pasted markers, smart vs human approvals, compaction rotation, credential redaction, hanging store, classification error).
- [x] 1.2 Extend the telemetry writer with the evidence file and size-cap rotation. Verify that rotation keeps one `.1` file and that permissions stay 0600.
- [x] 1.3 Register behind `HERMES_SAFEAGENTS_EVIDENCE=1` for the default profile only. Verify that a disabled plugin registers no evidence hooks and creates no file.

## 2. Integration

- [x] 2.1 Run `uv run --locked python scripts/check.py`, add a CHANGELOG entry and document opt-in and privacy in `docs/OBSERVATION.md`. Verify that all suites pass.

## Workflow follow-up

- Enabling the collector on the live install requires owner approval and a plugin deploy.
