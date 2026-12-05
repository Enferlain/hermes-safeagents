# Proposal

## Why

Hermes lets any pane shrink to 80 px wide or tall (`MIN_PANE_PX` in the desktop's pane-shell track model). Plugins can raise only the width floor. Docked under LLM Usage, the Security pane can therefore be 80 px tall, which leaves about 50 px of content under the tab strip. The width-aware Overview (`pane-overview-ui`) then shows a sliver of cramped text. The main sidebar's answer to the same problem is icons only. The pane should do the same.

## What Changes

- **The pane measures height as well as width.** Below 150 px wide it becomes a **rail**. Below 190 px tall it becomes a one-row **strip**. When both apply it becomes **tiny**. Otherwise the existing narrow, medium and wide layouts are used.
- **Rail:** a column of coverage icon, needs-you badge, calls today, block-level (only above zero), layer dots, and a vertical 24-hour strip. Words move into tooltips.
- **Strip:** one row. Coverage icon, needs-you badge and calls today come first. The coverage word, block-level, layer dots and the 24-hour chart appear as width allows.
- **Tiny:** the coverage icon and the needs-you badge only.
- **The needs-you badge opens a popover** (the SDK's Popover, as LLM Usage uses) with the same guarded finding cards as the Overview. So findings can be labelled from any size.
- **No tabs or Details in compact forms.** The chosen tab is kept for when the pane grows again.
- **The pane's requested minimum width drops from 240 px to Hermes's own 80 px floor**, so the rail is reachable.
- **Honesty rules carry over:**
  - unknown counts show "—";
  - stale data shows unknown coverage and unknown layers, and hides counts;
  - partial coverage keeps its own icon colour and its reason in the tooltip.

## Capabilities

### Modified Capabilities
- `pane-ui`

## Impact

`desktop/plugin.js` and its Node tests only. Nothing is installed.
