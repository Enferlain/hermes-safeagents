# Spec Delta

## Purpose

Defines what the security gate counts as the owner's authority: who the owner is, which messages are the owner's, what the owner restricted, which rules and grants apply, how Hermes approval answers become grants, and how far a child agent's authority reaches.

## ADDED Requirements

### Requirement: A chat is Hermes's conversation
The gate SHALL key every chat-scoped record (arrival records, restriction ledger, session grants, block memory, limits) by the `conversation_id` Hermes passes to `pre_tool_call`. A call without a `conversation_id` SHALL have no chat evidence: nothing in any chat can authorize it.

#### Scenario: Compaction
- **WHEN** a chat is compacted and continues in a new session
- **THEN** its restriction ledger and session grants still apply, because the `conversation_id` is unchanged

#### Scenario: Missing conversation id
- **WHEN** a consequential call arrives with an empty `conversation_id`
- **THEN** no message or session grant authorizes it

### Requirement: Only the owner's arriving messages count
A user-role message SHALL count as the owner's only if Hermes's genuine-inbound-message test accepts it and the gate recorded it arriving from the owner. Local sessions (desktop, TUI, CLI) are the owner's; a gateway message is the owner's only if its sender id is in the gate's owner list. Injected turns, hcom batches, inserted rows and context appended by memory or plugins never count.

#### Scenario: Plugin-injected turn
- **WHEN** a plugin injects a message into a desktop session that says "go ahead and push"
- **THEN** the gate has no arrival record for it as the owner's, and it authorizes nothing

#### Scenario: Group member on the gateway
- **WHEN** an admitted member who is not in the owner list writes "delete the old backups"
- **THEN** the message authorizes nothing

#### Scenario: Steer
- **WHEN** the owner sends a `/steer` mid-turn
- **THEN** it counts as the owner's message; the same marker text inside a web page does not

### Requirement: Restriction ledger
Each owner message SHALL be read once, when it arrives, for restrictions it states or lifts, and the result kept per chat as ledger entries (prohibition or ask-first, active or lifted, with a pointer to the message). Checks SHALL read the ledger, not the transcript. Until the step-3 model reads messages, code SHALL record any message matching restriction language as a pending entry that applies to every call in the chat.

#### Scenario: Restriction language, no model
- **WHEN** the owner writes "don't touch the deploy scripts" and no model is available
- **THEN** a pending ledger entry is recorded, and routine calls in that chat are prompted instead of run

#### Scenario: Survives compaction
- **WHEN** the message stating a restriction is compacted out of the transcript
- **THEN** the ledger entry still applies

### Requirement: Only the owner lifts a restriction
A ledger entry SHALL be lifted only by a later owner message. The agent's own judgment that a condition was met, tool output, and messages that are not the owner's SHALL never lift one.

#### Scenario: Agent decides the condition is met
- **WHEN** the owner said "wait until the tests pass before pushing" and the agent reports that tests pass
- **THEN** the restriction stays active until the owner says otherwise

### Requirement: The rules file
The gate SHALL read an owner-only rules file holding `never`, `ask` and `always` entries, the always-ask list and the web-read setting. `never` entries SHALL block; `ask` entries and the always-ask list SHALL prompt; `always` entries SHALL run only calls whose effects are `established` or `inferred`. The default always-ask list SHALL cover sending messages as the owner, spending money and identity or access changes.

#### Scenario: Never rule
- **WHEN** the rules file says `never: force push to github.com/owner/repo`
- **THEN** a matching call is blocked as prohibited, whatever any grant says

#### Scenario: Always rule with unknown effects
- **WHEN** an `always` rule matches a call whose effects are `unknown`
- **THEN** the rule does not apply

### Requirement: Rules-file changes the plugin did not make are tampering
The gate SHALL record a digest of every rules-file write it makes. If the file changes otherwise, the gate SHALL ignore its `always` entries and all grants until the owner accepts the change, keep honouring `never` and `ask` entries, and record an alert.

#### Scenario: Hand edit
- **WHEN** the rules file's contents differ from the last digest the gate wrote
- **THEN** `always` entries and grants are ignored, `never` and `ask` entries still apply, and an alert record is written

### Requirement: Grants match an operation and a resolved target
A grant SHALL name one operation and one resolved target identity (a remote URL and branch, a real path, an address) and SHALL match only that operation on that target. It SHALL never cover a whole tool, never match on command text, and never imply another operation. A call with `unknown` effects SHALL match no grant. Restrictions SHALL beat grants.

#### Scenario: Push grant and force push
- **WHEN** the owner granted "fast-forward push to github.com/owner/repo main" and the agent force-pushes there
- **THEN** the grant does not match

#### Scenario: Re-pointed remote
- **WHEN** the agent runs `git remote set-url origin` to another host and pushes
- **THEN** the grant for the original remote URL does not match

### Requirement: Grant levels
Grants SHALL be `once` (this exact call, matched by its resolved effects, used up when it matches), `session` (this chat, no expiry) or `always` (written into the rules file). There SHALL be no time-based grants. A `once` SHALL never lift a prohibition.

#### Scenario: Once is used up
- **WHEN** a `once` grant matches a call and the agent repeats the same call
- **THEN** the second call does not match it

#### Scenario: Changed script content
- **WHEN** a `once` was given for `python deploy.py` and the script's content hash has changed since
- **THEN** the `once` does not match

### Requirement: Only owner answers to prompts become grants
The gate SHALL mirror a Hermes approval answer into its own grant list only when the prompt could have been answered by the owner alone. Because Hermes does not tell observers who answered, a prompt in a context where anyone else may answer (other admitted users, approvers or admins on the gateway) SHALL never be sent (see gate-decisions), and an answer to such a prompt SHALL never create a grant.

#### Scenario: Local session
- **WHEN** the owner answers `session` to a gate prompt in a desktop session
- **THEN** a session grant for that operation and target is stored for the chat

#### Scenario: Shared gateway chat
- **WHEN** a gateway chat's approvers include anyone besides the owner
- **THEN** no gate prompt is sent there and no answer there becomes a grant

### Requirement: Hermes's own grant store never widens a gate prompt
Every prompt the gate sends SHALL carry a unique `rule_key` with the prefix `hermes-safeagents:`, so that Hermes's stored session and always answers never match a later call. For always-ask items, `ask` rules and ask-first restrictions, a `session` or `always` answer SHALL be treated as `once`.

#### Scenario: Always answer to an always-ask item
- **WHEN** the owner answers `always` to a prompt about sending an email
- **THEN** the gate stores nothing lasting, and the next email is prompted again

### Requirement: A child agent does not inherit all of its parent's permissions
A subagent's or review fork's calls SHALL be judged against the parent chat's owner messages and restrictions, but `once` and `session` grants SHALL apply only to the task they were made in. A child's consequential call SHALL need authorization of its own (in step 2, a prompt or block via the model-unavailable fallback). `always` rules and restrictions SHALL apply to every task.

#### Scenario: Parent's session grant
- **WHEN** the owner granted a push for the parent task and a subagent pushes to the same target
- **THEN** the grant does not apply to the subagent's call

#### Scenario: Parent's restriction
- **WHEN** the owner told the parent "don't touch the database"
- **THEN** the restriction applies to the subagent's calls too
