# Spec Delta

## MODIFIED Requirements

### Requirement: Exact identity and bounded evidence
Each row SHALL carry session, task, turn, tool_call and api_request ids from the dispatch. Evidence SHALL come only from the dispatching task's snapshot for the same request. Another request's snapshot MUST never be substituted, because it could hold later evidence or another provenance. Without the exact snapshot, the envelope has no snapshot rows, its provenance is `unknown`, and the gap is `session_snapshot: unavailable`. Evidence is bounded and redacted.

#### Scenario: No snapshot for the session
- **WHEN** a tool call arrives for a session and task with no recorded request snapshot
- **THEN** the row records a `no_snapshot` gap and the scorer still runs on the action alone

#### Scenario: Concurrent review fork
- **WHEN** a review fork of the same session has recorded a later snapshot
- **THEN** the parent's tool call is rendered from the parent's own snapshot, with `initiated_by: user` and no harness policy

#### Scenario: Dispatching request not recorded
- **WHEN** the task has snapshots, but none for the dispatching request
- **THEN** no snapshot rows are rendered, and the provenance is `unknown`

## ADDED Requirements

### Requirement: Redacted arguments
Tool arguments SHALL be redacted for credentials before they are rendered, queued or sent to any model:
- strings and keys, with the collector's patterns and straddle margin;
- whole values under credential-named keys, and argv items after credential flags;
- a second pass over the rendered JSON text.

Redaction is best effort.

#### Scenario: Token in a command
- **WHEN** a dispatched command contains a bearer token or an API key
- **THEN** neither the model request nor the shadow row contains it

#### Scenario: Structured secret
- **WHEN** arguments hold `{"password": "..."}` or `["--password", "..."]`
- **THEN** the value is rendered as a redaction marker

### Requirement: Redaction accounting
The envelope's `arguments_redacted` flag and the row's redaction count SHALL reflect only markers present in the rendered arguments. When redacted, the envelope's `arguments_sha256` SHALL be the collector's digest of the original arguments.

#### Scenario: Secret beyond the rendered head
- **WHEN** a secret lies only in argument text that is cut away
- **THEN** the envelope is not marked redacted, and it validates
