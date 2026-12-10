# Design

## Context

The design is SECURITY_GATE.md; the facts it rests on are GATE_INVENTORY.md (see proposal.md - Why). This change builds the code part. Three constraints shape it:
- the gate runs synchronously in `pre_tool_call`, which Hermes treats as fail-closed: a raise or a 30 s timeout blocks the call and suppresses the callback for 60 s;
- the plugin's existing hooks (telemetry, evidence) only enqueue and never decide; the gate is the first part that returns directives;
- Hermes internals the gate relies on (approval predicates, shell detection, terminal directory, user-row test) are not a public API.

## Goals / Non-Goals

**Goals:**
- Every outcome SECURITY_GATE.md assigns to code, decided within a fixed budget, with model questions answered "unsure" until step 3.
- A decision core that is pure and testable without Hermes; one adapter for everything Hermes-specific.
- Proof, against the installed Hermes, that decisions hold on every dispatch path.

**Non-Goals:**
- Decision-model questions, input rendering, test set and thresholds (step 3).
- The pane, grant buttons and kill switch UI (step 4); records are shaped for it.
- Switching the gate on (step 5). It ships `off`.

## Decisions

**1. Layout: a pure core and one Hermes bridge.** New folder `src/hermes_safeagents/gate/`:
- `facts.py` (call facts, effect states, classes), `recognize/` (one recognizer per tool family), `shell.py` (decoding), `paths.py` (resolution, hardened git);
- `authority.py` (arrival records, restriction ledger, rules file, grants, delegation scope);
- `decide.py` (order of checks, fallbacks, oversight, outcomes, messages, block memory and limits);
- `bridge.py` (every Hermes import, behind small functions with fail-closed defaults), `records.py`, `hook.py` (registration and the `pre_tool_call` / `post_tool_call` / `post_approval_response` callbacks).
The core takes plain data and returns a decision; tests drive it with fixtures. *Alternative:* fold the gate into `hooks/evidence.py`. Rejected: the collector must never decide or block, and its tests assume that.

**2. Bridge defaults fail closed.** If a Hermes function is missing or raises: the "will Hermes ask" check answers "no" (so the gate blocks as no one to answer instead of prompting); shell detection unavailable makes shell calls `unclear`/`unknown`; the terminal directory unavailable makes relative paths `unknown`; the strong user-row test unavailable means no message authorizes. At startup the bridge hashes the files listed in GATE_INVENTORY.md and records drift (gate-decisions).

**3. Budget.** One wall-clock deadline per call (default 3 s, configurable, capped at 10 s), checked between steps; path and git work get their own sub-budget (default 1 s; each git call `timeout` 0.5 s, run with `-c core.fsmonitor= -c core.hooksPath=/dev/null`, `GIT_CONFIG_NOSYSTEM=1`, no pager, no external diff, `--no-optional-locks`; no command that applies filters). Past the deadline the effects are `unknown` and the decision continues with what is known. No storage I/O on the hook thread except reading the gate's small state files, cached by mtime; records go through the existing telemetry writer queue.

**4. Will Hermes ask, and only the owner answer.** `bridge.can_prompt(session)` combines Hermes's own predicates (`_yolo_active`, `_get_approval_mode`, `_presence`, `detached_fork_origin`) with an owner-only check:
- local session (platform `cli`, `tui`, `desktop`, and no hosted-room policy): the owner is the only answerer;
- gateway or hosted room: the possible answerers are the turn's actor, `approvals.approvers` (`*` means every admitted member) and the platform's admins; all must be in the gate's owner list. Hermes does not tell observers who answered (`approval/gate.py:215-238`), so this is checked before prompting, never after.
*Alternative:* register an approval transport to learn the answerer. Rejected for step 2: it replaces Hermes's own prompt UI on every surface; revisit if owner-only gateway prompts are needed.

**5. Ownership of messages in local sessions.** Local CLI/TUI/desktop turns fire no ingress hook (`gateway/run_inbound_hooks.py:130-137`) and desktop injections are unmarked (`tui_gateway/plugin_inject.py:32`). So the collector records local arrivals when `pre_api_request` first shows a new genuine user row, and marks them `unverified` whenever a plugin may inject into local sessions (`plugins.entries.*.allow_gateway_injection`, re-read on config change). hcom batches are recognized by hcom's own header format and excluded. Gateway arrivals come from `pre_gateway_dispatch`/`post_gateway_admission` with the event's `internal` flag and actor. Unverified messages never authorize; they can still restrict (a wrong restriction can only block).

