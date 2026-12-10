# Tasks

## 1. Skeleton, bridge and state

- [x] 1.1 Create `src/hermes_safeagents/gate/` (allowlisted in `.gitignore`) with `facts.py`: effects as `(operation, target)` lists or `unknown`, effect states, classes, the operation vocabulary (design 9); verify with unit tests in `tests/gate/test_facts.py`.
- [x] 1.2 Add `gate/bridge.py` wrapping every Hermes import with fail-closed defaults: detection functions, approval predicates and the gateway answerer settings (approvers, `approvers_only`, scope admins, requester), `tool_session_cwd`, `_is_real_user_message`, lineage walk, session env, current cron execution, fork origin, and a pending-steer read; establish in the installed source how the pending-steer buffer and the approval predicates can be read from the hook worker thread, add the planning-time facts (design Context) and their files to GATE_INVENTORY.md; verify with tests that simulate each function missing.
- [x] 1.3 Add the startup drift check: ship GATE_INVENTORY.md's cited-files table as `gate/hermes_hashes.py` (a test keeps them equal), hash the installed files, record drift, and turn prompting off when an approval-related file drifts; verify with a test using a modified copy of one file.
- [x] 1.4 Add `gate/state.py` and the owner CLI `gate/cli.py` (`init`, `accept` with a diff, `confirm-cron`) for `config.json` (mode, owner ids, deadline), `rules.json` (never/ask/always, trusted repositories, always-ask list, web-read setting), `grants.jsonl`, `cron_authority.json` and `digests.json` (0700/0600, symlink refusal, mtime cache); whole-file tamper detection on config, rules, grants and cron authority (widening fields keep their accepted values, never/ask honoured, alert; in-memory digests catch a file and `digests.json` edited together); verify with tests for defaults (mode `off`), `init`, `accept`, each tamper case and unsafe permissions.

## 2. Recognition

- [x] 2.1 Implement `gate/paths.py`: resolution against the session terminal directory, `workdir` and `git -C`; file counts and sizes within budget; home/drive-root/`/mnt/c` facts; git tracked/uncommitted state with hardened, time-limited subprocesses; non-local backend → `unknown`; verify with tests including a repository whose `core.fsmonitor` would write a marker file (it must not appear) and a glob over budget.
- [x] 2.2 Implement `gate/shell.py`: decode commands through the bridge's Hermes detection (wrappers, ANSI-C, heredocs, `-c`/`eval`, `-EncodedCommand`, `base64 -d | sh`), split chained commands into separate effects, record Hermes matches as signals; never evaluate substitutions; verify with tests per decoding form, a substitution that stays `unknown`, and `git push && curl` producing two effects.
- [x] 2.3 Add recognizers for file tools, private-data reads and auto-run files (incl. cron job scripts); verify with the gate-recognition scenarios as tests.
- [x] 2.4 Add recognizers for `terminal` (read-only commands, git read vs write, pushes with remote URL and branch, installs, deletes and overwrites with SECURITY_GATE.md §4.4 accident shapes, tests/builds routine only in a trusted repository on unchanged code) and `process_manage` input; verify with scenario tests, including an edited test file and a freshly cloned repository both giving `unclear`.
- [x] 2.5 Add recognizers for `execute_code`, skills, `memory`, `cronjob_manage`, `delegate_task`, web reads with the web-read setting, browser, MCP and plugin tools (unrecognized → `unclear`/`unknown`), and unwrapping of `tool_call` and connector-batch entries; verify with scenario tests per tool family.
- [x] 2.6 Run recognition under the enforced deadline (design 3): worker pool, clamp to a third of Hermes's hook timeout, abandoned-worker cap, late result → `unknown`; workers run under the caller's copied context; verify with a test where a resolver blocks indefinitely and the hook still returns within the deadline plus 250 ms, and a test that a worker reads the caller's session env.

## 3. Authority

