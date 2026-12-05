# Proposal

## Why

The concept mockups (bead hermes-safeagents-5k9) were useful at a glance because they showed:
- what each call targeted: the command or path;
- which request started each turn;
- which call a finding belonged to;
- today's sessions.

`/overview` carried none of that, so the built pane listed only tool names. Most of it already exists locally:
- Hermes's own `state.db` holds each tool call's arguments, keyed by call id, plus session titles and the user's messages;
- the SafeAgents journal stores each finding's arguments.

## What Changes

- **New `context.py`: read-only, bounded reads of `state.db`.**
  - For one session: up to 400 assistant rows and 200 user rows. Titles for up to 50 sessions.
  - It returns:
    - previews keyed by tool call id;
    - turn request lines: the first line of typed user messages, with `display_kind` NULL, and compaction and memory wire text excluded;
    - session titles.
  - Every string is cut, credential-redacted (the shadow scorer's patterns and key-name rules) and cut again. Previews are at most 120 characters; request lines at most 80.
  - `HERMES_SAFEAGENTS_PREVIEWS=0` turns all of it off.
- **`/overview` gains new fields:**
  - `target` on activity calls and needs-you items;
  - `request` on turns;
  - `finding` on a call when a finding is pinned to it;
  - `session_id`, `session_title` and `matched` on pinned needs-you items;
  - `sessions_today`;
  - `context` (`on` or `off`).
- **Matching stays conservative.** A finding is pinned to a call only when:
  - the tool is the same;
  - Hermes dispatched the call 2 s before to 15 s after the journal record;
  - both previews are known and equal;
  - the match is unique in both directions.

  Anything else stays unassociated.
- **Journal previews appear only in `/overview`.** `/events`, `/status` and the CLI report stay metadata-only. Their existing no-arguments tests are unchanged.
- **The pane shows the new fields:** a command line in cards and rows, the turn title, a tag on the pinned call, and session cards in the wide layout. The label buttons get ✓/✕ icons.

## Capabilities

### Modified Capabilities
- `pane-overview`

## Impact

- New `context.py`, plus changes to `overview.py`, `service.overview()` and `desktop/plugin.js`, with tests.
- **Privacy boundary:** the pane now shows short redacted argument previews and request lines, read from local Hermes data. Redaction is best effort.
- Nothing is recorded that wasn't recorded before, and nothing is deployed.
