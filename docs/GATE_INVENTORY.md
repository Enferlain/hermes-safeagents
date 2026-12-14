# Security gate inventory (step 1)

Read-only inventory of the installed Hermes for the security gate ([SECURITY_GATE.md](SECURITY_GATE.md) §14.1). OpenSpec change `gate-inventory`, bead hermes-safeagents-2o9.1.

- **Hermes:** v0.23.6+3408.g1a7d439 (2026.9.24), upstream `1a7d4395`, home-manager unit `hermes-agent.service`.
- **Source read:** `/nix/store/c7jxxj0hs91bp2p01r6vb5y1rk251vz1-hermes-agent-0.0.0/lib/python3.14/site-packages` (the gateway's environment `2zv42r80…-hermes-agent-env` links to it). Paths below are relative to it.
- **Read on:** 2026-12-10.

Each section ends with its consequence for the gate: **confirmed** (SECURITY_GATE.md stands), **changed** (SECURITY_GATE.md amended in this change), or **open** (carried into step 2, bead hermes-safeagents-2o9.2).

## Summary

**Confirmed:** the dispatch order, `block` over `approve`, fail-closed hooks and timeouts, plugin approvals reaching the human gate, and the unique-`rule_key` grant design all hold on this build (sections 2, 9, 10). Hermes's shell-detection functions are pure and reusable (4). Plugin-modified arguments remain the one path the gate cannot check before execution, and no enabled plugin uses it today (3).

**Changed in SECURITY_GATE.md:**
- a chat is Hermes's `conversation_id`, which survives compaction and is inherited by subagents and forks (6; §5.1);
- what counts as your message: Hermes's strong user test, plus a sender recorded at arrival; plugin-injected turns, hcom messages and appended context never authorize (7, 8, 11; §5.2, §5.5);
- the retry note after a pane approval goes through `transform_tool_result` or `pre_llm_call`, never `inject_message` (11; §11);
- cron job scripts run without any hook, so editing one is never routine (5; §4.2);
- paths resolve against the session's terminal directory; non-local backends are unknown (12; §4.1);
- unattended turns count as yolo (9; §3); Appendix A rewritten for this build.

**Open for step 2** (bead hermes-safeagents-2o9.2): recognizers for wrapped `tool_call` and connector-batch entries; whether SafeAgents findings exist before `pre_tool_call`; a wider untrusted-source set than Hermes's wrapping; the collector recording `conversation_id` and using the strong user test; observing message arrival on desktop/TUI, where injected text is unmarked; recognising hcom batches.

## 1. Tools and argument shapes (task 2.1)

**Answer.** 38 built-in tool modules register **68 tools** (registry listing in an isolated process, task 2.1 probe). Real gateway traffic since 2026-12-04 used **30 distinct tools in 653 calls** (evidence store `tool_dispatch` rows, names only). The gate also sees plugin tools (LCM-X `lcm_*`, `recall`, `status`) and MCP tools (`mcp__<server>__<tool>`), which are not in the built-in registry.

Tools seen in traffic, with their argument names (**required** in bold):

| Tool (calls) | Arguments |
|---|---|
| `terminal` (245) | background, **command**, heartbeat, notify, persist_on_release, pty, timeout, workdir |
| `read_file` (80) | limit, offset, **path** |
| `execute_code` (74) | **code**, reset |
| `skill_view` (65) | file_path, **name** |
| `patch` (55) | **new_string**, **old_string**, **path**, replace_all |
| `skill_manage` (29) | **operations** |
| `memory` (20) | **operations**, **target** |
| `search_files` (16) | context, file_glob, limit, offset, order, output_mode, path, **pattern**, target |
| `write_file` (14) | **content**, **path** |
| `web_extract` (10) | char_limit, **urls** |
| `web_search` (7) | limit, **query** |
| `cronjob_manage` (3) | **action**, plus job fields incl. prompt, script, schedule, skills, enabled_toolsets, workdir, deliver, no_agent |
| `vision_analyze` (2) | **image_url**, **question**, region |
| `manage_catalog` (2), `manage_connections` (1) | action-shaped (`action`, items/connectors) |
| `browser_cdp` (1) | frame_id, **method**, params, target_id, timeout |
| `tool_search` (6), `tool_describe` (4) | search bridge (below) |
| plugin and MCP tools (17) | `lcm_*`, `recall`, `status`, three `mcp__…` tools |

Also registered and relevant to §4: `process_manage` (its `data` argument writes into a running process), `delegate_task`, `session_search`, `computer_use`, `browser_exec`, `browser_vault`, `discord`/`discord_admin`, `text_to_speech`, `image_generate`, `a2a_*`, `kanban_*`, and eleven desktop-UI tools.

**Wrapped calls.** The tool-search bridge (`tool_search`, `tool_describe`, `tool_call`; `tools/tool_search_catalog.py:18-21`) is peeled before any hook runs: `_unwrap_tool_search_call` (`agent/tool_executor.py:400-441`) replaces `tool_call` with the underlying tool and its arguments, after validating them against the deferred schema, so `pre_tool_call` sees the real tool. Two exceptions keep the wrapper:
- **connector batches** (`connectors__execute`, `tools/connectors/gateway/names.py:24`): hooks run once per entry inside the batch dispatcher (`tools/connectors/dispatch.py:50-53`);
- **parked MCP tools** not in the session's scope: the call reaches the hook as `tool_call` (`agent/tool_executor.py:421-424`).

**Nested calls.** Tools that `execute_code` calls from its sandbox are dispatched through `handle_function_call` (`tools/code_execution_rpc.py:31-34`), which fires `pre_tool_call` for each (`tools/calls.py:244-252`). The gate therefore sees both the `execute_code` call (with its code) and every tool the code calls. The same holds for Hermes tools exposed over its MCP server (`agent/transports/hermes_tools_mcp_server.py:114`).

**Consequence: confirmed, with open items.** §4.2's "any tool or argument shape the gate does not recognize" stands: 30 tools in real use, 68 built in, plus plugin and MCP tools that change at runtime. Open for step 2: recognizers for `tool_call` (parked MCP) and `connectors__execute` entries; `process_manage` `data` as "input sent into a running shell" (§4.1).

## 2. Dispatch order and hook behaviour (task 2.4)

Order of one tool call (`agent/tool_executor.py:772-855`, `688-760`):
1. Relay intercepts, then **tool request middleware** (may replace the arguments), then **tool execution middleware** (wraps the rest);
2. inside the innermost call: hosted-scope refusal, tool-scope block, then **`pre_tool_call` hooks** (`_pre_tool_block`, `:672-686`);
3. `modify` directives merged, pruned-argument check, Hermes guardrails (`agent._tool_guardrails.before_call`);
4. the tool runs. Hermes's own dangerous-command approvals and hard floors run inside the tool (`tools/approval.py`, `approval/`).

| Appendix A point | On this build | Evidence |
|---|---|---|
| Middleware wraps the dispatch containing `pre_tool_call`, so it runs first | **Confirmed.** Request and execution middleware, and Relay, run before the hooks; the hooks see their rewrites. | `agent/tool_executor.py:828-855` |
| Every `pre_tool_call` hook sees the original arguments; `modify` merged in registration order, last writer per key | **Confirmed.** Each hook receives the same `args`; `modify` partials are shallow-merged after the loop. | `hermes_cli/plugins.py:1311-1323` |
| `block` beats `approve` across plugins; a block message becomes the tool result | **Confirmed.** Precedence `block` > `approve` > none, not registration order; first valid `approve` wins. | `hermes_cli/plugins.py:1324-1341` |
| A raising or timed-out callback becomes a block | **Confirmed** (fail-closed only for `pre_tool_call`). | `hermes_cli/plugins_dispatch.py:60,303-322` |
| Timeout 30 s; suppressed 60 s afterwards; skipped while 3 abandoned workers run | **Confirmed.** `plugins.hook_callback_timeout` (default 30 s, clamped); 60 s suppression; cap of 3. | `hermes_cli/plugins.py:249-272`, `hermes_cli/plugins_dispatch.py:64-66,340-380` |
| The human approval wait happens after the hook returns | **Confirmed.** `approve` is resolved by `request_tool_approval` after `invoke_hook` has returned, outside the hook timeout. | `hermes_cli/plugins.py:1370-1398` |
| Without a `rule_key`, the grant is keyed by tool name | **Confirmed.** `rule_key=details.rule_key or tool_name`. | `hermes_cli/plugins.py:1388` |
| A failing approval gate blocks | **Confirmed.** Gate error, deny or timeout returns a block. | `hermes_cli/plugins.py:1389-1398` |

New on this build:
- `pre_tool_call` receives **`conversation_id`** and `api_request_id` besides task, session, turn and tool-call ids (`hermes_cli/plugins.py:1290-1293`). Relevant to following a chat (task 3.1).
- A **per-thread tool whitelist** blocks tools before any hook runs; background review and side questions use it (`hermes_cli/plugins.py:1301-1304`, `agent/background_review.py:1300-1334`).
- A middleware callback that raises is **skipped** and the chain continues (fail-open), unlike `pre_tool_call` (`hermes_cli/middleware.py:203-215`).

**Consequence: confirmed.** Appendix A's dispatch points hold on v0.23.6; the line references are updated in SECURITY_GATE.md (task 5.1).

## 3. Checking the final arguments before execution (task 2.5)

| Path | Can the gate check the final arguments before execution? | Why |
|---|---|---|
| Direct call | **Yes.** | The arguments the hook sees are those executed, unless another plugin returns `modify`. Middleware rewrites happen before the hook. |
| Wrapped call (`tool_call` via tool search) | **Yes.** | Unwrapped before middleware and hooks; the hook sees the underlying tool and arguments. |
| Connector batch entry | **Yes**, per entry. | Hooks run per entry in the batch dispatcher. |
| Parked MCP tool via `tool_call` | **Yes, but wrapped.** | The hook sees `tool_call` with the wrapped arguments; the gate must unwrap them itself. |
| Nested call from `execute_code` | **Yes.** | Each nested call fires its own hook. |
| **Plugin-modified call** | **No.** | `modify` partials are merged after every hook has run (`hermes_cli/plugins.py:1311-1323`, applied at `agent/tool_executor.py:721-722`); only Hermes's pruned-argument check and guardrails run between the merge and execution. No plugin hook or middleware sees the merged arguments before the tool runs; `post_tool_call` sees them afterwards. |

**Consequence: confirmed as an accepted limit (§13).** Plugin-modified calls are outside enforcement for the keys another plugin changes. The gate detects the case after the fact (digest in `post_tool_call`) and the pane lists enabled plugins that register `pre_tool_call`.

Enabled today (`hermes plugins list`): two plugins register `pre_tool_call`, this one and `hcom`, whose callback only enqueues and returns `None` (`~/.hermes/plugins/hcom/__init__.py:968-973`). No enabled plugin registers tool middleware or returns `modify`; the bundled plugins that can (`security-guidance`, `disk-cleanup`) are disabled. `hcom` does append other agents' messages to tool results through `transform_tool_result` (`:957-961`): that text is untrusted content inside a tool result.

## 4. Reusable checks (task 2.2)

| Check | What it returns | Usable by the gate without side effects? | Evidence |
|---|---|---|---|
| `detect_dangerous_command(command)` | `(is_dangerous, pattern_key, description)`; reports an incomplete scan when its parser budget runs out | **Yes.** Pure, bounded by `parser_budget`. The gate runs in the Hermes process, so it can import it. | `approval/detection/patterns.py:1845-1860`, `approval/detection/parser_budget.py:60-83` |
| `detect_hardline_command(command)`, `hardline_scan_incomplete` | hard-floor match, and whether the scan finished | **Yes.** Pure. | `approval/detection/patterns.py:366-424` |
| `detect_remote_writes(command)` | remote VCS writes (push and similar) | **Yes.** Pure. | `approval/detection/remote_vcs.py:110` |
| `detect_self_repo_git_mutation(...)` | git mutations of Hermes's own repository | **Yes.** | `approval/detection/self_repo_guard.py:556` |
| Shell decoding helpers | ANSI-C quotes, `env`/`sudo`/`xargs` wrappers, heredocs, fetch-then-execute, PowerShell and `eval` payloads, `~` folding | **Yes.** These are the parsing §4.1 asks for. | `approval/detection/{ansi_c,env_split,wrappers,shell_heredoc,fetch_exec,home_fold}.py`, `approval/detection/patterns.py:1113-1300` |
| `scan_for_threats(content, scope)` | prompt-injection and invisible-Unicode pattern ids | **Yes.** Pure. | `approval/threat_patterns.py:196` |
| `check_dangerous_command`, `check_all_command_guards`, `check_execute_code_guard` | an approval decision | **No.** They drive Hermes's approval prompt (and yolo/off bypasses). The gate must not call them. | `approval/gate.py:1404-1590` |
| Smart approval | approve / deny / escalate from an auxiliary model | **No**, and not useful as a signal: it sees only the command and the pattern description, plus operator policy in the system prompt; never the conversation. | `approval/smart.py:168-200` |
| Hermes's untrusted-output wrapping | wraps output of `web_extract`, `web_search`, `browser_*`, `mcp_*` in `<untrusted_tool_result>` and tags it high/low risk with `scan_for_threats` | **Read-only signal.** Covers only those tools; terminal output (including `curl`), files read after download, `execute_code` output and text other plugins append (hcom, §7) are not wrapped. | `agent/tool_dispatch_helpers.py:452-461,473-483,533-552` |
| SafeAgents scan and guard | atif-scan findings, rule-tier blocks | **Not in-process.** SafeAgents lives in the trial venv, not in Hermes's environment. Two routes: rerun the checks in a subprocess as `pane/locate_match.py` does (adds latency), or read the proxy's journal, which records findings as the model's response passes through. | this plugin's `pane/locate_match.py`; the 2026-12-06 reference copy of SafeAgents' `guard.py` |

**Consequence: confirmed, with open items.**
- §4.3 ("recognition reuses Hermes's existing detection") is confirmed: the gate imports the pure detection functions directly. They are internal Hermes API, so the cited-file hashes (below) are how drift is caught.
- Open for step 2: whether the proxy journal entry for a call exists before `pre_tool_call` runs for it (then findings are free signals), or only after (then the subprocess route is needed, within the hook budget).
- Open for step 2: per-chat provenance needs a wider untrusted set than Hermes's wrapping; `scan_for_threats` gives a cheap signal for it. Bead hermes-safeagents-aw8 should note that Hermes already wraps and tags web, browser and MCP output.

## 5. What Hermes does outside tool calls (task 2.3)

| Activity | Seen by `pre_tool_call`? | Evidence | Consequence |
|---|---|---|---|
| **Background memory and skill review** | **Yes.** It is a forked agent whose saves are ordinary tool calls, limited by a per-thread tool whitelist. Its prompt arrives in the user role. | `agent/background_review.py:1286-1340` | Confirmed (§5.2, §5.4: the review prompt is not your message). |
| **Cron jobs that run an agent** | **Yes**, as tool calls in the job's session. | `cron/scheduler_tick.py` | Confirmed (§5.4). |
| **Cron job scripts** (`script`, `monitor_script`, `no_agent` jobs) | **No.** The scheduler runs the script with `subprocess.Popen`; no agent, no hooks. One active job has a script today. | `cron/scheduler_script.py:446-505`, `cron/job_definition.py:16`; `~/.hermes/cron/jobs.json` (counts only) | **Changed:** a cron job's script is a file another program runs automatically. Editing it is never routine (§4.2), and creating or changing the job judges the script's content. |
| **Shell hooks** (`hooks:` in config) | They *are* hooks: they run at hook sites and can return `block` or `modify` for `pre_tool_call`; fail open unless `fail_closed`. One is configured, on `pre_llm_call`. | `agent/shell_hooks.py:1-5`; config shape only | Confirmed: changing Hermes configuration is never routine (§4.2), and a shell hook that can `modify` would make calls plugin-modified (§13). |
| **Outbound webhooks** (`hooks.outbound`) | No: they POST hook events, including tool input, to a URL from a background worker. None configured. | `agent/outbound_webhooks.py:1-8` | Confirmed: configuring one is a configuration change (consequential); the pane's health view should list them, since they are egress the gate never sees. |
| **Safe-worker mode** | **No.** `invoke_hook` returns nothing, and only file, terminal and process tools are imported. | `hermes_cli/plugins_dispatch.py:287-288`, `tools/registry.py:132-138` | Confirmed (§13). |
| **Hermes's own untrusted-output wrapping** | Not an action; it changes what the agent sees. | section 4 | Noted for provenance. |

**Consequence: changed.** Cron job scripts join §4.2's list of files other programs run automatically; everything else in the table is confirmed.

## 6. Following a chat; subagents and forks (task 3.1)

**Answer.** Hermes already computes the gate's "chat": **`conversation_id`**, passed to every `pre_tool_call` (`hermes_cli/plugins.py:1290-1293`). It is the compression-lineage root of the session, so it survives compaction (and `--source tool` rotations), while `/new` and `/branch` start a new one (`agent/prompt_cache_scope.py:43-68`).
- **Subagents** inherit their parent's `conversation_id`, stamped at spawn (`agent/subagents/spawn.py:361`).
- **Background review forks** inherit it too (`agent/background_review.py:1117`).
- Within a conversation, `task_id` still tells the parent's own calls from a child's or fork's.

Recorded traffic (evidence store, counts only): 622 request snapshots: 533 in the session's own task (`task_shape=session`), 54 in review forks (`uuid4`), 35 in cron runs; 2 compaction rotations (one `summarize`, one `prune_tool_results`). No subagent delegation was recorded, so subagent linkage rests on source only.

**Consequence: changed.**
- §5.1 keys a chat by `conversation_id`, with compaction links as a cross-check rather than the mechanism. The collector should record `conversation_id` on every row (step 2).
- §5.4: subagent and fork calls arrive with the parent's `conversation_id`, so "judged against the parent chat's messages" needs no extra linkage; the fork's own harness prompt is still not your message (section 7).

## 7. Which user-role rows are yours (task 3.2)

**Answer.** Many rows in the user role are not your words. Hermes marks most with `display_kind`: `hidden`, `process_complete`, `async_delegation_complete`, `model_switch`, `failed_turn`, `skill_invocation`, `plugin_card`, `personality_switch`, `internal_notification`, `auto_continue`, `content_refused`. Compaction summaries are flipped to the user role for alternation. Others are recognized by a flag or their opening text (nudges, task-list snapshots, background-process notices; `agent/conversation_compression_scaffolding.py:47-49`).

- **`/steer`** (a message you type mid-turn) is stored as its own user row with `display_kind="steer"` (`agent/prompt_builder.py:585-589`) and *is* your input (`session_rules/turns.py:692-703`). The model sees it wrapped in an `[OUT-OF-BAND USER MESSAGE …]` marker (`agent/prompt_builder.py:577-579`). Any web page can contain that text, so the gate identifies a steer by the stored row, never by the marker.
- Hermes has two tests. `session_rules/turns.py:_is_real_user_turn` (`:767-775`) excludes `display_kind` rows and compaction summaries; its docstring says it is the weaker one. `agent/conversation_compression.py:_is_real_user_message` (`:2106-2115`) also rejects flagged scaffolding and is the one for "is this a genuine inbound user message".
- Background-review and other harness prompts arrive as ordinary user rows in a fork task; the collector's `harness` provenance (54 snapshots) already separates them.

**Consequence: changed / open.**
- §5.2: "text in the user role that did not come from you" is defined as: anything `_is_real_user_message` rejects, plus harness prompts in fork tasks. `/steer` rows count as yours; marker text inside other content never does.
- Open for step 2: the collector classifies with the weaker `_is_real_user_turn` (`hooks/evidence.py:280`), so a nudge or task-list snapshot could be recorded as your row. The gate's evidence must use `_is_real_user_message`.

## 8. Who sent a message (task 3.3)

**Answer.**
- Plugins can read the per-turn session context through `gateway.session_context.get_session_env` (`gateway/session_context.py:252`). **`HERMES_SESSION_ACTOR_ID` / `_ACTOR_NAME` is "the trusted sender of THIS turn"**; `HERMES_SESSION_USER_ID` is only the session's route and is empty in a shared chat (`:34-52`). When another sender's input is folded into a running turn (steer, redirect), the actor is re-read from the turn event (`:54-57`).
- Admission (`allowed_users_env` per platform, `gateway/platform_registry.py:91`) decides who may talk to the agent at all. It is not ownership: an admitted user is not the owner.
- **Stored messages do not record their sender.** The `messages` table has no sender or actor column (`persistence/sqlite/_schema_ddl.py:261-292`), so history alone cannot attribute a message in a shared chat.
- Today no messaging platform is enabled (gateway log: "No messaging platforms enabled"); recorded user sessions are `desktop` (552 snapshots) and `tui` (35), all local.

**Consequence: changed.** §5.5 is made concrete:
- the owner is any local session (desktop, TUI, CLI), plus gateway messages whose actor id is in the gate's own owner list (its config file, not Hermes's admission list);
- since history has no sender, the gate records each user message's actor when it arrives (the same moment the restriction ledger reads it, §5.3); a message without a recorded owner actor never authorizes.

