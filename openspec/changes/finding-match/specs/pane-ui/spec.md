## ADDED Requirements

### Requirement: Flagged line on finding cards
Finding cards SHALL show the flagged line, with the flagged part highlighted, and say how it is known: SafeAgents' reason, or a re-check with the installed rules. When no match is known, the card SHALL keep the command preview.

#### Scenario: No match known
- **WHEN** a finding has no match
- **THEN** the card shows the command preview as before
