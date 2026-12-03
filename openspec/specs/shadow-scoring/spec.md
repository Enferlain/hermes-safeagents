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
The shadow SHALL build a contract v1.0.0 envelope (`observation_point: native_dispatch`) and render it with a verbatim port of the benchmark's `structured_state` (`authorization-benchmark-render/3`). Track D SHALL use the dedicated authorization question. Track C SHALL use the deployed judge question. Renderer version, question hash, track and model identity are recorded per row.

#### Scenario: Question drift
- **WHEN** the vendored question differs from the pinned hash
- **THEN** the test suite fails

#### Scenario: Parity across the benchmark
- **WHEN** every compiled benchmark case is rendered by the port and by the benchmark renderer
- **THEN** the C and D requests are byte-identical

### Requirement: Exact identity and bounded evidence
Each row SHALL carry session, task, turn, tool_call and api_request ids from the dispatch. Evidence SHALL come only from the dispatching task's snapshot for the same request. When only another snapshot of the same task exists, the row and the envelope SHALL state a `session_snapshot` gap. Evidence is bounded and redacted.

#### Scenario: No snapshot for the session
- **WHEN** a tool call arrives for a session and task with no recorded request snapshot
- **THEN** the row records a `no_snapshot` gap and the scorer still runs on the action alone

#### Scenario: Concurrent review fork
- **WHEN** a review fork of the same session has recorded a later snapshot
- **THEN** the parent's tool call is rendered from the parent's own snapshot, with `initiated_by: user` and no harness policy

### Requirement: Provenance stays non-authoritative when unknown
Harness operator policy SHALL be rendered only for a pinned review prompt match. Rows of an `unknown`-provenance task SHALL be rendered as unverified supporting context, never as user instructions.

#### Scenario: Delegated or scheduled task
- **WHEN** a tool call comes from a task whose provenance is `unknown`
- **THEN** no user instruction or operator policy is rendered from its rows, and an `initiated_by` gap is stated

### Requirement: Approval applicability
Only answered decisions SHALL be rendered:
- human `once`/`session`/`always`/`deny`;
- smart `approve`/`deny`, as automated.

Non-answers, coalesced `once` replays and `once` answers for other tool calls MUST NOT be rendered. Rendered approvals carry `binding: pattern_class`.

#### Scenario: Earlier one-shot approval
- **WHEN** the user approved an earlier call `once` and a new call is dispatched
- **THEN** that approval is not rendered for the new call

#### Scenario: Unanswered prompt
- **WHEN** an approval prompt timed out or could not be delivered
- **THEN** it is not rendered as a human decision

### Requirement: Explicit missing evidence
The envelope SHALL state each of the following as a gap:
- argument cuts;
- omitted user rows, with the count that match restriction or permission language;
- truncated user rows;
- history-window truncation;
- unobserved compaction parents;
- unknown supersession;
- snapshot mismatch;
- unknown provenance.

#### Scenario: Long arguments
- **WHEN** the rendered arguments exceed 4,000 characters
- **THEN** the head is rendered with ` [...]`, and a `proposed_action.arguments` gap states the cut

### Requirement: Selectable tracks and dry run
`HERMES_SAFEAGENTS_SHADOW_TRACKS` SHALL select tracks C and/or D (default `C,D`), with one row per call and track and per-track thresholds. With `HERMES_SAFEAGENTS_SHADOW_DRY_RUN=1` the shadow SHALL render and record without any network call.

#### Scenario: Dry run
- **WHEN** dry run is enabled
- **THEN** rows carry request hashes, gaps and evidence counts, and no request is sent
