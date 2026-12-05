# Proposal

## Why

The owner's feedback on the previous version raised three points:
- **The wide Needs you grid left empty space.** A third card sat alone on its row.
- **The bottom half of Details still used the old text rows.**
- **The numbers were confusing.** The Overview headline counted since midnight, Details' verdict bars counted the current SafeAgents run, and storage counts covered all time, each in its own unit.

## What Changes

- **Wide Needs you scrolls sideways.** It is one row of fixed-width cards with scroll snapping, swipe or Shift+wheel, and ◀ ▶ buttons. The pane still scrolls vertically.
- **One counting window for the everyday numbers.**
  - `/overview` `today.verdicts` gives SafeAgents verdict counts since local midnight. It uses the same records as `findings` and `block_level`, so the headline block-level count always equals BLOCK.
  - Details opens its numbers with **Today · since midnight**: tool calls (Hermes), SafeAgents verdicts (every scored model tool request, which can exceed tool calls), findings, and need you (any day). The verdict bars follow, with a caption explaining each unit.
  - The current-run Guard and Judge totals stay labelled inside the diagnostics fold.
  - Storage counts stay labelled as stored history.
- **Details findings become cards,** using the Overview's titles, explanations and previews when `/overview` lists the finding. Exact timestamps and all review, follow-up and inspection controls are kept.
- **Activity rows become compact one-line rows.**

## Capabilities

### Modified Capabilities
- `pane-ui`
- `pane-overview`

## Impact

- `overview.py` (`today.verdicts`) and `desktop/plugin.js`, with tests.
- Details reads `/overview` through the same query key as the Overview tab, so it uses one shared cache entry.
- Nothing is installed.
