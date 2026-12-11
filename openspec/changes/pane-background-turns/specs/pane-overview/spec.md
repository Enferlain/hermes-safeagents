## ADDED Requirements

### Requirement: Background turns are labelled
The overview SHALL label a turn whose calls all ran in a Hermes background review fork as a background review, and a turn whose calls all ran in review, subagent or cron tasks as a background task, and SHALL attach no user request to either. Any other call, including a compaction continuation or a turn without a task id, SHALL count as the user's. The task's shape SHALL be recorded without text.

#### Scenario: Skill review after a turn
- **WHEN** Hermes's background review calls `skill_view` and `skill_manage` after the user's turn
- **THEN** the pane shows them under "Background review", not under the user's last message

#### Scenario: Compaction continuation
- **WHEN** the user's turn continues in a new session after compaction
- **THEN** its calls stay under the user's request

### Requirement: Previews of operation lists
A call whose arguments are an `operations` list SHALL be previewed as each operation's action with its skill name or memory target, redacted and cut like other previews.

#### Scenario: Skill patch
- **WHEN** `skill_manage` is called with one `patch` operation on skill `hermes-agent`
- **THEN** its preview reads `patch hermes-agent`
