# pane-overview Specification

## Purpose

Defines the read-only overview projection the redesigned Security pane draws from: coverage, protection layers, today's counts, open findings with plain titles and template explanations, and session activity, with unknown values reported as null.

## Requirements

### Requirement: Overview projection
`GET /overview` SHALL return the coverage state, protection layers, today's counts with 24 hourly buckets, open findings and the session's activity grouped by turn. Everything SHALL be derived from the same records as `status` and `events`. Missing data SHALL be returned as `null`, never as an invented zero.

#### Scenario: Unverified run
- **WHEN** the route is observed but managed-run identity is unverified
- **THEN** the state is `partly_watching`, with a reason, never `watching`

#### Scenario: Missing journal
- **WHEN** no proxy journal exists
- **THEN** `today.findings` and `today.block_level` are `null`

#### Scenario: Unhealthy review store
- **WHEN** the review subsystem is unhealthy
- **THEN** `needs_you.count` is `null`

### Requirement: Plain titles and explanations
Each finding SHALL carry a title from the generated catalogue, the rule-reason table or the selfguard titles, in that order of specificity, with a readable form of the id as the fallback. Its one-line explanation SHALL come from fixed templates over recorded fields only. It SHALL never claim that a call was stopped while monitoring only observes.

#### Scenario: Block-level verdict while observing
- **WHEN** a journal verdict is `blocked` and enforcement is off
- **THEN** the explanation says the call was scored block-level and nothing was stopped

#### Scenario: Credential detector
- **WHEN** a finding's signal is `observation.credentials_exposed`
- **THEN** its title is "Possible credential-like value"

### Requirement: Redacted context previews
`GET /overview` SHALL include short previews of what listed calls and findings targeted, the first typed line of each turn's request, and session titles. They SHALL come only from data already stored locally. Each SHALL be cut, credential-redacted and cut again, and values under credential-named keys SHALL never be previewed.

#### Scenario: Bearer token in a command
- **WHEN** a call's command contains an `Authorization: Bearer` token
- **THEN** its preview shows the command with the token redacted

### Requirement: Preview boundary
`HERMES_SAFEAGENTS_PREVIEWS=0` SHALL disable all previews, requests and titles. `/events`, `/status` and the CLI report SHALL stay free of arguments.

#### Scenario: Previews disabled
- **WHEN** `HERMES_SAFEAGENTS_PREVIEWS=0`
- **THEN** `context` is `off`, and no targets, requests or titles are returned

### Requirement: Conservative finding-to-call matching
A finding SHALL be pinned to a Hermes call only when all of these hold:
- the tool is the same;
- the call was dispatched between 2 s before and 15 s after the journal record;
- both previews are known and equal;
- exactly one call matches the finding, and that call matches no other finding.

Otherwise the finding SHALL stay unassociated.

#### Scenario: Two candidate calls
- **WHEN** two calls of the same tool fall in the window
- **THEN** the finding is not pinned to either

### Requirement: Today's verdict counts
`GET /overview` SHALL report `today.verdicts` (passed, suspicious, flagged, blocked) since local midnight, from the same records as `findings` and `block_level`. It SHALL be `null` without a journal.

#### Scenario: No journal
- **WHEN** no proxy journal exists
- **THEN** `today.verdicts` is `null`

### Requirement: On-demand finding detail
`GET /finding/{id}` SHALL return, for one journal finding:
- the whole call, redacted and bounded;
- its detector signals;
- the judge's outcome and reason;
- the request it served;
- the linked Hermes conversation, when exactly one call with the same tool and identical arguments is found near the record's time.

It SHALL be unavailable when previews are off. It SHALL never contribute arguments to `/events` or `/status`.

#### Scenario: Private key in the arguments
- **WHEN** a finding's arguments contain a PEM private key
- **THEN** the returned call shows a redaction marker in place of the whole block, and the text after its END line stays visible

#### Scenario: Two sessions ran the same call
- **WHEN** two sessions have a call with the same tool and identical arguments in the window
- **THEN** no conversation is linked

### Requirement: Where a finding matched
For an open finding, `/overview` and `/finding/{id}` SHALL include where it matched, when that can be established: for an unfamiliar-host finding, the line with the host named in SafeAgents' reason; for a scanner finding, the location found by re-running the installed checks on the recorded call.

#### Scenario: Credential-named field
- **WHEN** the credential check matches a field name such as `merchantLocationKey`
- **THEN** the match reports that line and highlights `merchantLocationKey`

### Requirement: Redaction of match excerpts
Match excerpts SHALL be redacted, with PEM blocks blanked across lines before any line is shown. The matched text SHALL be exposed only when redaction leaves it unchanged. Re-check results SHALL carry the scanner version, and both hits and misses SHALL be recomputed when that version changes.

#### Scenario: Private key near a match
- **WHEN** a match lies within three lines of a private key
- **THEN** no line of the key body is shown

#### Scenario: The match is a secret
- **WHEN** the matched text is itself credential-like
- **THEN** only its redaction marker is highlighted, and the secret never appears

### Requirement: One protection layer list
`/overview.layers` SHALL list observation, guard, judge, scanner, evidence and enforcement. Each SHALL have a state and the word to display. The judge SHALL name a model only when its catalogue id and label agree, and otherwise say "Unknown model".

#### Scenario: Mismatched model label
- **WHEN** the judge reports id `qev` with label `D3 Lite`
- **THEN** the judge layer's word is "Unknown model"

### Requirement: Card facts for every listed finding
`/overview.findings` SHALL give each finding in the review records, open or labelled, its title, explanation, preview, match (without detail-panel context lines) and session title.

#### Scenario: A labelled finding
- **WHEN** a finding has already been labelled
- **THEN** it still has a plain title in `findings`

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
