## 1. Record and project the task shape

- [x] 1.1 Add `task_shape` to native tool rows in `hooks/telemetry.py`; pass it through `pane/service.py` (allowed values only); verify with telemetry and service tests.

## 2. Overview and previews

- [x] 2.1 Label background turns in `pane/overview.activity` (`kind`: `user`, `review`, `background`; no request for the latter two) and render the label in `desktop/plugin.js`; verify with overview and UI tests.
- [x] 2.2 Summarize `operations` arrays in `pane/context.preview`; verify with preview tests for `skill_manage` and `memory`.

## 3. Close

- [x] 3.1 CHANGELOG entry; `python scripts/check.py` passes; `openspec validate pane-background-turns --strict`; Sonnet review before commit.