- [x] 3.1 Extend `hooks/evidence.py`: `conversation_id` on rows, the strong user test on stored content, arrival records from `post_gateway_admission` and new local rows (historical, unverified, injected, hcom), synchronous in-memory arrival and ledger updates in `pre_api_request` with the processed `api_request_id` per session; update `tests/hooks/test_evidence.py` for the modified and added evidence-collection scenarios.
- [x] 3.2 Implement owner identity and "is this message the owner's" in `gate/authority.py`; verify with tests for injected, hcom, group member, steer, unverified, historical rows (gate started mid-chat, resumed session) and a new chat's first message (an arrival).
- [ ] 3.3 Implement the freshness rule (design 7); verify with regression tests: a steer queued during a pending push with a matching session grant (not authorized), and a call whose `api_request_id` has no processed snapshot.
- [x] 3.4 Implement the restriction ledger keyed by `conversation_id` (pending entries from any genuine row, the whole history window on first observation, no lifting in step 2, survival across compaction); verify with the ledger scenarios as tests.
- [x] 3.5 Implement the rules file and grants: operation and target matching, full coverage of every effect, `once` with its task, by effect digest (exact-call digest for unknown effects) with atomic consumption, session grants keyed by the chat's own line of work, delegation scope; verify with the coverage (push+curl, two recipients), concurrency, compaction, no-task-id, parent-once, child and grandchild scenarios as tests.
- [ ] 3.6 Implement autonomous-run authority: record authority (creating chat and job-definition effects) once a gated cron create/update is final, including after a prompt's outcome; look it up for cron runs; no authority for unrecorded jobs until `confirm-cron`; the background-review maintenance policy; verify with the cron and review scenarios as tests.

## 4. Decisions

- [ ] 4.1 Implement `gate/decide.py`: order of checks (pending entries prompt), oversight block for recognizable targets (unknown effects only when their content names a target), model-unavailable fallbacks with the fallback named in records; verify with the gate-decisions scenarios for order, oversight and fallbacks.
- [ ] 4.2 Implement outcomes and code-written messages, block memory by effect, and streak/chat limits with §7 counting; verify with tests for each outcome kind, a hostile file name, a repeat by another route, and the third repeat with seeded block memory.
- [ ] 4.3 Implement `bridge.can_prompt` with the owner-only answerer rule and the `approve` path (unique `rule_key`, pending prompts, owner-only mirroring, prompt-outcome records); verify with tests for cron, yolo, `-z`, detached fork, approvers `*`, a non-owner requester, a non-owner admin, a merged turn, `approvers: []`, an empty owner list, an API-server surface, drift, and each answer choice including timeout and cancelled.
- [ ] 4.4 Implement `gate/records.py` (decision, error, mismatch, drift, tamper and prompt-outcome records through the telemetry writer; counts for other routine calls; redaction) and the `post_tool_call` digest check; verify that records hold no raw credentials and a modified argument produces a mismatch record.
- [ ] 4.5 Implement `gate/hook.py` and registration by mode (`off` registers nothing, `observe` no directive, `enforce` block/approve), never raising, internal error → block, missing ids never relaxing; verify with tests for each mode, a raising recognizer, and calls missing `tool_name`, `task_id`, `tool_call_id` or `conversation_id`.

## 5. Proof against the installed Hermes and documentation

- [ ] 5.1 Add `tests/hermes/` and `scripts/check.py --suite hermes` per design 14 (all five paths; block; approve with deny, timeout, once and no approval surface; missing ids; a raising tool; an exception inside the dispatcher; predicates on the hook worker thread); verify by running it locally and saving its output to `openspec/changes/gate-code/hermes-suite.txt`.
- [ ] 5.2 Document the gate in README.md, CLAUDE.md (gate folder, bridge rule, `hermes` suite) and SECURITY_GATE.md (§13 residual risk of classic-CLI injection; §14 step 2 done; trusted-repository list in §4.2 and §9), add a CHANGELOG entry; verify links resolve and `python scripts/check.py` passes all default suites.
- [ ] 5.3 Run the gate in `observe` against recorded fixtures only (no live gateway) and confirm a mixed sample produces the expected decisions and records; verify `openspec validate gate-code --strict` passes; have the change reviewed by a Sonnet medium-effort subagent before committing.

## Workflow follow-up

- Owner review of the change; then archive it and close bead hermes-safeagents-2o9.2.
- Step 3 replaces the code-only ledger and the model-unavailable fallbacks for authorization.
