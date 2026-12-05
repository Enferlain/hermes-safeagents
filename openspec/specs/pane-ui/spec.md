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
The Overview layout SHALL follow the pane's measured width: narrow below 420 px or when the width is unknown, medium below 860 px, and wide otherwise. Colours SHALL come from Hermes theme variables.

#### Scenario: No ResizeObserver
- **WHEN** the width cannot be measured
- **THEN** the narrow single-column layout is used
