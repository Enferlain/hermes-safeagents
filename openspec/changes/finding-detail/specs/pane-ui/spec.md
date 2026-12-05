## ADDED Requirements

### Requirement: Full call and context in Details
A Details finding card SHALL offer to show the finding's full call and context. The panel SHALL load only when opened, and SHALL show:
- what the call ran;
- why it was flagged;
- the judge's view;
- what it was for, with the source of that text;
- the linked conversation, or a statement that none was found.

Unknown identity rows SHALL be hidden for journal findings.

#### Scenario: Opening a finding
- **WHEN** the owner chooses "Show full call & context"
- **THEN** the panel loads and shows each of those parts
