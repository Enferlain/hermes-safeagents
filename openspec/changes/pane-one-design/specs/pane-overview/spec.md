## ADDED Requirements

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
