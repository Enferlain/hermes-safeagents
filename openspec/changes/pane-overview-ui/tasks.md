# Tasks

- [x] 1.1 Tab shell (Overview / Details), with the tab kept across reopen, and width tracking by ResizeObserver with a narrow fallback.
- [x] 1.2 Overview component on `/overview`: validator, coverage header, headline numbers, 24 h strip, needs-you cards and rows, conversation turns, protection list, footer.
- [x] 1.3 Guarded label and follow-up actions that mirror the Details tab's freshness and health checks.
- [x] 1.4 Node tests: validator, layouts, Watching rules, null rendering, action guards, failure, tab persistence. Legacy tests pinned to the Details tab.
- [x] 1.5 Headless Chromium screenshots of the real plugin.js at 240, 340, 680 and 1280 px, light and dark, for quiet, flagged and degraded data. Fixes applied (clock wrap, pill squash at 240 px).
- [x] 1.6 Docs and CHANGELOG. `scripts/check.py` passes, and a Sonnet review runs before the commit.
