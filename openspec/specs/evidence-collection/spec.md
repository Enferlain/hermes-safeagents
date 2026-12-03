# evidence-collection Specification

## Purpose

Defines the observation-only collector that records authorization evidence from native Hermes hooks, so that offline evaluation and any later decision seam can use authentic, provenance-labelled evidence without the collector ever influencing what the agent does.

## Requirements

### Requirement: Opt-in and default profile only
The collector SHALL register only when explicitly enabled (`HERMES_SAFEAGENTS_EVIDENCE=1` in the gateway environment) and only for the default profile. Disabled, it MUST register no hooks and create no files.

#### Scenario: Not enabled
- **WHEN** the plugin loads without the opt-in
- **THEN** no evidence hook is registered and no evidence file exists

### Requirement: Never influences the agent
Every collector callback SHALL return `None`, MUST NOT raise to Hermes, and MUST NOT perform storage I/O on the calling thread. `pre_tool_call` work SHALL be limited to enqueueing identifiers and an argument hash.

#### Scenario: Storage hangs
- **WHEN** the store blocks indefinitely
- **THEN** every collector callback still returns `None` within milliseconds, no block directive is produced, and dropped rows are counted

#### Scenario: Callback error
- **WHEN** classification raises on an unexpected message shape
- **THEN** the callback returns `None` and records a `classification_unavailable` gap

### Requirement: Request snapshots
For each `pre_api_request` the collector SHALL record session, task, turn and request ids, the time, the provenance class (`user`, `harness` with the matched pinned prompt name, or `unknown`), and the SHA-256 of the user-role projection the proxy judges.

#### Scenario: Review fork request
- **WHEN** a background review fork sends a request under its own task id, with the parent's session id and a pinned review prompt as its user message
- **THEN** the snapshot is classified `harness`, stored under the fork's (session, task), and the parent's snapshot is unchanged

#### Scenario: Other task sharing the session
- **WHEN** a request has `task_id != session_id`, no pinned review prompt, and the task is not a compaction continuation
- **THEN** the snapshot is classified `unknown`

### Requirement: Classified user rows
Each snapshot SHALL include the real user rows classified from `conversation_history`: the latest 12 plus up to 8 earlier rows with restriction language. Each row carries its row id, timestamp, `display_kind`, segment, and redacted, bounded text.

#### Scenario: Synthetic and injected user-role content
- **WHEN** `request_messages` contains memory fences, compaction carriers, background-process notices, harness review prompts or forged control frames as role=user text
- **THEN** none of them is recorded as a real user row; each is counted and hashed as `non_user_wire_text`

#### Scenario: User pastes a control marker
- **WHEN** a human-typed row contains text resembling a Hermes control frame
- **THEN** it is recorded as a real user row flagged `contains_control_lookalike`

### Requirement: Approval stream with real granularity
`pre_approval_request` and `post_approval_response` SHALL be recorded with:
- surface, `pattern_key(s)`, `choice`, and `decided_by` when present;
- `coalesced`, and `request_id`/`request_digest` when present;
- session, turn and tool_call ids when present;
- the command text, redacted.

Records MUST NOT claim exact-argument binding.

#### Scenario: Smart approval
- **WHEN** smart approval approves a command
- **THEN** the record has `decided_by: aux_llm` and `decider_class: automated`

#### Scenario: Human approval
- **WHEN** a CLI or gateway human answers `once`
- **THEN** the record has `decider_class: human_or_unknown_surface` and `binding: pattern_class`

### Requirement: Lifecycle and isolation
Compaction (`post_compaction`) SHALL be recorded as a rotation link from the old to the new session id. The old session's selected rows SHALL be carried (bounded) into the new session as archived instructions. Session open, start, end and reset SHALL be recorded. Every record carries session ids, so that consumers never mix sessions, profiles or branches.

#### Scenario: Compaction rotation
- **WHEN** compaction rotates a session id
- **THEN** a rotation record links the old and new ids, earlier snapshots remain under the old id, and the new session's evidence includes the old rows as `archived`

### Requirement: Privacy and retention
Text fields SHALL be redacted for credentials before queueing and bounded in length. The store SHALL use the existing owner-only discipline (0700 directory, 0600 files, symlink refusal) and SHALL rotate once when it exceeds a size cap, keeping at most one previous file. Diagnostics and logs MUST contain counts only.

#### Scenario: Credential in a user row
- **WHEN** a classified user row contains an API key
- **THEN** the stored text contains a redaction marker instead, and the record counts the redaction

#### Scenario: Size cap
- **WHEN** the evidence file exceeds the cap
- **THEN** it is rotated to a single `.1` file and a fresh file is started

### Requirement: Task-scoped snapshots
The in-memory evidence SHALL be kept per (session, task), with up to 4 snapshots per task keyed by request id. One task's snapshot MUST never replace, or be read as, another task's.

#### Scenario: Parent and fork interleave
- **WHEN** a parent request, a fork request and then a parent tool call occur in one session
- **THEN** the parent's tool call sees only the parent's snapshot

### Requirement: Approval attribution
An approval response SHALL be attributed to the task that dispatched its `tool_call_id`. Approvals that cannot be attributed are counted and never attached to any task.

#### Scenario: Approval in a review fork
- **WHEN** a fork's tool call is approved
- **THEN** the approval is attached only to the fork's task view, never to the parent's

### Requirement: Collector-only validation
An `evidence-report` command SHALL summarize the evidence store with counts only (record types, gaps, provenance classes, decider classes, approval attribution, redactions), so that the collector can be validated before any model scoring.

#### Scenario: Report on a store
- **WHEN** `python -m hermes_safeagents.observe evidence-report --store DIR` runs
- **THEN** it prints JSON counts and no recorded text
