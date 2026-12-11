## Why

The pane lists Hermes's background skill and memory reviews as if they answered the user's last message, and shows no target for them or for any `skill_manage` / `memory` call. Hermes runs review forks with persistence switched off (`agent/background_review.py`, `_session_db = None`), so their arguments never reach `state.db`, and `skill_manage` and `memory` now send an `operations` array the preview code does not read.

## What Changes

- Native tool rows record a text-free `task_shape`: `review` (Hermes's detached fork origin is `background_review`; a side question or a plugin fork is not), `subagent` (`sa-` task id), `cron` (`cron:`), `session`, `other` or `missing`. A uuid4 task id is not used: Hermes also gives one to any turn whose caller passed no task id.
- The overview labels a turn made only of review calls "Background review" (only of review, subagent or cron calls: "Background task") and attaches no user request to it. Background calls never share a group with the user's, even under one turn id. Every other shape, including compaction continuations, stays the user's.
- Previews summarize an `operations` array: each operation's action and its skill name or memory target.

## Capabilities

### Modified Capabilities
- `pane-overview`: turn labels and previews for operations arrays.

## Impact

`hooks/telemetry.py` (one new field on tool rows), `pane/service.py`, `pane/overview.py`, `pane/context.py`, `desktop/plugin.js`. No new text is recorded: the shape is derived from ids. Arguments of review-fork calls stay unavailable until another redacted source exists (the gate's records, step 4).
