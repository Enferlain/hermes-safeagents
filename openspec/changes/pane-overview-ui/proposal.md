# Proposal

## Why

The pane is almost all text. It works for debugging, but it is not good for everyday use (bead hermes-safeagents-5k9; concept mockups linked there). `GET /overview` (change `pane-overview`) now gives a ready-to-draw projection. The pane should draw it as an at-a-glance view, and keep the existing detailed panel one click away.

## What Changes

- **Two tabs: Overview (default) and Details.** Details is the existing panel, unchanged in behaviour and guards. The chosen tab survives closing and reopening the pane. It is module state, not stored anywhere.
- **The Overview tab draws `/overview`:**
  - coverage word plus layer dots;
  - three headline numbers: calls today, need you, block-level;
  - a 24-hour activity strip, with hours that had findings marked;
  - open findings as cards with post-hoc labels (Expected / Unwanted) and a follow-up toggle;
  - this conversation's tool calls grouped by turn;
  - the protection layers.
- **Layout follows the pane's own width.** It has three layouts: narrow (under 420 px, or when the width is unknown), medium (two columns) and wide (a headline band and two columns). Colours come from Hermes `--ui-*` theme variables, with fallbacks.
- **Honesty rules carry over:**
  - "Watching" appears only for the backend's `watching` state, and only while the data is fresh. Data older than 60 s reads "Coverage unknown".
  - Unknown counts show "—", never zero.
  - The headline says "block-level", never "blocked".
  - Labels are captioned as annotations that change nothing that already ran.
- **Label and follow-up actions are refused (disabled, and no REST call) unless:**
  - the live status lists the finding as open and reviewable;
  - the attention records are healthy;
  - the review subsystem is not unhealthy;
  - the status is fresh;
  - and, for follow-up, the stored follow-up state matches.

  These are the same facts the Details tab checks.

## Capabilities

### New Capabilities
- `pane-ui`

## Impact

`desktop/plugin.js` and its Node tests only. The backend is unchanged. Nothing is installed or deployed. Installing the UI half on Windows needs owner approval.
