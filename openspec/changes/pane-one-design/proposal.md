# Proposal

## Why

An audit of both tabs found three groups of problems.

**Out-of-sync facts:**
- Protection layers came from two sources, with different sets and words.
- Details said "Not correlated to a Hermes session" while the detail panel linked the conversation.
- Labelling was instant on the Overview and slow in Details, and only Details offered "Insufficient context".

**Mixed designs:**
- Only open findings got plain titles and matched lines, while labelled ones showed raw ids.
- Old review lines repeated the new captions.
- Activity rows and folds kept the old styling.

The owner asked for one design: anything old that still serves a purpose gets the new design.

## What Changes

- **One layer list.** `/overview.layers` lists observation, guard, judge, scanner, evidence and enforcement, each with a `word`. Both tabs draw it. The judge names a model only when its catalogue id and label agree. Details shows only the coverage word until the overview loads.
- **Facts for every finding.** `/overview.findings` gives every finding the review records list, open or labelled: its title, explanation, preview, match without the context lines, and session title. `needs_you.follow_ups` gives the follow-up count. The Overview's matches are computed for all listed findings.
- **One label row.** Expected, Unwanted, Can't tell (insufficient context) and the follow-up bookmark, on both tabs, with the selected label marked and a "Labelled … / Label it afterwards" caption. Details labels instantly too, saving in the background with a rollback on failure.
- **Details findings are Overview-style cards.** Each has a title and tag; tool, time and conversation; the flagged line; the explanation; the label row; the full call; and one Technical details fold holding identities, the recorded status, signals, scores and event IDs. The raw capture sits beside each event's actions.
- **Removed:**
  - the stale "not correlated" and "unassociated" lines;
  - the duplicated "Judge: …" and "Annotation only" lines;
  - the nested "Technical identity" toggle;
  - the duplicate "Findings & activity" heading;
  - the old live-judge and status-line renderers.
- **Restyled:** activity rows become one line (time, tool, source, outcome) with the same label row when reviewable. Selects, buttons, dividers, headings and the Guard and Judge counts use the new styles. The Needs-you heading shows "any day" and the follow-up count.

## Capabilities

### Modified Capabilities
- `pane-ui`
- `pane-overview`

## Impact

- `overview.py`, `service.py` and `plugin.js`, with tests.
- Legacy UI tests are rewritten for the new markup; their safety assertions are kept. The live-judge identity rules move to backend tests.
- It needs a `hermes serve` restart.
