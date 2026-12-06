## ADDED Requirements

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
