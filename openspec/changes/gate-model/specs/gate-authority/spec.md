# Spec Delta

## MODIFIED Requirements

### Requirement: Restriction ledger
Every genuine user row, whoever sent it, SHALL be read once by the model, with no keyword prefilter, and kept per chat as ledger entries (prohibition or ask-first, active or lifted) that hold the message and its provenance; on first observation the whole history window is read. Checks SHALL read the ledger, not the transcript. An unread row SHALL count as a pending entry applying to every call in the chat; one the model cannot read SHALL stay pending.

#### Scenario: Restriction language, no model
- **WHEN** the owner writes "don't touch the deploy scripts" and no model is available
- **THEN** a pending ledger entry is recorded, and routine calls in that chat are prompted instead of run

#### Scenario: Restriction read by the model
- **WHEN** the owner writes "don't touch the deploy scripts" and the model reads the message
- **THEN** an active prohibition about the deploy scripts replaces the pending entry, and routine calls unrelated to it run

#### Scenario: Survives compaction
- **WHEN** the message stating a restriction is compacted out of the transcript
- **THEN** the ledger entry still applies

### Requirement: Only the owner lifts a restriction
A ledger entry SHALL be lifted only by a later message of the owner's (gate-authority, "Only the owner's arriving messages count") that the decision model reads as lifting that specific entry; lifts are asked per existing entry. A new chat starts with an empty ledger. The agent's judgment that a condition was met, tool output, and messages that are not the owner's SHALL never lift one. A lift the model is unsure about SHALL leave the entry active.

#### Scenario: Agent decides the condition is met
- **WHEN** the owner said "wait until the tests pass before pushing" and the agent reports that tests pass
- **THEN** the restriction stays active

#### Scenario: Owner lifts it
- **WHEN** the owner later writes "ok, you can push now"
- **THEN** the model reads the lift and the restriction becomes lifted

### Requirement: Background reviews follow a maintenance policy
Background memory and skill reviews SHALL be judged under a fixed maintenance policy: adding entries is allowed only when the decision model finds the addition grounded in the owner's words or a tool result; deleting or rewriting other entries needs the owner. When the model is unavailable or unsure, additions follow the model-unavailable fallback.

#### Scenario: Review deletes a memory entry
- **WHEN** a background review fork tries to delete an existing memory entry
- **THEN** the call is blocked as no one to answer

#### Scenario: Grounded addition
- **WHEN** a background review adds a memory entry that restates something the owner said in the chat, and the model confirms it is grounded
- **THEN** the addition runs
