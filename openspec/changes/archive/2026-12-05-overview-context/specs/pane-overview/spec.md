## ADDED Requirements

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