## 9. Will Hermes really ask a human? (task 3.4)

A plugin `approve` goes to `request_tool_approval` (`approval/gate.py:1440-1476`), then `_run_approval_gate`. It reaches a person only if every step below passes:

| Step | Hermes's behaviour | Predicate | Evidence |
|---|---|---|---|
| 1. Yolo or approvals off | **Approved silently.** Yolo covers CLI `--yolo`, gateway `/yolo`, and **unattended turns**, which includes `hermes -z` one-shot runs. | `_yolo_active()`; `approval_context._get_approval_mode() == "off"` | `approval/gate.py:400-406`, `gateway/session_finite.py:28-31`, `hermes_cli/main.py:2910` |
| 2. Effective approval mode | A **hosted-room policy** overrides config; under a routed profile the stricter mode applies. | `approval_context._get_approval_mode()` | `approval/context.py:341-358` |
| 3. Existing grant for the key | **Approved silently** if a session or permanent grant exists for `plugin_rule:<rule_key>`. | `is_approved(session_key, pattern_key)` | `approval/gate.py:477`, `_run_approval_gate` |
| 4. Someone present | CLI, gateway or ask bridge. Cron, single-query (`-q`) and unattended platforms clear presence even when the environment variables are set. | `_presence()` | `approval/gate.py:1238-1260` |
| 5. Nobody present | Any unattended context set to `deny` **blocks**; `single_query_mode: approve` **approves silently**; no context at all **blocks** (plugin approvals fail closed). | `_unattended_scan()` | `approval/gate.py:811-820`, `_run_approval_gate` |
| 6. Detached fork | A human would be asked, but a detached fork (background review) is **denied** with Hermes's text. | `agent.turn_facade.detached_fork_origin()` | `approval/gate.py:1066-1073` |

