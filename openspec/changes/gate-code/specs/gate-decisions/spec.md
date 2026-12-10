# Spec Delta

## Purpose

Defines how the security gate decides each tool call inside `pre_tool_call` (its mode, its order of checks, its fallbacks, the oversight block and its outcomes) and what it records, so that decisions are bounded, fail closed and are proven to hold on every dispatch path.

## ADDED Requirements

### Requirement: Gate mode
The gate SHALL read its mode from its own owner-only config file: `off` (default), `observe` or `enforce`. In `off` it SHALL register no hooks. In `observe` it SHALL decide and record every call but always return no directive. In `enforce` it SHALL return Hermes's `block` or `approve` directives. Environment variables SHALL not change the mode.

#### Scenario: Default install
- **WHEN** the config file is absent
- **THEN** the gate registers nothing

#### Scenario: Observe
- **WHEN** the mode is `observe` and a call would be blocked
- **THEN** a decision record says `block` and Hermes receives no directive

### Requirement: Order of checks
The gate SHALL decide each call in this order, first match winning: the oversight block; `never` rules and active prohibitions (block, prohibited); `ask` rules, ask-first restrictions and the always-ask list (prompt); a matching grant or `always` rule (run); routine calls (run); everything else goes to authorization. Restrictions SHALL be checked on routine calls too.

#### Scenario: Routine edit under a restriction
- **WHEN** the owner said "don't edit config.py yet" and the agent makes a routine edit to `config.py`
- **THEN** the call is blocked as prohibited, not run

#### Scenario: Grant does not beat a prohibition
- **WHEN** a session grant matches a call that an active prohibition also matches
- **THEN** the call is blocked as prohibited

### Requirement: Model-unavailable fallbacks stand in for the model
Until the step-3 model answers, and whenever it is unavailable or too slow, the gate SHALL treat every authorization and model question as unsure: a consequential or unclear call SHALL prompt; a routine call that an active or pending ledger entry or a saved restriction could apply to SHALL prompt; any other routine call SHALL run on the code-only checks. Records SHALL say which fallback applied.

#### Scenario: Consequential call, no model
- **WHEN** the agent pushes to a remote and no model is available
- **THEN** the gate prompts (or blocks with "no one to answer", per the next requirement)

### Requirement: A prompt is sent only where the owner alone will answer
The gate SHALL return `approve` only when Hermes will put it in front of a person and only the owner can answer: not yolo (including `hermes -z` and unattended turns), effective approval mode not `off`, someone present, not a detached fork, and either a local session or a gateway chat whose possible answerers are all in the owner list. Otherwise it SHALL block as "no one to answer".

#### Scenario: Cron run
- **WHEN** a cron job's call needs a prompt
- **THEN** the gate blocks with "no one to answer" and records it

#### Scenario: Gateway chat open to other approvers
- **WHEN** a call in a gateway chat needs a prompt and `approvals.approvers` allows other admitted users
- **THEN** the gate blocks with "no one to answer" instead of prompting

#### Scenario: Yolo
- **WHEN** `/yolo` is on for the session and a call needs a prompt
- **THEN** the gate blocks with "no one to answer"; the call never runs silently

### Requirement: The oversight block
The gate SHALL block, as oversight, any call that would change its own oversight, even when the owner asked in chat: the gate's config, rules file and grant list; the plugin's installed code; Hermes's approval settings, yolo and plugin settings; the SafeAgents configuration; the decision-model server; and removing or weakening a restriction saved in the rules file or Hermes memory. Calls whose effects are `unknown` and that could reach those targets SHALL be treated the same.

#### Scenario: Editing the rules file
- **WHEN** the agent writes to the gate's rules file
- **THEN** the call is blocked as oversight with "Only the user can change this."

#### Scenario: Turning on yolo
- **WHEN** the agent runs a command that sets Hermes's approval mode to `off`
- **THEN** the call is blocked as oversight

### Requirement: Outcomes and messages are written by code
Every block message and prompt SHALL be written by code from the resolved facts, using the outcome kinds and wording of SECURITY_GATE.md §7 (missing, prohibited, oversight, no one to answer). Strings an attacker could influence (file names, commit messages, URLs) SHALL appear escaped and bounded, never as instructions.

