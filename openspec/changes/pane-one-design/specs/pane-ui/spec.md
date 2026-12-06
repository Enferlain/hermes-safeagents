## ADDED Requirements

### Requirement: One design on both tabs
Both tabs SHALL draw protection layers from the same backend list with the same words. Findings SHALL use the same card and the same label row (Expected, Unwanted, Can't tell, follow-up) on both tabs. Labelling SHALL show at once on both tabs and roll back if the save fails. Details SHALL show no "not correlated" or "unassociated" claims, and no duplicate review wording.

#### Scenario: Labelling in Details
- **WHEN** the owner labels a finding in Details
- **THEN** the label shows as selected at once, and the save runs in the background
