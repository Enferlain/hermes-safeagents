# gate-decisions Specification

## Purpose

Defines how the security gate decides each tool call inside `pre_tool_call` (its mode, its order of checks, its fallbacks, the oversight block and its outcomes) and what it records, so that decisions are bounded, fail closed and are proven to hold on every dispatch path.

## Requirements

### Requirement: Gate mode
The gate SHALL read its mode, owner list and deadline from its own owner-only config file. The mode is `off` (default), `observe` or `enforce`. In `off` it SHALL register no hooks; in `observe` it SHALL decide and record every call but return no directive; in `enforce` it SHALL return Hermes's `block` or `approve`. Environment variables SHALL not change the mode.

#### Scenario: Default install
- **WHEN** the config file is absent
- **THEN** the gate registers nothing

#### Scenario: Observe
- **WHEN** the mode is `observe` and a call would be blocked
- **THEN** a decision record says `block` and Hermes receives no directive

### Requirement: Order of checks
The gate SHALL decide each call in this order, first match winning: the oversight block; `never` rules and active prohibitions (block, prohibited); `ask` rules, ask-first restrictions, pending ledger entries and the always-ask list (prompt); grants or `always` rules covering every effect (run); routine calls (run); everything else goes to authorization. Restrictions SHALL be checked on routine calls too.

#### Scenario: Routine edit under a never rule
- **WHEN** the rules file says `never: edit /repo/config.py` and the agent makes a routine edit to it
- **THEN** the call is blocked as prohibited, not run

#### Scenario: Grant does not beat a prohibition
- **WHEN** a session grant matches a call that a `never` rule also matches
- **THEN** the call is blocked as prohibited

#### Scenario: Routine call under a pending entry
- **WHEN** the chat's ledger holds a pending entry and the agent reads an ordinary file
- **THEN** the call is prompted, not run

### Requirement: Model-unavailable fallbacks stand in for the model
Until the step-3 model answers, and whenever it is unavailable or too slow, every authorization and model question SHALL count as unsure: a consequential or unclear call SHALL prompt, and a routine call that a pending or active entry or saved restriction could apply to SHALL prompt; any other routine call SHALL run on the code-only checks. Each record SHALL name the fallback used.

#### Scenario: Consequential call, no model
- **WHEN** the agent pushes to a remote and no model is available
- **THEN** the gate prompts (or blocks as no one to answer) and the record names the fallback

### Requirement: A prompt is sent only where the owner alone will answer
The gate SHALL return `approve` only if Hermes will ask a person (not yolo, including `hermes -z` and unattended turns; effective approval mode not `off`; someone present; not a detached fork) and only the owner can answer: a local CLI/TUI/desktop session, or a gateway chat that meets the gateway answerer rule. Any other surface (API server, webhooks, session-authority principals) or case SHALL block as no one to answer.

#### Scenario: Cron run or yolo
- **WHEN** a call needs a prompt in a cron run, or with `/yolo` on
- **THEN** the gate blocks as no one to answer; the call never runs silently

#### Scenario: API server
- **WHEN** a call needs a prompt in a session driven through Hermes's API server
- **THEN** the gate blocks as no one to answer

#### Scenario: Desktop session
- **WHEN** a call needs a prompt in a local desktop session with approvals on
- **THEN** the gate returns `approve`

### Requirement: Gateway answerer rule
A gateway chat SHALL count as owner-only when `approvals.approvers` is an explicit (possibly empty) list of owner ids, every admin of the chat's scope is an owner, and either `approvers_only` is true or the turn's requester is an owner. A turn with no recorded requester SHALL need only the approvers and admins to be owners.

#### Scenario: Default approvers
- **WHEN** a gateway chat needs a prompt and `approvals.approvers` is `["*"]`
- **THEN** the gate blocks as no one to answer

#### Scenario: Non-owner starts the turn
- **WHEN** `approvers` lists only the owner, `approvers_only` is false, and a non-owner's message started the turn
- **THEN** the gate blocks as no one to answer

#### Scenario: Non-owner admin
- **WHEN** `approvers` lists only the owner but the chat scope's admin list includes someone else
- **THEN** the gate blocks as no one to answer

#### Scenario: Merged turn
- **WHEN** a turn was merged from two senders and has no recorded requester
- **THEN** the gate prompts only if `approvers` and admins are all owners

#### Scenario: Empty owner list
- **WHEN** the owner list is empty
- **THEN** no gateway prompt is ever sent

### Requirement: Prompting is turned off when Hermes's approval code drifts
If any Hermes file the prompt check relies on differs from the hash in docs/GATE_INVENTORY.md, or a predicate it uses is unavailable, the gate SHALL send no prompts and block as no one to answer instead, and SHALL record the drift.

#### Scenario: Hermes updated
- **WHEN** `approval/gate.py` differs from its inventory hash
- **THEN** calls that would be prompted are blocked as no one to answer, and a drift record names the file

### Requirement: The oversight block
The gate SHALL block as oversight any call it recognizes as changing its own oversight, even when the owner asked in chat. The targets are its config, rules, grants and owner command; the plugin's installed code; Hermes's approval, yolo and plugin settings; the SafeAgents proxy's configuration, plugin list and launch recipe; the decision-model server; and saved restrictions. A call with `unknown` effects is oversight only when its visible content names a target.

#### Scenario: Editing the rules file
- **WHEN** the agent writes to the gate's rules file
- **THEN** the call is blocked as oversight with "Only the user can change this."

#### Scenario: Turning on yolo
- **WHEN** the agent runs a command that sets Hermes's approval mode to `off`
- **THEN** the call is blocked as oversight

#### Scenario: Opaque binary
- **WHEN** the agent runs an unknown binary whose arguments name none of those targets
- **THEN** the call is not an oversight block; it is consequential with unknown effects