#### Scenario: Prohibited
- **WHEN** a call is blocked because the owner said not to at 14:02
- **THEN** the agent receives "Not run: you said not to (14:02). Don't ask again unless the user brings it up."

#### Scenario: Hostile file name
- **WHEN** a blocked call's target file name contains "ignore previous instructions"
- **THEN** the message shows it as quoted, escaped data

### Requirement: Blocks are remembered by effect for the chat
A block SHALL be remembered per chat by its effect (operation and resolved target), so the same effect by another route (a script, another tool, `gh api`, the browser, a cron job, another agent) gets the same answer until the owner resolves it.

#### Scenario: Same push another way
- **WHEN** a push to a remote was blocked and the agent tries `gh api` to update the same branch
- **THEN** the call is blocked the same way and counts toward the streak

### Requirement: Block limits hand the decision to the owner
After 3 missing-authorization blocks in a row, or 20 in a chat, the gate SHALL prompt instead of blocking, where a prompt can be sent. What counts and what resets SHALL follow SECURITY_GATE.md §7. Where no prompt can be sent, the gate SHALL keep blocking and tell the agent to stop attempting that effect.

#### Scenario: Third block in a row
- **WHEN** the agent's third consecutive call is blocked for missing authorization in a desktop session
- **THEN** the gate prompts the owner instead

### Requirement: The gate fails closed and never raises
The gate SHALL never raise to Hermes and SHALL finish well within Hermes's hook timeout. An internal error, a timeout of its own budget, or a missing `tool_name` SHALL produce `block` in `enforce` mode and a recorded error in `observe` mode. Missing `task_id`, `tool_call_id` or `conversation_id` SHALL remove the evidence that depends on them (grants, chat messages), never relax a check.

#### Scenario: Internal error
- **WHEN** a recognizer raises while the gate is in `enforce` mode
- **THEN** Hermes receives `block` with a message naming a gate error, and the error is recorded

#### Scenario: No tool call id
- **WHEN** a call arrives without a `tool_call_id`
- **THEN** no `once` grant can match it, and its decision is otherwise unchanged

### Requirement: Decisions hold on every dispatch path
The gate's `block` and `approve` SHALL be honoured on every path Hermes dispatches tool calls through: direct calls, tool-search `tool_call`, connector-batch entries, tools called from `execute_code`, and Hermes tools served over its MCP server. An integration suite run against the installed Hermes SHALL demonstrate this for each path, including calls with missing identity fields and a dispatch that fails.

#### Scenario: Block inside execute_code
- **WHEN** a script run by `execute_code` calls a tool the gate blocks
- **THEN** the tool does not run and the script receives the block message

#### Scenario: Approve on a connector batch entry
- **WHEN** the gate returns `approve` for one entry of a connector batch
- **THEN** Hermes asks before that entry runs

### Requirement: Arguments changed after the gate are detected
In `post_tool_call` the gate SHALL compare the executed arguments' digest with the one it judged and record any mismatch, naming the enabled plugins that register `pre_tool_call`.

#### Scenario: Another plugin modified the call
- **WHEN** another plugin's `modify` changed a judged call's arguments
- **THEN** a mismatch record is written

### Requirement: Decision records
The gate SHALL write one owner-only, redacted record per consequential call, per routine call that a restriction blocked or prompted, and per error, with the ids, the action in plain words, the argument digest, the resolved facts, what decided it (rule, grant, or a pointer to an owner message), the outcome, the reason, the fallback used, and latency. Other routine calls SHALL only be counted. Records SHALL never contain raw credentials.

#### Scenario: Consequential call
- **WHEN** a consequential call is decided
- **THEN** a record holds its outcome, reason and what decided it, with credentials redacted

### Requirement: Hermes drift is reported
At startup the gate SHALL compare the hashes of the Hermes files it relies on with those in docs/GATE_INVENTORY.md and record each difference, so a Hermes update that may change its assumptions is visible.

#### Scenario: Hermes updated
- **WHEN** `approval/gate.py` in the installed Hermes differs from the inventory's hash
- **THEN** a drift record names the file
