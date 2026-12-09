# Tasks

## 1. Set up the inventory

- [x] 1.1 Create `docs/GATE_INVENTORY.md` with the header (Hermes version, upstream commit, store path, date) and an empty cited-files table, add it to the `.gitignore` allowlist; verify `git status` shows it as untracked, not ignored.
- [x] 1.2 Record the baseline of real state the step must not change (mtimes of `~/.hermes/config.yaml`, `~/.hermes/.env`, `~/.hermes/plugins/hermes-safeagents/`); verify the values are noted in the scratchpad for task 5.2.

## 2. Tool calls and dispatch

- [x] 2.1 List the live tools and their argument shapes from the installed registry (built-in, MCP, plugin, skill tools), including how tool-search and connector-batch wrappers expose the underlying tool to `pre_tool_call`; verify each claim cites `file:line`.
- [x] 2.2 Inventory reusable checks: Hermes's dangerous-pattern detection, hard floors and smart approval inputs, and the SafeAgents scan/guard checks; record for each what it returns and whether the gate can call it without side effects; verify with `file:line`.
- [x] 2.3 List what Hermes does outside tool calls (background review, memory and skill saves, cron, outbound webhooks, safe-worker mode, other non-tool actions) and whether a plugin hook sees each; verify with `file:line`.
- [x] 2.4 Re-verify the dispatch points of Appendix A on this build: hook order relative to middleware and `modify`, `block` beating `approve`, hook timeout and suppression, where the human approval wait happens; verify each with `file:line` and mark confirmed or changed.
- [x] 2.5 For direct calls, wrapped calls (tool search, connector batches) and plugin-modified calls, answer explicitly whether any point (hook, middleware, executor) lets the gate check the final arguments before execution; record each path as checkable or outside enforcement (SECURITY_GATE.md §13); verify each answer with `file:line`.

## 3. Chats, identity and approvals

- [x] 3.1 Establish how a chat is followed across compaction and how subagent and fork calls link to their parent chat; cross-check against compaction links and task shapes in the evidence store (counts and field names only); verify with `file:line` and the record counts.
- [x] 3.2 Establish how user messages are stored and identified, including `/steer` rows and rows Hermes inserts in the user role; verify with `file:line` in `session_rules/turns.py` and `turn_context.py`.
- [x] 3.3 Establish what sender identity the gateway exposes to plugins, and how the owner can be told apart from other admitted users; verify with `file:line`.
- [x] 3.4 Establish how the gate can tell whether Hermes would really ask a human: interactive client, cron, unattended and single-query runs, detached forks, yolo (including `hermes -z`), the effective approval mode including hosted-room policy, and modes set to approve; trace each to the function that computes it; verify with `file:line` and the current setting values.
- [x] 3.5 Re-verify the approval points of Appendix A: `approve` reaching the human gate, `rule_key` storage (`plugin_rule:<key>`), session/always caches, `post_approval_response` fields, prompt timeout; and determine how leftover `plugin_rule` entries can be removed or whether a stable per-target `rule_key` is needed; verify with `file:line`.
- [x] 3.6 Determine how a plugin can tell the agent that a pane approval lets it retry (e.g. through `transform_tool_result`, a pre-request injection, or not at all); if source reading is ambiguous, confirm with an isolated probe per design decision 1; verify with `file:line` or the probe summary.

## 4. Paths and resolution

- [x] 4.1 Establish how session worktrees change the working directory and path resolution a tool call sees; verify with `file:line` in the worktree code.

## 5. Fold results into the design

- [x] 5.1 Give every inventory section its consequence (confirmed / changed / open); amend `docs/SECURITY_GATE.md` for each "changed" (Appendix A rewritten for this build) and add each "open" item to bead hermes-safeagents-2o9.2; verify no section lacks a consequence and `git diff docs/SECURITY_GATE.md` matches the "changed" list.
- [x] 5.2 Fill the cited-files table with sha256 of every cited file and confirm the installed build has not changed during the step; confirm the task 1.2 baseline is unchanged; verify by re-running the hash and mtime commands.
- [x] 5.3 Add a CHANGELOG entry and run `python scripts/check.py`; verify all suites pass and `openspec validate gate-inventory` passes.

## Workflow follow-up

- Review the inventory with the owner before archiving; then archive the change and close bead hermes-safeagents-2o9.1.
