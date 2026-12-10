# Spec Delta

## MODIFIED Requirements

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

## ADDED Requirements

### Requirement: Message arrival records
The collector SHALL write one arrival record per user message, without message text: `conversation_id`, row id, time, channel (`local` or `gateway`), the gateway sender id taken after admission, and whether it was injected (gateway `internal` events, hcom batches). Rows Hermes stored before the collector started, or before the last request it processed for that chat, SHALL be `historical`; local rows SHALL be `unverified` while any enabled plugin can inject into local sessions.

#### Scenario: Owner types in the desktop app
- **WHEN** the owner sends a message in a desktop session and no plugin may inject messages
- **THEN** an arrival record with channel `local` is written for its row

#### Scenario: Gateway plugin injection
- **WHEN** a plugin's injected message starts a gateway turn
- **THEN** its arrival record says it was injected and names no owner sender

#### Scenario: Injection possible
- **WHEN** a plugin has `allow_gateway_injection` set
- **THEN** local arrival records are marked `unverified`

#### Scenario: Collector starts in an existing chat
- **WHEN** the first snapshot the collector sees for a chat carries user rows stored before it started
- **THEN** those rows' arrival records are marked `historical`

#### Scenario: New chat
- **WHEN** a new chat's first message is stored after the collector started
- **THEN** its arrival record is not `historical`
