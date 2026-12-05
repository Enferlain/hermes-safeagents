## ADDED Requirements

### Requirement: Today's verdict counts
`GET /overview` SHALL report `today.verdicts` (passed, suspicious, flagged, blocked) since local midnight, from the same records as `findings` and `block_level`. It SHALL be `null` without a journal.

#### Scenario: No journal
- **WHEN** no proxy journal exists
- **THEN** `today.verdicts` is `null`
