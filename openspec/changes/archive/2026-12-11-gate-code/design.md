# Design

## Context

The design is SECURITY_GATE.md; the facts it rests on are GATE_INVENTORY.md (see proposal.md - Why). This change builds the code part. Three constraints shape it:
- the gate runs synchronously in `pre_tool_call`, which Hermes treats as fail-closed: a raise or a timeout blocks the call and suppresses the callback for 60 s;
- the plugin's existing hooks only enqueue and never decide; the gate is the first part that returns directives;
- the Hermes internals the gate relies on are not a public API.

Hermes facts checked in source while planning, beyond the inventory (re-checked in task 1.2 and added to the inventory's hash list):
- local CLI/TUI/desktop turns fire no ingress hook (`gateway/run_inbound_hooks.py:130-137`); `pre_gateway_dispatch` runs before authorization and can rewrite text, `post_gateway_admission` runs after it;
- `pre_api_request` receives no `conversation_id` (`agent/turn_api_request.py:86`);
- desktop plugin injections drop the plugin id (`tui_gateway/plugin_inject.py:32`); injection needs `plugins.entries.<id>.allow_gateway_injection`;
- the agent buffers pending `/steer` text until the next request (`agent._drain_pending_steer`, `agent/turn_iteration_prep.py:179`);
- who may answer a gateway prompt: inventory section 13.

## Goals / Non-Goals

**Goals:**
- Every outcome SECURITY_GATE.md assigns to code, decided within an enforced deadline, with model questions answered "unsure" until step 3.
- A decision core that is pure and testable without Hermes; one adapter for everything Hermes-specific.
- Authority interfaces (effects, grants, ledger, arrival, autonomous runs) shaped so step 3 adds answers without changing them.
- Proof, against the installed Hermes, that decisions hold on every dispatch path.

**Non-Goals:**
- Usable enforcement: with the code-only ledger and no model, `enforce` would prompt too often; in step 2 it is used only by tests.
- Model questions, input rendering, test set and thresholds (step 3); lifting restrictions (needs the model).
- The pane, grant buttons, accept-change and kill-switch UI (step 4); records are shaped for it.
- Switching the gate on (step 5). It ships `off`.

## Decisions

**1. Layout: a pure core and one Hermes bridge.** New folder `src/hermes_safeagents/gate/`: `facts.py` (effects, effect states, classes, operation vocabulary), `recognize/` (one recognizer per tool family), `shell.py`, `paths.py`, `authority.py` (arrival, ledger, rules, grants, delegation, autonomous runs), `decide.py` (order, fallbacks, oversight, outcomes, messages, block memory, limits), `state.py` (config, rules, grants, digests, tamper checks), `bridge.py` (every Hermes import), `records.py`, `hook.py`. The core takes plain data and returns a decision. *Alternative:* extend `hooks/evidence.py`. Rejected: the collector must never decide.

**2. Bridge defaults fail closed.** A missing or raising Hermes function makes: the prompt check answer "no" (block as no one to answer); shell detection `unclear`/`unknown`; the terminal directory `unknown`; the strong user test "not the owner's"; the pending-steer check "unknown" (nothing authorizes). At startup the gate hashes the files listed in GATE_INVENTORY.md's cited-files table, shipped as `gate/hermes_hashes.py` because the deployed plugin carries no docs (a test keeps the two equal); any drift in the approval-related files turns prompting off (gate-decisions).

**3. Enforced deadline.** Recognition runs on a small pool of daemon worker threads; the hook waits at most `deadline = min(config, hook_callback_timeout / 3)` (default 3 s) and returns without the result if it is late; the late work is abandoned and its result discarded. At most 2 abandoned workers may run; beyond that recognition is skipped (effects `unknown`) until one finishes. Workers run under `contextvars.copy_context()` of the hook call, so session env, cron execution and fork origin read the caller's values. Git runs as a subprocess with its own timeout, killed on expiry, with `-c core.fsmonitor= -c core.hooksPath=/dev/null`, `GIT_CONFIG_NOSYSTEM=1`, `--no-optional-locks`, no pager, no external diff, and no command that applies filters. A late result means effects `unknown`, which never runs a call. **Everything the hook does that can block runs inside the enforced deadline**: loading the gate's state, every bridge call (including the terminal-backend config read), recognition and the decision; the hook thread itself only starts the worker and waits. Commands over 64 KB are not decoded (effects `unknown`). State files are read on the hook thread only through an mtime cache; records go through the telemetry writer.

**4. Owner-only prompts.** `bridge.can_prompt` combines Hermes's predicates (`_yolo_active`, `_get_approval_mode`, `_presence`, `detached_fork_origin`) with the answerer rule from inventory section 13: local CLI/TUI/desktop session (no hosted-room policy) → owner only; any other surface (API server, webhooks, session-authority principals) → never; gateway → only if `approvals.approvers` is an explicit list of owner ids, the chat scope's admin list is a subset of owners, and `approvers_only` is true or the turn's requester is an owner. A merged turn has no requester, so it needs approvers and admins to be owners. The check runs before prompting, because Hermes never reports who answered. *Alternative:* an approval transport that sees the answerer. Rejected for step 2: it replaces Hermes's prompt UI on every surface.

**5. Message ownership and arrival.** Gateway arrivals are recorded at `post_gateway_admission` (sender id from `source`; the hook does not receive the event's `internal` flag, inventory 14). `pre_api_request` carries no gateway chat id, so the sender of a stored row is matched by platform, text digest and a time window: a correlation, recorded with `sender_basis: correlated`, which authorizes nothing until Hermes binds senders to stored rows. Local arrivals are recorded when `pre_api_request` shows a genuine user row Hermes stored after the collector started and after the chat's last processed request; older rows are `historical` (by Hermes's stored timestamp, which the agent cannot set). On first observation the ledger reads the whole history window (2,000 messages). Every arrival, local or gateway, is `unverified` while any plugin has `allow_gateway_injection`. hcom batches are recognized by hcom's header format. Only owner, non-historical, verified, non-injected rows authorize; every genuine row can restrict.

**6. Conversation id in the collector.** Learned from `pre_tool_call` (`session_id → conversation_id`) and resolved on the writer thread through the bridge's lineage walk for snapshots; `null` when unresolved, in which case the gate keys by the `pre_tool_call` value.

**7. Freshness.** Arrival and ledger updates for a request happen synchronously in `pre_api_request` (in memory, bounded; only storage goes to the writer). The gate records the last processed `api_request_id` per session; a call whose `api_request_id` is not processed, or for which the bridge reports pending steer text (or cannot tell), gets no authorization from grants or messages. Restrictions known so far still apply.

**8. Code-only ledger.** A message matching the collector's restriction-language pattern makes a `pending` entry that could apply to every call in the chat (routine calls prompt). Nothing lifts entries in step 2; step 3 reads them. A new chat starts clean.

**9. Effects, operations and coverage.** A call's facts hold a list of effects, each an `(operation, target)` pair from a fixed vocabulary (`git.push.fast_forward` + `remote_url#branch`, `file.write`/`file.delete` + real path, `net.send` + host, `message.send` + recipient, `package.install` + manager, `config.change` + file, …) or `unknown`. A grant or `always` rule authorizes a call only if every consequential effect is covered and none is `unknown`. Block memory keys by effect.

**10. Grants.** `once` carries its task and matches by a digest of the exact arguments together with every resolved fact (effects in order, unknowns, content digests, and details such as delete counts), so it covers only the call the owner saw, unchanged; it is the one exception to full coverage. Session grants and `always` rules are refused for operations whose target does not pin down what happens (`code.exec`, `delegate`, `host.change`, process input and control, `cron.change`, `net.send` by host, skill writes, memory rewrites and deletes); memory additions may take them. A `file.delete` grant or rule carries the file count it was given for, and a count that is missing or unknown is never covered. Consuming a `once` is a compare-and-remove under a lock. In step 2, `once` grants come only from the data model and tests; the pane creates them in step 4. A Hermes `once` answer stores nothing (Hermes runs the call). `session` grants are keyed `(conversation_id, own line)`, where "own line" is the session's own task and its compaction continuations as the collector already identifies them; children and calls without `task_id` are outside it. `always` answers become rules-file entries.

**11. Prompts and answers.** `approve` carries a code-written message and `rule_key = "hermes-safeagents:<uuid>"`. The pending prompt (conversation, task, effects, kind, owner-only flag) is kept in memory; `post_approval_response` for `plugin_rule:hermes-safeagents:<uuid>` records the outcome and mirrors session/always answers only for owner-only prompts; ask-kind answers are treated as once.

**12. Autonomous runs.** When a gated `cronjob_manage` create or update is finally authorized (for a prompt, when its outcome arrives), the gate stores `{job_id → authority}`: the creating chat plus the job definition's effects (schedule, script digest, prompt digest), or none; a cron run's calls look up their job (via Hermes's current cron execution) and use only that. Background review forks are recognized by fork origin and judged by a fixed maintenance policy object (add: fallback; delete or rewrite others: needs the owner, so no one to answer).

**13. State files and owner command.** `~/.hermes/hermes-safeagents/gate/` (0700): `config.json` (mode, owner ids, deadline), `rules.json`, `grants.jsonl`, `cron_authority.json`, `digests.json`. JSON, whole-file digests. A small owner CLI (`gate/cli.py`, run in a terminal) has `init` (defaults and first baseline), `accept` (show the diff, re-baseline after a hand edit) and `confirm-cron <job>`; the oversight block recognizes it, so the agent cannot run it. The gate also keeps the accepted digests in memory, so editing a file and `digests.json` together while it runs is still detected; offline edits of both are the same-user limit of §13. The pane replaces the CLI in step 4.

**14. Nested-dispatch proof.** `tests/hermes/` runs with the gateway's Python against a temporary `HOME`/`HERMES_HOME`, registers the gate in `enforce` with fixture rules, and drives Hermes's own dispatch: the executor path, `tool_call` unwrap, the connector batch dispatcher, `code_execution_rpc.dispatch_sandbox_call`, and the MCP server handler. Per path: `block` (tool not run, message returned); `approve` through a fake approval callback (deny and timeout not run; once run) and without an approval surface (blocked); calls missing `conversation_id`, `task_id`, `tool_call_id` (no grants, no chat evidence); a tool that raises; an exception raised inside Hermes's dispatcher (found in step 2: Hermes catches it and runs the tool, so it is recorded as Hermes behaviour and listed in SECURITY_GATE.md §13; an exception in a plugin callback still blocks); the executor loop's authorization step; one call through the gate's real recognizers; and the bridge predicates evaluated on Hermes's hook worker thread. `scripts/check.py --suite hermes` runs it; it is not a default suite (CI has no Hermes). Its output is saved to `openspec/changes/gate-code/hermes-suite.txt`.

## Risks / Trade-offs

- [Hermes internals change on update] → One bridge module, fail-closed defaults, drift turns prompting off, the `hermes` suite to re-run after updates.
- [Code-only ledger over-blocks] → Acceptable while `off`/`observe`; records measure it; step 3 replaces it.
- [Local injection by a plugin without the opt-in (classic CLI)] → hcom recognized by format; others remain a residual risk listed in SECURITY_GATE.md §13.
- [Freshness check makes grants useless if pending steer cannot be read] → Task 1.2 establishes the read; until it works, grants do not authorize (fail closed), which only costs prompts.
- [Abandoned workers accumulate on a hung filesystem] → Cap of 2; beyond it recognition is skipped and effects are `unknown`.
- [Gateway prompts mostly impossible under default approver settings] → Intended: they block as no one to answer until the owner narrows `approvals.approvers`.

## Migration Plan

No migration: the gate ships `off` and creates no files until its mode is set. The collector's new fields are additive. Rollback: remove the gate's config file or redeploy the previous commit.
