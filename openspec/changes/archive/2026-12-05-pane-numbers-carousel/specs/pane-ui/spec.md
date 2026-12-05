## ADDED Requirements

### Requirement: One counting window for everyday numbers
The Overview headline and the Details Today summary SHALL count since local midnight, from the same records. The block-level headline SHALL equal the Details BLOCK count. Each number SHALL say what it counts:
- tool calls are Hermes calls;
- SafeAgents verdicts count every model tool request SafeAgents scored;
- need you counts open findings from any day.

Numbers from other windows SHALL be labelled with their window: the current managed run, or stored history.

#### Scenario: Same block-level everywhere
- **WHEN** one block-level verdict was journaled today
- **THEN** the Overview shows 1 block-level and Details shows BLOCK* 1

### Requirement: Sideways findings in the wide layout
In the wide layout, open findings SHALL scroll horizontally in a single row of cards, with arrow buttons, while the pane keeps its vertical scroll.

#### Scenario: More findings than fit
- **WHEN** four findings are open in a wide pane
- **THEN** they sit in one horizontally scrollable row with Previous and Next buttons
