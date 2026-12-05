## MODIFIED Requirements

### Requirement: Width-aware layout
The Overview layout SHALL follow the pane's measured size:
- a rail below 150 px wide;
- a one-row strip below 190 px tall;
- tiny (coverage icon and needs-you badge only) when both apply;
- otherwise narrow below 420 px or when the width is unknown, medium below 860 px, and wide above that.

The pane SHALL request only Hermes's 80 px minimum width. Colours SHALL come from Hermes theme variables. Compact forms SHALL show no tabs. They SHALL keep the chosen tab for when the pane grows again.

#### Scenario: No ResizeObserver
- **WHEN** the size cannot be measured
- **THEN** the narrow single-column layout is used

#### Scenario: Docked short under another pane
- **WHEN** the pane is under 190 px tall
- **THEN** a single row shows the coverage icon, the needs-you badge and, as width allows, calls, block-level, layers and the 24-hour chart

## ADDED Requirements

### Requirement: Compact forms stay honest and actionable
In the rail, strip and tiny forms:
- every word SHALL be available as a tooltip or accessible name;
- unknown counts SHALL show "—";
- stale data SHALL show unknown coverage and unknown layers, with counts hidden;
- the needs-you badge SHALL open a popover containing the same guarded finding cards as the Overview.

#### Scenario: Labelling from the rail
- **WHEN** the pane is a rail and a finding needs the owner
- **THEN** the badge opens a popover with the finding card, and its label buttons follow the same guards as the full Overview
