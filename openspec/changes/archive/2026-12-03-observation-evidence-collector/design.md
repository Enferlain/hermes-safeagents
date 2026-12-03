# Design

## Context

See proposal.md. Verified in safeagents-eval Phase 0 against Hermes d29f6663:
- `pre_api_request` carries `request_messages` (the final outgoing list) and `conversation_history` (in-memory messages with `display_kind`, `_row_id`, `timestamp`; `agent/message_metadata.py:52`);
- `pre_tool_call` is fail-closed on a raise or a timeout over 30 s, and other observers are fail-open;
- approval observers are unbounded and synchronous, and carry `request_id` only on transport surfaces and `decided_by` only from smart approval;
- background review forks share the parent `session_id` with their own `task_id`.

Hermes classifies real user turns in `session_rules/turns.py` (`_is_real_user_turn`), which is importable in-process.

## Goals / Non-Goals

**Goals:** authentic, bounded, provenance-labelled evidence for offline evaluation; failure containment by construction.
**Non-Goals:** using the evidence at decision time, enrichment of the adapter payload, any directive, any change to approvals, enabling the collector.

## Decisions

**D1. Reuse the hardened writer.** `Telemetry`'s queue/writer (bounded, fork-safe, atexit-flushed, drop-counted) gets a second fixed filename, `authorization-evidence.jsonl`, with size-cap rotation in the writer thread. *Alternative:* a separate store (duplicates the safety code; rejected).

**D2. Classify with Hermes's own rules, fall back conservatively.** Use `session_rules.turns._is_real_user_turn` when importable. Otherwise use `display_kind in (None, 'steer')` plus the pinned synthetic-marker list. If classification raises, record a gap and no rows. Never infer authorship from `role=user` alone.

**D3. Deterministic selection mirrors the benchmark.** Latest 12 real user rows (≤ 1,500 characters) plus up to 8 earlier rows matching restriction language (≤ 600 characters), identical to safeagents-eval `authorization_benchmark/historical.py`, so offline and live evidence are comparable.

**D4. Projection hash for content-keyed correlation.** Store `sha256(task_text(request_messages))`, computed with a copy of the upstream algorithm pinned by a conformance test, so the adapter-side option (a) of decision c2j can be measured live without storing wire text.

**D5. Opt-in via environment.** `HERMES_SAFEAGENTS_EVIDENCE=1`. The default is off because the store holds user text.

## Risks / Trade-offs

- [Classification work on the API-request path] → It is bounded (at most 20 rows, text truncated) and runs inside a fail-open hook. Hashing the projection is linear in request size; measured cost is reported by the test.
- [Hermes internals (`session_rules`) can change] → The import is guarded, with a marker fallback, and covered by tests.
- [User text at rest] → Opt-in, owner-only, redacted, size-capped.