**6. Conversation id in the collector.** `pre_api_request` does not receive `conversation_id` (`agent/turn_api_request.py:86`); the collector resolves it on its writer thread through the bridge (Hermes's lineage walk, read-only) and also learns `session_id → conversation_id` from `pre_tool_call`. When unresolved, the field is `null` and the gate uses the id from `pre_tool_call`.

**7. Code-only restriction ledger.** Until step 3, a message matching the collector's existing restriction-language pattern creates a `pending` ledger entry that could apply to every call in the chat (so routine calls there prompt, or block as no one to answer). Lifting needs the model, so pending entries stay until step 3 reads them or the owner clears them. This trades usefulness for safety while the gate is `off`/`observe`; step 3 replaces it.

**8. State files.** Under `~/.hermes/hermes-safeagents/gate/` (0700): `config.json` (mode, owner sender ids, budgets), `rules.json` (never/ask/always, always-ask list, web-read setting), `grants.jsonl`, `digests.json` (last digest of each file the gate wrote, for tamper detection), and records under the existing private store. JSON, not YAML: no new dependency, and the files are machine-written; the owner edits rules through the pane (step 4) or an accept command.

**9. Operations and targets.** Recognizers emit `(operation, target)` pairs from a fixed vocabulary (for example `git.push.fast_forward` + `remote_url#branch`, `file.write` / `file.delete` + real path, `net.send` + host, `message.send` + recipient, `package.install` + manager, `config.change` + file). Grants, `always` rules, block memory and the `once` match all use these pairs plus, for `once`, a digest of the resolved effects (arguments, script content hash, remote URL, target files).

**10. Prompts and their answers.** An `approve` carries a code-written message and `rule_key = "hermes-safeagents:<uuid>"`. The gate keeps the pending prompt (conversation, task, operation, target, kind, owner-only flag) in memory, keyed by that key. `post_approval_response` with `pattern_key = "plugin_rule:hermes-safeagents:<uuid>"` mirrors the answer (once: nothing stored; session: grant for that task; always: rules-file entry) only if the prompt was owner-only; ask-kind prompts are stored as once.

**11. Delegation scope.** Grants record the task they were made in. A child task (subagent or fork: same `conversation_id`, different `task_id`) sees the parent chat's owner messages and ledger, but its consequential calls need their own authorization; in step 2 that means the model-unavailable fallback. `always` rules apply everywhere.

**12. Nested-dispatch proof.** A local-only suite `tests/hermes/` runs with the gateway's Python against a temporary `HOME`/`HERMES_HOME`. It registers the gate in `enforce` with fixture rules and drives Hermes's own dispatch functions: the executor path, `tool_call` unwrap, the connector batch dispatcher, `code_execution_rpc.dispatch_sandbox_call`, and the Hermes MCP server's handler, checking `block` (tool not run, message returned) and `approve` (prompt raised through a fake approval callback; deny → not run; once → run), with ids removed and with a raising tool. `scripts/check.py --suite hermes` runs it; it is not a default suite, because CI has no Hermes.

## Risks / Trade-offs

- [Hermes internals change on update] → Bridge confined to one module, fail-closed defaults, hash-based drift records at startup, and the `hermes` suite to re-run after each update.
- [Code-only ledger over-blocks: any "don't" in a chat makes its routine calls prompt] → Acceptable while `off`/`observe`; records measure it; step 3 replaces it.
- [Local injection by a plugin without the opt-in (classic CLI)] → hcom recognized by format; other plugins calling `inject_message` in the classic CLI remain a residual risk, listed in §13 of SECURITY_GATE.md and shown in the pane's health view later.
- [Hook-thread I/O (stat, git) slows every call] → Sub-budget, mtime-cached state, routine fast path that skips git when no path facts are needed.
- [`can_prompt` wrong after a Hermes change → silent approvals] → Its predicates are in the drift list; when any is unavailable the gate blocks instead of prompting.
- [Gateway owner-only check depends on Hermes's approver configuration] → Read on every prompt decision (cached by mtime), and a non-owner-only configuration only ever turns prompts into blocks.

## Migration Plan

No migration: the gate ships `off` and creates no files until its mode is set. The collector's new fields are additive (row schema stays readable by `evidence-report`). Rollback is removing the gate's config file or redeploying the previous commit.