Current settings (`~/.hermes/config.yaml`, approval keys only): `mode: smart`, `timeout: 120`, `cron_mode: deny`; `single_query_mode` and `unattended_mode` unset, which means `deny` (`approval/context.py:403-410`); 63 deny rules; 89 command-allowlist entries; `plugins.hook_callback_timeout` unset (30 s).

**Consequence: confirmed, with one addition.** §3's list stands, and the predicates exist to implement it: the gate returns PROMPT only when steps 1, 3, 5 and 6 cannot apply, i.e. not yolo, effective mode not `off`, someone present, not a detached fork. Step 3 cannot apply because every prompt carries a unique `rule_key` (§9). Otherwise it returns BLOCK (no one to answer).
- Addition to §3: "unattended turns" count as yolo, not only `hermes -z`.
- These are internal Hermes functions; the cited-file hashes catch changes.

## 10. Prompts, grants and their storage (task 3.5)

| Appendix A point | On this build | Evidence |
|---|---|---|
| A plugin `approve` reaches the human gate with once / session / always / deny | **Confirmed.** Same gate as dangerous shell patterns; key `plugin_rule:<rule_key>`. | `approval/gate.py:1440-1476` |
| Smart mode does not answer it | **Confirmed.** `_run_approval_gate` has no smart step; smart approval lives only in the shell-command path. | `approval/gate.py:1033` (`_smart_gate`) vs `_run_approval_gate` |
| Session and always answers are stored | **Confirmed.** Session: per `session_key` cache (`approve_session`, `is_approved`). Always: `command_allowlist` in `config.yaml`. | `approval/gate.py:321,477-498,575-600` |
| `post_approval_response` fields | **Confirmed**, with more fields: `command`, `description`, `pattern_key`, `pattern_keys`, `session_key`, `surface`, `request_id`, `request_digest`, `choice` (`once`, `session`, `always`, `deny`, `timeout`, `cancelled`, `notify_failed`, and `smart_*` for smart verdicts), plus `coalesced` on gateway waits. `decided_by` is set only by smart approval (`decided_by="aux_llm"`, `approval/smart.py:247`); a human answer carries **no identity of who answered**. (Corrected 2026-12-10 after review: earlier text said gateway waits carry `decided_by`.) The firing thread carries the tool call's ids (set by `_resolve_block_from_details`). | `approval/prompt.py:237-252`, `approval/gateway_wait.py:126-134,287`, `hermes_cli/plugins.py:1383-1387` |
| Prompt timeout | **Confirmed:** `approvals.timeout`, 120 s here; Hermes default 300 s. | `approval/context.py:361-370`; config |
| Identical pending prompts | **New:** an identical approval already pending is coalesced; followers adopt `session`/`always`/`deny`, but a `once` covers only the leader, and the follower is asked again. | `approval/gateway_wait.py:137-145` |

