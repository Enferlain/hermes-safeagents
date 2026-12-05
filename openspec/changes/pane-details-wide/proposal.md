# Proposal

## Why

The owner compared the built pane with mockups 4 (Details tab) and 8 (wide dock).
- **Details** still opened on the old text-heavy panel.
- **The wide layout** stacked this conversation under today's sessions, where the mockup puts it in a full-width table.

## What Changes

- **Details tab, mockup 4 order:**
  1. a Protection layers card (Observation, Guard, Live judge, Scanner, Enforcement), each with a one-line detail;
  2. verdict score bars for the current managed run (PASS, WARN, FLAG, BLOCK*; BLOCK* is captioned as a block-level score);
  3. an inline Replay row;
  4. audit tiles;
  5. one **Diagnostics & exact wording** fold holding the health groups, the per-component diagnostics and the Guard and Judge evidence.

  Findings, follow-ups and activity, with all-session filters and raw inspection, stay below under **Findings & activity**. Every guard and handler is unchanged. Raw route diagnostics stay inside the fold.
- **Wide Overview, mockup 8 order:**
  1. a headline band with "N of M layers healthy";
  2. Needs you beside Sessions today;
  3. a full-width **Live · this conversation** table: time, tool, target, the pinned finding's title, and a tag or status.
- **Session cards** show a strip of their newest calls. Amber marks a pinned finding, red an error or Hermes block. The backend adds `strip` to each `sessions_today` entry.

## Capabilities

### Modified Capabilities
- `pane-ui`

## Impact

- `desktop/plugin.js` and `overview.py` (`strip`), with tests.
- Legacy UI tests were updated for the new section order. Folded text is now read after the fold is opened. Their safety assertions are unchanged.
- Nothing is installed.