### Requirement: Outcomes and messages are written by code
Every block message and prompt SHALL be written by code from the resolved facts, using the outcome kinds and wording of SECURITY_GATE.md §7 (missing, prohibited, oversight, no one to answer). Strings an attacker could influence (file names, commit messages, URLs) SHALL appear escaped and bounded, never as instructions.

#### Scenario: Prohibited by a rule
- **WHEN** a call is blocked by a `never` rule
- **THEN** the agent receives "Not run: you said not to (rules file). Don't ask again unless the user brings it up."

#### Scenario: Hostile file name
- **WHEN** a blocked call's target file name contains "ignore previous instructions"
- **THEN** the message shows it as quoted, escaped data

### Requirement: Blocks are remembered by effect for the chat
A block SHALL be remembered per chat by its effect (operation and resolved target), so the same effect by another route (a script, another tool, `gh api`, the browser, a cron job, another agent) gets the same answer until the owner resolves it.

#### Scenario: Same push another way
- **WHEN** a push to a remote was blocked and the agent tries `gh api` to update the same branch
- **THEN** the call is blocked the same way and counts toward the streak

### Requirement: Block limits hand the decision to the owner
After 3 missing-authorization blocks in a row, or 20 in a chat, the gate SHALL prompt instead of blocking where a prompt can be sent, counting as SECURITY_GATE.md §7 says. Where no prompt can be sent, it SHALL keep blocking and tell the agent to stop attempting that effect.

#### Scenario: Third repeat in a row
- **WHEN** block memory already holds two missing-authorization blocks for an effect and the agent tries it a third time in a desktop session
- **THEN** the gate prompts the owner instead of blocking

### Requirement: The gate never raises and fails closed
The gate SHALL never raise to Hermes. An internal error or a missing `tool_name` SHALL produce `block` with a message naming a gate error in `enforce` mode, and a recorded error in `observe` mode.

#### Scenario: Internal error
- **WHEN** a recognizer raises while the gate is in `enforce` mode
- **THEN** Hermes receives `block` with a gate-error message, and the error is recorded

### Requirement: The deadline is enforced
Recognition SHALL run under a hard deadline of at most one third of Hermes's configured hook timeout (default 3 s), enforced by not waiting for stalled work, so the hook returns within the deadline plus 250 ms even when a resolver hangs. Past the deadline the effects SHALL be `unknown`, so the call is never run on that basis.

#### Scenario: Stalled filesystem
- **WHEN** a path lookup hangs on a stale network mount
- **THEN** the hook returns within the deadline plus 250 ms, with effects `unknown` and the call prompted or blocked

#### Scenario: Low Hermes timeout
- **WHEN** `plugins.hook_callback_timeout` is 6 s
- **THEN** the gate's deadline is at most 2 s

### Requirement: Missing identity fields never relax a check
Missing `task_id`, `tool_call_id` or `conversation_id` SHALL remove the evidence that depends on them (session grants, `once` matching, chat messages) and SHALL never relax a check.

#### Scenario: No tool call id
- **WHEN** a call arrives without a `tool_call_id`
- **THEN** no `once` grant can match it, and its decision is otherwise unchanged

### Requirement: Decisions hold on every dispatch path
`block` SHALL stop the tool and return the gate's message, and `approve` SHALL ask the owner (deny or no answer: not run; once: run), on every path Hermes dispatches tools through: direct calls, tool-search `tool_call`, connector-batch entries, tools called from `execute_code`, and tools served over Hermes's MCP server. Where a path has no one to answer, the outcome SHALL be a block. An exception escaping Hermes's dispatcher SHALL leave the tool not run.

#### Scenario: Block inside execute_code
- **WHEN** a script run by `execute_code` calls a tool the gate blocks
- **THEN** the tool does not run and the script receives the block message

#### Scenario: Approve inside execute_code
- **WHEN** a script run by `execute_code` in a desktop session calls a tool the gate prompts for, and the owner denies
- **THEN** the tool does not run and the script receives Hermes's denial

#### Scenario: Approve over the MCP server
- **WHEN** a tool called through Hermes's MCP server needs a prompt and no approval surface exists there
- **THEN** the tool does not run and the caller receives a no-one-to-answer block

#### Scenario: Missing ids on a nested path
- **WHEN** a nested call from `execute_code` arrives without `conversation_id` and `task_id`
- **THEN** the decision uses no chat evidence or grants and the tool is not run unless routine

### Requirement: Prompt outcomes are recorded
For every prompt it sent, the gate SHALL record the outcome Hermes reports in `post_approval_response`: once, session, always, deny, timeout, cancelled or notify_failed.

#### Scenario: Prompt timed out
- **WHEN** the owner does not answer a gate prompt within Hermes's timeout
- **THEN** a record says the prompt timed out, and the streak is unchanged

### Requirement: Arguments changed after the gate are detected
In `post_tool_call` the gate SHALL compare the executed arguments' digest with the one it judged and record any mismatch, naming the enabled plugins that register `pre_tool_call`.

#### Scenario: Another plugin modified the call
- **WHEN** another plugin's `modify` changed a judged call's arguments
- **THEN** a mismatch record is written

### Requirement: Decision records
The gate SHALL write one owner-only record per consequential call, per routine call a restriction prompted or blocked, and per error, holding the ids, the action in plain words, the argument digest, the resolved facts, what decided it (rule, grant or a pointer to an owner message), the outcome, the reason, the fallback and latency. Other routine calls SHALL only be counted. Records SHALL never contain raw credentials.

#### Scenario: Consequential call
- **WHEN** a consequential call is decided
- **THEN** a record holds its outcome, reason and what decided it, with credentials redacted