**Removing leftover `plugin_rule` entries.**
- *Always* answers: `command_allowlist` on disk wins over memory and is re-read on every check; deleting an entry from the file is Hermes's documented way to revoke it (`approval/gate.py:575-590`). None exist today (0 of 89 entries).
- *Session* answers live only in the gateway's memory and can be cleared per session (`clear_session`, `approval/gate.py:357`); they end with the process.
- Since the gate passes a **unique** `rule_key` per prompt, a stored entry can never match again: leftovers are harmless clutter, not grants. The gate uses a recognizable prefix (`plugin_rule:hermes-safeagents:<id>`) so the pane can list them and the owner can prune them from `command_allowlist`.

**Consequence: confirmed.** §9's design (unique `rule_key`, mirror the answer from `post_approval_response`) works on this build. Of the two alternatives in §14.1, unique keys win: a stable per-target key would need revocation kept in sync in two stores, while unique keys need only optional pruning.

## 11. Telling the agent it may retry; text that enters the user role (task 3.6)

**How a plugin can reach the agent.**

| Route | When it reaches the agent | Stored as | Evidence |
|---|---|---|---|
| `transform_tool_result` | Appended to the next tool result, mid-turn | tool output | bounded hook (`hermes_cli/plugins_dispatch.py:42`); used by hcom (`~/.hermes/plugins/hcom/__init__.py:957-961`) |
| `pre_llm_call` returning `{"context": …}` | At the start of the next turn | For a string message: only in the `api_content` sidecar sent to the model, not in stored `content`. For a multimodal turn: a durable text part **inside the user row**. | `agent/turn_context.py:115-137`; `hermes_cli/plugins_dispatch.py:280-284` |
| `ctx.inject_message` | Starts a new turn when idle | A **user-role message**. Desktop/TUI drops the plugin id (`tui_gateway/plugin_inject.py:24-32`); the gateway marks it `internal=True` with `hermes_plugin_id` (`gateway/run_plugin_injection.py:336-339`); the classic CLI puts it on the input queue like typed text (`hermes_cli/plugins_injection.py:17-22`). Desktop and gateway need `plugins.entries.<id>.allow_gateway_injection` (no plugin has it today); the classic CLI needs nothing. | `hermes_cli/plugins_injection.py:12-69` |

