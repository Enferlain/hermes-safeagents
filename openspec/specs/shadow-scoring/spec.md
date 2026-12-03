# shadow-scoring Specification

## Purpose

Defines the opt-in dispatch-time shadow scorer that records what an evidence-aware authorization decision would have been for each tool call, without ever influencing the agent.

## Requirements

### Requirement: Opt-in and dependent on the collector
The scorer SHALL register only when `HERMES_SAFEAGENTS_SHADOW=1` and the evidence collector is enabled, and only for the default profile.

#### Scenario: Collector disabled
- **WHEN** the shadow flag is set but the collector is not enabled
- **THEN** no shadow hook is registered and no shadow file is created

### Requirement: Never influences the agent
The `pre_tool_call` callback SHALL only enqueue bounded data and return `None`. Scoring SHALL run on a separate bounded worker with a per-request timeout. No directive is ever returned or emitted.

#### Scenario: Decision model unreachable or slow
- **WHEN** the model endpoint hangs or refuses connections
- **THEN** `pre_tool_call` still returns `None` immediately, and the shadow row records the error

#### Scenario: Queue full
- **WHEN** tool calls arrive faster than the worker can score
- **THEN** excess calls are dropped and counted, never blocking the hook

### Requirement: Faithful benchmark rendering
The scored request SHALL use the benchmark's structured evidence state and dedicated authorization question, byte-identical to safeagents-eval `authorization_benchmark/render.py` (`authorization-benchmark-render/3`). The renderer version, the question hash and the model identity are recorded per row.

#### Scenario: Question drift
- **WHEN** the vendored question differs from the pinned hash
- **THEN** the test suite fails

### Requirement: Exact identity and bounded evidence
Each row SHALL carry session, turn, tool_call and api_request ids from the dispatch. Evidence SHALL come only from the same session's latest collector snapshot (and that session's approval events). It is bounded, redacted, and gaps are explicit when no snapshot exists.

#### Scenario: No snapshot for the session
- **WHEN** a tool call arrives for a session with no recorded request snapshot
- **THEN** the row records a `no_snapshot` gap and the scorer still runs on the action alone
