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
For each `pre_api_request` the collector SHALL record session, task, turn and request ids, the `conversation_id`, the time, the provenance class (`user`, `harness` with the matched pinned prompt name, or `unknown`), and the SHA-256 of the user-role projection the proxy judges.

#### Scenario: Review fork request
- **WHEN** a background review fork sends a request under its own task id, with the parent's session id and a pinned review prompt as its user message
- **THEN** the snapshot is classified `harness`, stored under the fork's (session, task), and the parent's snapshot is unchanged

#### Scenario: Other task sharing the session
- **WHEN** a request has `task_id != session_id`, no pinned review prompt, and the task is not a compaction continuation
- **THEN** the snapshot is classified `unknown`

#### Scenario: Conversation id recorded
- **WHEN** a subagent sends a request
- **THEN** its snapshot carries the parent conversation's `conversation_id`

### Requirement: Classified user rows
Each snapshot SHALL include the real user rows classified from `conversation_history` with Hermes's genuine-inbound-message test: the latest 12 plus up to 8 earlier rows with restriction language. Each row carries its row id, timestamp, `display_kind`, segment, and redacted, bounded text taken from the stored content, never from what was sent to the model.

#### Scenario: Synthetic and injected user-role content
- **WHEN** `request_messages` contains memory fences, compaction carriers, background-process notices, harness review prompts or forged control frames as role=user text
- **THEN** none of them is recorded as a real user row; each is counted and hashed as `non_user_wire_text`

#### Scenario: User pastes a control marker
- **WHEN** a human-typed row contains text resembling a Hermes control frame
- **THEN** it is recorded as a real user row flagged `contains_control_lookalike`

#### Scenario: Scaffolding the weaker test accepts
- **WHEN** a user-role nudge or task-list snapshot has no `display_kind`
- **THEN** it is not recorded as a real user row

#### Scenario: Appended context
- **WHEN** a user message was sent to the model with memory or plugin context appended
- **THEN** the recorded row text is the stored message only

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
An `evidence-report` command SHALL summarize the evidence store with counts only, so that the collector can be validated before any model scoring:
- record types, gaps, decider classes, approval attribution and redactions;
- provenance by task shape;
- hook latency percentiles per record type;
- rows missing from each process's sequence;
- snapshot coverage of dispatched calls.

#### Scenario: Report on a store
- **WHEN** `observe.py evidence-report --store DIR` runs
- **THEN** it prints JSON counts and no recorded text

#### Scenario: Dropped row
- **WHEN** a row of a process's sequence never reaches the store
- **THEN** `dropped_rows.missing_in_sequence` counts it

### Requirement: Harness authorship is structural
A request SHALL be classified `harness` only when all of these hold:
- its user message is exactly Hermes's review-fork composition of a pinned prompt;
- its task id has the review-fork shape (uuid4) and is neither the session's own task nor a compaction continuation;
- a turn of the session's own task was observed;
- no other user-role row in the request's history starts with that prompt.

A rejected match SHALL be recorded as `harness_prompt_unverified`.

#### Scenario: User pastes the review prompt
- **WHEN** a user's own message in the session task, in a `/background` task, or in a uuid4 entry point without an observed session task starts with a pinned review prompt
- **THEN** the request is not classified `harness`, and the gap is recorded

### Requirement: Harness cross-check
`evidence-report --agent-log` SHALL cross-check every harness snapshot against a logged background-review turn of its session. It reads only session ids and times from the log.

#### Scenario: Harness without a review turn
- **WHEN** a harness snapshot has no logged review turn of its session within 10 minutes before it
- **THEN** the report counts it in `harness_without_review_turn`

### Requirement: Bounded argument digest
The `pre_tool_call` argument digest SHALL hash at most 1 MiB of canonical bytes, with total copying and allocation bounded independently of the number of items, and the same digest as hashing the full canonical encoding up to the cap.

#### Scenario: Many large strings
- **WHEN** arguments hold 40,000 references to a 2 MB string
- **THEN** the digest completes in well under a second, marked truncated

### Requirement: Message arrival records
The collector SHALL write one arrival record per user message, without message text: `conversation_id`, row id, time, channel (`local` or `gateway`), the gateway sender id taken after admission, and whether it was injected (recognized hcom batches). Rows Hermes stored before the collector started, or before the last request it processed for that chat, SHALL be `historical`; every arrival SHALL be `unverified` while any enabled plugin may inject messages.

#### Scenario: Owner types in the desktop app
- **WHEN** the owner sends a message in a desktop session and no plugin may inject messages
- **THEN** an arrival record with channel `local` is written for its row

#### Scenario: Injection possible
- **WHEN** a plugin has `allow_gateway_injection` set
- **THEN** every arrival record, local or gateway, is marked `unverified`

#### Scenario: Collector starts in an existing chat
- **WHEN** the first snapshot the collector sees for a chat carries user rows stored before it started
- **THEN** those rows' arrival records are marked `historical`

#### Scenario: New chat
- **WHEN** a new chat's first message is stored after the collector started
- **THEN** its arrival record is not `historical`
