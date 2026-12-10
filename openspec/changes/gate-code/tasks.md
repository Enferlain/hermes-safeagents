# Tasks

## 1. Skeleton, bridge and state

- [ ] 1.1 Create `src/hermes_safeagents/gate/` (allowlisted in `.gitignore`) with `facts.py` defining call facts, effect states, classes and the operation/target vocabulary (design 9); verify with unit tests in `tests/gate/test_facts.py`.
- [ ] 1.2 Add `gate/bridge.py` wrapping every Hermes import (detection functions, approval predicates, `tool_session_cwd`, `_is_real_user_message`, lineage walk, session env) with fail-closed defaults, plus the startup drift check against GATE_INVENTORY.md hashes; verify with tests that simulate a missing module and a hash mismatch.
- [ ] 1.3 Add `gate/state.py` for `config.json`, `rules.json`, `grants.jsonl` and `digests.json` under `~/.hermes/hermes-safeagents/gate/` (0700/0600, symlink refusal, mtime cache, tamper detection); verify with tests for defaults (mode `off`), a hand edit (always rules and grants ignored, never/ask kept, alert) and unsafe permissions.

## 2. Recognition

- [ ] 2.1 Implement `gate/paths.py`: resolution against the session terminal directory, `workdir` and `git -C`; file counts and sizes within budget; home/drive-root/`/mnt/c` facts; git tracked/uncommitted via hardened invocations; non-local backend → `unknown`; verify with tests including a repository whose `core.fsmonitor` would write a marker file (marker must not appear) and a glob over budget.
- [ ] 2.2 Implement `gate/shell.py`: decode commands through the bridge's Hermes detection functions (wrappers, ANSI-C, heredocs, `-c`/`eval`, `-EncodedCommand`, `base64 -d | sh`), split segments, record Hermes pattern and hard-floor matches as signals; never evaluate substitutions; verify with tests per decoding form and a substitution that stays `unknown`.
- [ ] 2.3 Add recognizers for file tools (`read_file`, `write_file`, `patch`, `search_files`), private-data reads and auto-run files (git hooks, `.envrc`, build/package scripts, `conftest.py`, `.pth`, CI config, rc files, `PATH` scripts, cron job scripts); verify with the gate-recognition scenarios as tests.
- [ ] 2.4 Add recognizers for `terminal` (common read-only commands, git read vs write, pushes with remote URL and branch, package installs, deletes and overwrites with accident shapes from SECURITY_GATE.md §4.4, test/build runs routine only on committed code) and `process_manage` input; verify with scenario tests, including an edited test file making `pytest` `unclear`.
- [ ] 2.5 Add recognizers for `execute_code` (code as content; `unclear`), skills, `memory`, `cronjob_manage`, `delegate_task`, web search/fetch with the web-read setting, browser, MCP and plugin tools (unrecognized → `unclear`/`unknown`), and unwrapping of `tool_call` and connector-batch entries; verify with scenario tests per tool family.
- [ ] 2.6 Add the per-call budget and deadline (design 3) across recognition; verify with a test that a slow resolver yields `unknown` and the hook returns within the budget.

## 3. Authority

- [ ] 3.1 Extend `hooks/evidence.py`: record `conversation_id` (from `pre_tool_call`, and resolved on the writer thread for snapshots), classify user rows with the bridge's strong test and stored content, and write arrival records (local, gateway with actor and `internal`, hcom batches, `unverified` when injection is possible); update `tests/hooks/test_evidence.py` for the modified and added evidence-collection scenarios.
- [ ] 3.2 Implement in `gate/authority.py` owner identity (local sessions, gateway owner list) and "is this message the owner's" from arrival records; verify with tests for injected, hcom, group-member, steer and unverified cases.
- [ ] 3.3 Implement the restriction ledger keyed by `conversation_id`: code-only pending entries from restriction language, active/lifted state, owner-only lifting, survival across compaction; verify with the ledger scenarios as tests.
- [ ] 3.4 Implement the rules file (never/ask/always, always-ask defaults, web-read setting) and grants (once/session/always, operation + target matching, `once` effect digest, no match for `unknown` effects, task scoping for delegation); verify with the grant and delegation scenarios as tests.

## 4. Decisions

- [ ] 4.1 Implement `gate/decide.py`: order of checks, oversight block (gate state, plugin code, Hermes approval/yolo/plugin settings, SafeAgents config, model server, saved restrictions), model-unavailable fallbacks; verify with the gate-decisions scenarios for order, oversight and fallbacks.
- [ ] 4.2 Implement outcomes and code-written messages (§7 wording, escaped bounded strings), block memory by effect per chat, streak/chat limits with SECURITY_GATE.md §7 counting; verify with tests for each outcome kind, a hostile file name, a repeat by another route and the third block in a row.
- [ ] 4.3 Implement `bridge.can_prompt` with the owner-only answerer check (design 4) and the `approve` path with unique `rule_key`, pending prompts and owner-only mirroring from `post_approval_response`; verify with tests for cron, yolo, `-z`, detached fork, gateway approvers `*`, owner-only gateway, and each answer choice.
- [ ] 4.4 Implement `gate/records.py` (decision, error, mismatch, drift, tamper records through the telemetry writer; counts for other routine calls; redaction) and the `post_tool_call` argument-digest check; verify with tests that records hold no raw credentials and that a modified argument produces a mismatch record.
- [ ] 4.5 Implement `gate/hook.py` and registration from `__init__.py` by mode (`off` registers nothing, `observe` never returns a directive, `enforce` returns block/approve), with fail-closed handling of internal errors, deadline overruns and missing ids; verify with tests for each mode, a raising recognizer, and calls missing `tool_name`, `task_id`, `tool_call_id` or `conversation_id`.

## 5. Proof against the installed Hermes and documentation

- [ ] 5.1 Add `tests/hermes/` and `scripts/check.py --suite hermes` (gateway Python, temporary `HOME`/`HERMES_HOME`, skipped when Hermes is absent) proving block and approve on the executor path, `tool_call` unwrap, connector batch, `execute_code` RPC and the MCP server handler, plus missing ids and a raising tool; verify by running the suite locally and recording its output in the change's notes.
- [ ] 5.2 Document the gate in README.md, CLAUDE.md (gate folder, bridge rule, hermes suite) and SECURITY_GATE.md (§13 residual risk: classic-CLI injection by plugins without the opt-in; §14 step 2 done), add a CHANGELOG entry; verify links resolve and `python scripts/check.py` passes all default suites.
- [ ] 5.3 Deploy-free end check: run the gate in `observe` against recorded fixtures only (no live gateway), confirm a mixed sample produces the expected decisions and records; verify `openspec validate gate-code --strict` passes.

## Workflow follow-up

- Owner review of the change; then archive it and close bead hermes-safeagents-2o9.2.
- Step 3 (model part) replaces the code-only ledger and the model-unavailable fallbacks for authorization.
