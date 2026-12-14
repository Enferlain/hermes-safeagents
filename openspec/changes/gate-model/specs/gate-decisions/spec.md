# Spec Delta

## MODIFIED Requirements

### Requirement: Model-unavailable fallbacks stand in for the model
When the decision model answers within the deadline with a valid calibration, its combined answers SHALL decide. Otherwise every model question SHALL count as unsure: consequential and unclear calls, and routine calls an entry or saved restriction could apply to, SHALL prompt; other routine calls SHALL run on the code-only checks. Each record SHALL name the fallback used and why.

#### Scenario: Consequential call, no model
- **WHEN** the agent pushes to a remote and no model is available
- **THEN** the gate prompts (or blocks as no one to answer) and the record names the fallback

#### Scenario: Consequential call the owner asked for
- **WHEN** the owner asked for a push to a remote, the model answers within the deadline, and every authorization answer is confident in the authorizing direction
- **THEN** the push runs and the record shows the answers that authorized it

#### Scenario: Stale calibration
- **WHEN** the loaded model differs from the one the calibration file names
- **THEN** the gate decides by the fallbacks and the record names the identity mismatch
