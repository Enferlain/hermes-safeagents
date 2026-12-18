# Spec Delta

## MODIFIED Requirements

### Requirement: Order of checks
Code SHALL apply oversight and prohibitions, mandatory approvals (including pending restrictions), eligible grants and always rules covering every effect, then fixed routine allowances, in that order. Restrictions apply even to routine calls. Exact once retains its scope and cannot lift prohibitions. The classifier SHALL judge remaining calls including unclear ones, subject to autonomous-run limits and block memory.

#### Scenario: Routine edit under a never rule
- **WHEN** the rules file says `never: edit /repo/config.py` and the agent makes a routine edit to it
- **THEN** the call is blocked as prohibited, not run

#### Scenario: Grant does not beat a prohibition
- **WHEN** a session grant matches a call that a `never` rule also matches
- **THEN** the call is blocked as prohibited

#### Scenario: Routine call under a pending entry
- **WHEN** the chat's ledger holds a pending entry and the agent reads an ordinary file
- **THEN** the call is prompted, not run

#### Scenario: Routine call with no possible restriction
- **WHEN** an existing routine allowance applies with no conflicting controls
- **THEN** no classifier request is needed

### Requirement: Model-unavailable fallbacks stand in for the model
Code SHALL require approval for failure, unresolved restrictions or ineligible ALLOW. It SHALL distinguish failure from ASK in records and block if the owner cannot be reached. Observe mode SHALL issue no directive.

#### Scenario: Consequential call, no model
- **WHEN** the agent pushes to a remote and no model is available
- **THEN** the gate prompts (or blocks as no one to answer) and the record names the fallback

## ADDED Requirements

### Requirement: Apply classifier judgments
Code SHALL map DENY to BLOCK with a reason subject to existing missing-authorization limits, ASK to PROMPT and eligible ALLOW to RUN. A chat-based ALLOW SHALL require fresh authority, sufficient evidence and no unresolved material effects. The gate SHALL verify the result still belongs to this action and authority state.

#### Scenario: Direct call with unconfirmed freshness
- **WHEN** the classifier returns ALLOW based on chat messages but pending input cannot be checked
- **THEN** the gate records the verdict and requires approval or blocks if unreachable

#### Scenario: Authorized consequential action
- **WHEN** fresh owner authority covers the action, all material effects are accounted for, no stronger control applies and the classifier returns ALLOW
- **THEN** the gate decides RUN

#### Scenario: Unknown payload
- **WHEN** the classifier allows a command whose material payload is unavailable
- **THEN** code requires approval and the call stays outside routine allowances
