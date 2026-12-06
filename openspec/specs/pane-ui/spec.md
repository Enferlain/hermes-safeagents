# pane-ui Specification

## Purpose

Defines how the Security pane draws the overview projection: Overview and Details tabs, honest wording for coverage and counts, guarded post-hoc labels, and a layout that follows the pane width.

## Requirements

### Requirement: Overview and Details tabs
The Security pane SHALL open on an Overview tab drawn from `GET /overview`. It SHALL offer a Details tab containing the existing detailed panel, with that panel's behaviour and guards unchanged. The chosen tab SHALL persist across closing and reopening the pane, without being written to storage.

#### Scenario: Default tab
- **WHEN** the pane opens for the first time
- **THEN** the Overview tab is shown and `/overview` is queried

#### Scenario: Overview unavailable
- **WHEN** the `/overview` request fails
- **THEN** the tab says the overview is unavailable and offers a link to Details

### Requirement: Honest overview rendering
The Overview tab SHALL show "Watching" only when the backend state is `watching` and the overview is at most 60 s old. Otherwise it SHALL show the corresponding non-watching wording with the backend's reason. Unknown counts SHALL render as "—", never as zero. The headline SHALL say "block-level", never "blocked".

#### Scenario: Partial coverage
- **WHEN** the state is `partly_watching`
- **THEN** the header reads "Partly watching" with the reason, and the word "Watching" does not appear on its own

#### Scenario: Missing records
- **WHEN** `today`, `activity` and `needs_you.count` are null
- **THEN** the numbers show "—", and the sections say the records are unavailable

### Requirement: Guarded post-hoc labels
Label and follow-up controls on the Overview tab SHALL be disabled, and SHALL make no REST call, unless all of these hold:
- the live status lists the finding as an open, reviewable attention event;
- attention records are healthy;
- the review subsystem is not unhealthy;
- the status is fresh;
- for follow-up, the stored follow-up state matches what is shown.

Labels SHALL be captioned as annotations that change nothing that already ran.

#### Scenario: Finding no longer open
- **WHEN** the status attention events no longer include the finding
- **THEN** Expected and Unwanted are disabled, and invoking them sends nothing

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

### Requirement: Compact forms stay honest and actionable
In the rail, strip and tiny forms:
- every word SHALL be available as a tooltip or accessible name;
- unknown counts SHALL show "—";
- stale data SHALL show unknown coverage and unknown layers, with counts hidden;
- the needs-you badge SHALL open a popover containing the same guarded finding cards as the Overview.

#### Scenario: Labelling from the rail
- **WHEN** the pane is a rail and a finding needs the owner
- **THEN** the badge opens a popover with the finding card, and its label buttons follow the same guards as the full Overview

### Requirement: Details summary
The Details tab SHALL open on, in this order:
1. a protection layers card;
2. verdict totals for the current managed run;
3. the Replay controls;
4. the audit counts;
5. one collapsed diagnostics fold, holding component health, raw diagnostics and the Guard and Judge evidence.

Findings, follow-ups and activity SHALL follow, with their existing guards. Raw route diagnostics SHALL appear only inside the fold.

#### Scenario: Not covered with a routing diagnostic
- **WHEN** the observation state carries a raw routing diagnostic
- **THEN** the layers card shows "Not covered" with a fixed description, and the diagnostic text appears only after opening the fold

### Requirement: Wide overview sections
The wide Overview SHALL show a headline band with the healthy layer count, then Needs you beside Sessions today, then a full-width table of this conversation's newest calls. The table rows SHALL show time, tool, target, the pinned finding's title, and its tag or the call status.

#### Scenario: Pinned finding in the live table
- **WHEN** a finding is pinned to a call in this conversation
- **THEN** that row is highlighted and shows the finding's title and tag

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

### Requirement: Flagged line on finding cards
Finding cards SHALL show the flagged line, with the flagged part highlighted, and say how it is known: SafeAgents' reason, or a re-check with the installed rules. When no match is known, the card SHALL keep the command preview.

#### Scenario: No match known
- **WHEN** a finding has no match
- **THEN** the card shows the command preview as before

### Requirement: One design on both tabs
Both tabs SHALL draw protection layers from the same backend list with the same words. Findings SHALL use the same card and the same label row (Expected, Unwanted, Can't tell, follow-up) on both tabs. Labelling SHALL show at once on both tabs and roll back if the save fails. Details SHALL show no "not correlated" or "unassociated" claims, and no duplicate review wording.

#### Scenario: Labelling in Details
- **WHEN** the owner labels a finding in Details
- **THEN** the label shows as selected at once, and the save runs in the background