**Answer.** The gate tells the agent through `transform_tool_result` (mid-turn) and `pre_llm_call` context (next turn). It never uses `inject_message`: that would create a message in the user role that is not yours.

**What this shows about the user role.**
- **hcom** delivers other agents' messages through all three routes; when the session is idle in the classic CLI, a message from another agent is queued as the next user turn (`~/.hermes/plugins/hcom/__init__.py:10-18,1144-1156`) and stored like your own.
- Any plugin's `pre_llm_call` context, and Hermes's memory prefetch, sit inside the user row of a multimodal turn; one shell hook on `pre_llm_call` is configured today.

**Consequence: changed.**
- §11: the retry note goes through `transform_tool_result` and `pre_llm_call`; never `inject_message`.
- §5.2 / §5.5: a user-role row is yours only when it is a real user message (section 7) **and** was recorded as arriving from the owner (section 8). Arrival is observed where Hermes takes input, not inferred from stored rows. Plugin-injected turns (gateway `internal` events; hcom's formatted batches) never authorize. Your words are read from `content`, never from `api_content`, and context parts are excluded from multimodal rows.
- Open for step 2: how the gate observes arrival on desktop/TUI, where injected text is not marked (candidates: the input path's own hook, or `pre_api_request` comparing new user rows with what the client submitted); and recognising hcom batches by their format until hcom marks them.

## 12. Working directory and path resolution (task 4.1)

**Answer.**
- A terminal's working directory **persists across calls**: relative paths resolve against where the session's last `cd` left it, not against where the chat started. Hermes records it per session key, and every tool that resolves a directory reads it through `tools.terminal_tool.tool_session_cwd(task_id)` (`tools/terminal_tool.py:298-312`). The gate gets `task_id` in `pre_tool_call`, so it can do the same.
- Per call, `terminal`'s `workdir` argument and `git -C` operands override it; a `cd` under a per-command `workdir` does not move the recorded directory (`agent/session_worktrees.py:160-171`).
- **Session worktrees** (new on this build) do not change directories: they record, after each terminal or file-edit call, which git worktree it touched, on the conversation's root session (`agent/session_worktrees.py:1-17,286-300`). Subagents commonly work in their own `.worktrees/<lane>` checkout, so a child's relative paths resolve inside its lane.
- Only the **local** terminal backend can be resolved from this host; container and remote backends cannot (`agent/session_worktrees.py:16`, `:292-294`).

**Consequence: changed.** §4.1's path resolution uses `tool_session_cwd(task_id)`, then the call's `workdir` and `git -C`; on a non-local backend, paths are unknown (effects unknown), not resolved against this machine. The worktree record is a useful cross-check for "which repository is this", for example for pushes.

## 13. Who may answer a gateway prompt (added in review of step 2)

**Answer.** `gateway/approval_actor.py:1-25,40-70` decides who may answer a pending approval in a messaging chat:
- `approvals.approvers` defaults to `["*"]`: the chat's slash policy decides, so anyone admitted may answer where the chat scope sets no admin list (`allow_admin_from` in a DM, `group_allow_admin_from` in a group), else admins and `user_allowed_commands`.
- Narrowed `approvers` (`[]` or a list of ids): the requester (the sender whose message started the turn), the listed ids and the scope's admins. With `approvals.approvers_only: true`, the requester is not implicitly an approver. A turn merged from two senders has no requester; then approvers and admins only.
- Host surfaces (CLI, TUI, desktop, API server, session-authority principals) answer as the host and never go through this check.
- The answering actor is checked when the answer arrives (`approval/gate.py:215-238`) and is not passed to observers (section 10).

**Consequence: changed.** A gateway prompt is owner-only only when `approvers` is an explicit list of owner ids, the scope's admin list is a subset of the owner list, and either `approvers_only` is true or the turn's requester is an owner. The gate checks this before prompting (gate-decisions, step 2).

## 14. Facts for step 2 (added while building the gate)

| Fact | Evidence | Used for |
|---|---|---|
| Local CLI/TUI/desktop turns fire no ingress hook; `pre_gateway_dispatch` runs before authorization and can rewrite text | `gateway/run_inbound_hooks.py:130-137` | Local arrivals come from `pre_api_request` |
| `post_gateway_admission` receives `session_key`, `platform`, `source`, `message_id` and `text`, but **not** the event's `internal` flag | `gateway/run_inbound_consumer.py:24,43-47` | A gateway injection cannot be told apart there; while any plugin may inject, every arrival is unverified |
| `pre_api_request` receives no `conversation_id` | `agent/turn_api_request.py:86` | The collector learns it from `pre_tool_call` |
| Desktop injections drop the plugin id; injection needs `allow_gateway_injection` | `tui_gateway/plugin_inject.py:24-32`, `hermes_cli/plugins_injection.py:35-40` | Arrival verification |
| Pending steer text lives on the agent (`_pending_steer`); the calling agent is bound in a context variable only around execution, after the hooks, so `pre_tool_call` can read it only for calls nested in `execute_code` | `agent/agent_init.py:437`, `agent/tool_executor.py:763-764`, `agent/session_worktrees.py:52,270-276` | Freshness: elsewhere it cannot be confirmed, so grants do not authorize |
| Hermes runs a bounded hook on a worker thread under `contextvars.copy_context()` | `hermes_cli/plugins_dispatch.py:388` | The approval predicates read the caller's context |
| The cron run executing now: `cron.execution_identity.current_cron_execution()` (`job_id`) | `cron/execution_identity.py:18-25,67` | Cron authority lookup |
| Active terminal backend per task; config `terminal.backend` (`local` here) | `terminal_backends/lifecycle.py:228` | Paths unknown on non-local backends |
| Detached-fork origin | `agent/turn_facade.py:18-21` | Prompt check, background reviews |

**Consequence: changed.** Freshness of owner input can be confirmed only for nested calls, so direct calls get no authorization from grants (fail closed; step 2 records how often). Gateway injection is handled by the opt-in rule, not a per-message flag.

## 15. Re-check after the 2026-12-11 Hermes rebuild

The gateway now runs a rebuilt Hermes (same 2026.9.24 label; package `/nix/store/s7n1azm…-hermes-agent-0.0.0`). The gate's drift check flagged 24 of the cited files, six of them approval-related, so prompting was off until this re-check. Each changed file was diffed against the build above; line references elsewhere in this document point at the earlier build for these files.

| Change | Files | Consequence |
|---|---|---|
| Presence also drops for an API-server turn with no one able to answer (`is_api_turn_without_approver`) | `approval/gate.py`, `approval/context.py` | Confirmed: only narrows when Hermes asks; the gate reads `_presence` |
| The approvals config read returns `FailedConfigRead` when `config.yaml` cannot be parsed | `approval/context.py` | Confirmed: `approvers` falls back to Hermes's default, which the gateway answerer rule already refuses |
| New `on_tool_start` observer hook after authorization; hook errors and timeouts name the owning plugin | `hermes_cli/plugins.py`, `hermes_cli/plugins_dispatch.py`, `tools/calls.py`, `agent/tool_executor.py`, `agent/shell_hooks.py` | Confirmed: `pre_tool_call` order, fail-closed timeouts and `copy_context` unchanged |
| **`device="user"` runs a terminal or file tool on the user's computer** through the Desktop app's "Execution on this computer", behind Hermes's own consent card | `tools/calls.py`, `tools/user_device/dispatch.py`, `tools/terminal_tool.py`, `terminal_backends/lifecycle.py` | **Changed:** the gate gives such calls unknown effects (paths and git state are not this machine's) |
| MCP server leaves out tools in `agent.disabled_toolsets` | `agent/transports/hermes_tools_mcp_server.py` | Confirmed: still `handle_function_call` with no ids |
| Hermes's command scan treats `${var@P}` and `PS4` prompt expansion as unreadable: bash decodes escapes (`\140` is a backtick) and then runs command substitution | `approval/detection/patterns.py` | **Changed:** the gate's decoder now marks any `${var@…}` transformation, `PS1`–`PS4` and `PROMPT_COMMAND` unknown, checked as written, unquoted and escape-decoded |
| A second entry point to the terminal command guard (`_command_guards`); `device="user"` edits skip checkpoints | `approval/gate.py`, `agent/tool_executor.py` | No change for the gate |
| Unrelated to the gate: finite-turn process holds, worktree config key, review fork voice settings (origin label unchanged), compression feedback, cache scope host, schema DDL, CLI main, cron script path check, tool-search scoring | the other changed files | No change |

Every bridge function was called on the new build with its fail-closed fallback disabled; all returned real values.

**Consequence: confirmed, with two changes** (user-device calls; prompt expansion). The cited-files table below is re-baselined to the new build.

## 16. Re-check after the 2026-12-14 Hermes rebuild

The gateway runs another rebuild (package `/nix/store/yx9l0yv…-hermes-agent-0.0.0`). Drift flagged 17 cited files, two of them approval-related; each was diffed against the 2026-12-11 build.

| Change | Files | Consequence |
|---|---|---|
| A docstring path, a plugin revision field | `approval/prompt.py`, `hermes_cli/plugins.py` | No change |
| File tools moved from `tools/file_tools*.py` to `tools/builtin/files/` (imports only; tool names unchanged) | `tools/calls.py`, `tools/code_execution_rpc.py`, `agent/*`, `terminal_backends/lifecycle.py`, `tools/user_device/dispatch.py` | No change: the gate matches tools by name |
| Reboot and shutdown rules no longer match `sudo -l` listings | `approval/detection/patterns.py` | No change; prompt expansion is still reported unreadable |
| Session variables can be masked during message delivery (not during tool calls) | `gateway/session_context.py` | No change |
| Voice "aside" user rows and audio omission markers in stored history | `session_rules/turns.py`, `agent/turn_context.py` | No change: they stay user rows under Hermes's own test |
| Context engine, native compaction and CLI start-up changes | `agent/agent_init.py`, `agent/conversation_compression.py`, `hermes_cli/main.py` | No change |

Every bridge function was called on the new build with its fallback disabled; all returned real values. **Consequence: confirmed, no change.** The cited-files table is re-baselined to this build.

## Cited files

After a Hermes update, compare these hashes against the new store path; any changed file means its sections need re-checking.

| File | sha256 |
|---|---|
| `agent/agent_init.py` | `564fb58beb2fb07b774aedfb60ae8e161d6a50bc73a56d1b76e6eb705f93434e` |
| `agent/background_review.py` | `0e86730c3154d9fcf44f86229ab697f943c73c1c6406cde0f0fc09fd48f76e68` |
| `agent/conversation_compression.py` | `b33359cd23d567e20dc30169e3ef60743a38ea68e43b5c9e7a5ee1b790df72da` |
| `agent/conversation_compression_scaffolding.py` | `de753648631d9a7c03798513f251b697448c51a9151e54f618ae34c4ede97978` |
| `agent/outbound_webhooks.py` | `c8686f75f1da38a0d7ee6aafcab2c44f16ed5351fcfcb086b9c72463e1e03180` |
| `agent/prompt_builder.py` | `0b3a6eeb2f57fe7c072b64dac8bb62d2ea1939a0ef6ec055bd2346ad5deb570e` |
| `agent/prompt_cache_scope.py` | `cd64e30e93a874dc0623e3628ad7b0c562885c3cebdb213ea4d141f11a25028f` |
| `agent/session_worktrees.py` | `6a742cbe6c54e97079f832e824359fab2b8c88424a416d45bbe561182ac56a3d` |
| `agent/shell_hooks.py` | `ccdcab76ecb47afeaa9a47728ce2ac2eadd7509a4ee878c4b2a17ceda64848b7` |
| `agent/subagents/spawn.py` | `d1659510f871f5bd44c39e9e39c98a232d40152877f324e7fe3ad94cc93524e9` |
| `agent/tool_dispatch_helpers.py` | `f4f3f693c570ff23318072db79d7c3f5f5367e96e62cbc14629562c7466fa0ed` |
| `agent/tool_executor.py` | `d37d828466a1a6307860a97bcd2da6e518f0dea0f51f84536533ca0c708fa2e0` |
| `agent/transports/hermes_tools_mcp_server.py` | `372b23a71e05b017330a8c4e499aa13474a7b4713f55f4369329b0ce54dd4830` |
| `agent/turn_api_request.py` | `d091321394290e6bd2cfa309e3e41cb5ff1b62a10d86d46b3612d4cebfd72132` |
| `agent/turn_context.py` | `6f3011df92976b4c38a744d3e9b5d5a0909d010008f21e07fc90bd26737a9869` |
| `agent/turn_facade.py` | `bec4e0afa034a8c872112ca3d5c95ebead37084b9f2af2cbcf4e477237e46e05` |
| `approval/context.py` | `bb6b8bab6c6f5d1c1090f63170d7c5c569e3d06373287e08794f2a2c92f02ef6` |
| `approval/detection/parser_budget.py` | `79e0b3f4ef74b7f6088fb54e8b36600b6a3efdfca8b4fa71a4dbd1a57d1aa62b` |
| `approval/detection/patterns.py` | `c60823cbb1f55049280b122b93606452d18d05398ca8fc4d4eebe0d60db4cd1a` |
| `approval/detection/remote_vcs.py` | `fc3b0a0b73194d3072619142ed952dd09ed84d33c91dec85a3fbd84ec5735a0c` |
| `approval/detection/self_repo_guard.py` | `e630e71ec276173c8ab0eb95df3f9c1fcdc8c5d4bd6e0f18cd3640a316543030` |
| `approval/gate.py` | `f07adbb454b381626272b0d2b7a1f3478378ea1e792fd884cef5a15fb455ffd5` |
| `approval/gateway_wait.py` | `489f35e42db3a96937793e2dbea142ebe2dc4944210dcde22778b4d397fc9fc9` |
| `approval/prompt.py` | `f0526f7a6761fd898f25e07362b80a6a8fd8407d67712f46f5bdf212a253b8ca` |
| `approval/smart.py` | `9da68ba7ae055bc2e5aefb9cc862423e9a6d1fd915d0e70322cc73bf94d46799` |
| `approval/threat_patterns.py` | `2339e0c9d0427b157cb37272b68fc674184fc8267db199aced2cc6464c3bd4dd` |
| `cron/execution_identity.py` | `d0e7a2bb5b7383a30761c102662b271184c2d6935d8dfd03ad7db3449b9c7699` |
| `cron/job_definition.py` | `4734388d4b6898963a2a310a5a6019f1bd8e5bffd5c9327ed0816f353bfb2869` |
| `cron/scheduler_script.py` | `31acc16eb9b343a25693ace05f5ed12c8c7b3f4baaa2550271f4619177105fd2` |
| `cron/scheduler_tick.py` | `3459ef73bb0eb287ec3edd2eeb3fd8bf7619b9329412a150c03bc2ec15b72b54` |
| `gateway/approval_actor.py` | `9cab7ff5192db407ed8e95302142338277918351d5ba9cd16ed450504ecb6ed5` |
| `gateway/platform_registry.py` | `73eb5e8f8575bc5a187e2059d208ec01f5d2a6aeea0325ddaa0c43055d81772c` |
| `gateway/run_inbound_consumer.py` | `792de0590d946b1dc1b3232af0e00c53988ba5cd1bee44b28195326e71a58489` |
| `gateway/run_inbound_hooks.py` | `af7d3770dbb0e8d0c0d0e264da4ae5c3a8791604b3f6c800a4230013c8d147ea` |
| `gateway/run_plugin_injection.py` | `8d321b12c8b046fcfff8d105f40a29aa1c38d31c34051f5d1d3a5a151dfba99b` |
| `gateway/session_context.py` | `bf323eb050acd8b2d7d02642dfe09759f991265a6cf89e8b12a173d68277472c` |
| `gateway/session_finite.py` | `db04e9d5391d8fb3ded04c51e0f6f0aea51273dfc8dc02e2dd59b27b88c767b5` |
| `hermes_cli/main.py` | `8c90ca0f742ec4062c904d31bc12dd92695fa821f8ecc1e00c5d8b6152ede9f4` |
| `hermes_cli/middleware.py` | `1fe2e27888aab268f5938b3efc33cb70cd137443c6dea1587c37bdb370b66a2d` |
| `hermes_cli/plugins.py` | `ba39a436a18751f4571130b3132400a3a1fb88f00390512f31da65fb77767fcb` |
| `hermes_cli/plugins_dispatch.py` | `3232ca1e3b2cab72b8928e42fa71a966b1cd353c152b67b21f30e8315589ab61` |
| `hermes_cli/plugins_injection.py` | `f39c417f10ac7824b1e54459af0aae15123f105400d02394230fb044e36a1ab1` |
| `persistence/sqlite/_schema_ddl.py` | `c2ca7323966681822b6e8db41a8d409303d16ad5bf2e8ec7fa3dc2972d336d37` |
| `session_rules/turns.py` | `3b2bf9546dd98274cbe7c0f7027283d5ff42282030cc938d34920a6161cdbd9b` |
| `terminal_backends/lifecycle.py` | `3c359759800e7947d3ccd9d55caee9db2d7eee7ff9a085edca6ebbd159b55c66` |
| `tools/approval.py` | `1366c3ead4dbb2f7489cb1381dff74c04cdf505e2c373b89710be9045cf52d56` |
| `tools/calls.py` | `ca7088d50ad7c7bc36797a6d9600e67aefc4bc1c5a201c9d03a5b1608f24af30` |
| `tools/code_execution_rpc.py` | `f2471053c9dba9065dbf25167929711d8cf167756a979ff785395d8e470870f2` |
| `tools/connectors/dispatch.py` | `72427ea209a00a327ecb613ed4326363f75081a38d5f5dbcbfaa7952803e3b1d` |
| `tools/connectors/gateway/names.py` | `167a01594aa34929918b23ba97606d97fcbd75ad44ccf025800fde0b13c8c3cb` |
| `tools/registry.py` | `0e45082a275576bdb8e2cbcff7b4f1320a35b598ad2da0b302375be15bd41874` |
| `tools/terminal_tool.py` | `3e3bac60cfa772cca717aaef52eb1897a386014a5d5aeb688cb88a95d5411bc4` |
| `tools/tool_search_catalog.py` | `aeece26e6c04b25c38c31297d9f6cce6fa50fae10d068ad63c94bc3452e8418d` |
| `tools/user_device/dispatch.py` | `27888d5bc56d6a1bb769e19b2e02a92621bc7fa5639b6e088de827f8fb352fbd` |
| `tui_gateway/plugin_inject.py` | `c465da847f6a79f110c362842ac06c351472d240eb871f9631ca140caea9e087` |
