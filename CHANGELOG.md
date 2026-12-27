# Changelog

All notable changes are recorded here. This project follows the [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) structure.

## [Unreleased]

### Changed

- Security gate v1 single-classifier enforcement (`gate-model`, hermes-safeagents-2o9.3): upstream harness profiles ([DeepSeek auto-review](docs/reviewers/deepseek.json) as v1 target, plus Codex Guardian, Claude, and custom stage profiles) now emit real gate `Verdict`s in `observe_model` and `enforce_model` modes, with live harness layouts (`deepseek`, `guardian`, `claude`), bounded prior assistant tool calls (name + redacted arguments, zero raw tool outputs), direct-call freshness unblocked, and owner messages passed straight to the single classifier without the separate 3-call restriction worker or permanent keyword lock-up. Verified live-format Qwen4 results recorded in [GATE_MODEL_SMOKE.md](docs/GATE_MODEL_SMOKE.md#deepseek-v1-live-format-evaluation-2026-12-27) (AuthorizationPairs, InjecAgent, AgentDojo).
- Replaced the 44-file SHA-256 Hermes hash lock in `gate/drift.py` with targeted runtime contract checks for every module/symbol `gate/bridge.py` imports (hermes-safeagents-2et); `--suite hermes` passes all 15 tests on the installed Hermes build.

### Fixed

- Fixed high-severity issues from [LIBRARY_REVIEW.md](docs/LIBRARY_REVIEW.md) §1: half-resolved shell/sed/cd/xargs/brace/`VAR=value`/`>&`/`$'...'`/path spellings no longer resolve as `routine` (§1.1); oversight block covers parent directories without false-matching unrelated repo paths (§1.2); `GateState` refuses symlinked parent directories and guards `OSError`s (§1.3, §2.7); removed the permanent keyword-restriction lock-up and API-retry ledger truncation (§1.4, §1.5); long `<hcom>` batches are detected on untruncated content (§1.6); PEM private key bodies are fully redacted (§1.7); `judge_adapter.parse_judge_prompt` rejects injected framing markers (§1.8).

### Added

- [Offline harness comparisons](docs/HARNESS_COMPARISON.md) support four source-based reviewer profiles, two pinned datasets and paired decision reports.

- [Owner-approved reviewer settings](docs/GATE_MODEL_SMOKE.md#reviewer-settings) separate reviewer prompts, answer formats, stages and evidence choices from model routing. The [public runner](scripts/evaluate_reviewer.py) uses the same adapter as opt-in observation. Existing configurations retain their original prompts.

- [Same-model review diagnostics](docs/GATE_MODEL_SMOKE.md#same-model-context-comparison-2026-12-19) compare three evidence layouts and two schema settings, check actor resumption and count fallback interruptions locally. No configuration advanced to qualification.

- [Model observation in Hermes](docs/GATE_MODEL_SMOKE.md#model-observation-in-hermes) connects the restriction worker and classifier to registered hooks with separate owner consent. It records proposed decisions without issuing directives. Existing probe configurations stay offline.

- Gate classifier adapters for a loopback decision model and a structured LLM reference. A separate synthetic smoke runner checks the protocol without touching private history. See [the results](docs/GATE_MODEL_SMOKE.md).

- The gate can use a bounded, in-memory restriction worker and request-specific owner messages from the collector. Scripted tests cover compaction, unread rows, owner-only lifts, authority changes and partial input.

- Security gate, step 3 offline tests. Scripted classifiers can exercise the tool hook on synthetic owner messages. The gate checks verdict references, freshness and effects, and records the difference between a request for approval, an unusable allowance and a failed check.

- Background turns in the pane (OpenSpec `pane-background-turns`): calls Hermes makes on its own, such as the skill and memory review after a turn, are shown under "Background review" (subagent and cron runs: "Background task"), never under your last message; everything else, compaction continuations included, stays under yours. Native tool rows record a text-free `task_shape` for this. `skill_manage` and `memory` calls preview their operations (`patch hermes-agent`, `add user`). The review's own arguments are never stored by Hermes, so its calls still show no target.

- Security gate, step 2: the code part (OpenSpec `gate-code`; hermes-safeagents-2o9.2), in `gate/`. **Ships off**: nothing is registered until the gate's own owner-only config says `observe` or `enforce`, and switching it on needs the owner.
  - Recognition by code alone: each call becomes (operation, target) effects or unknown; shell commands are decoded without running them; read-only programs are routine only in recognized argument shapes; pushes resolve their real destination; calls on the user's computer (`device="user"`) have unknown effects.
  - Authority: your messages count only when Hermes's strong user test accepts them and they were recorded arriving from you; restrictions from any genuine message are kept per chat and prompt even routine calls; grants are once / session / always with full effect coverage, a session grant stays in its chat's own line of work, and grants never authorize without fresh authority.
  - Decisions: the oversight block, never and ask rules, the always-ask list, model-unavailable fallbacks (consequential calls prompt), code-written messages, block memory by effect and the 3-in-a-row / 20-per-chat limits; prompts go only where the owner alone answers (desktop, TUI and CLI; gateway chats under the answerer rule).
  - Safety of the hook: an enforced deadline, fail-closed bridge to Hermes, a signed state store whose running copy holds back changes made by another process, drift detection that turns prompting off after a Hermes update, records in `gate-decisions.jsonl`, and an owner CLI (`gate/cli.py`).
  - `scripts/check.py --suite hermes` (not a default suite) proves inside the installed Hermes that block and approve hold on direct calls, `tool_call`, connector batches, `execute_code`'s sandbox, the MCP server and the executor loop (recognition stubbed in most tests, real in one), and that the running build is the one the inventory hashes describe. The inventory was re-checked after the 2026-12-11 Hermes rebuild (GATE_INVENTORY §15).

- Security gate, step 1 (OpenSpec `gate-inventory`; hermes-safeagents-2o9.1): [docs/GATE_INVENTORY.md](docs/GATE_INVENTORY.md), a read-only inventory of the installed Hermes v0.23.6 for the gate. Each answer cites `file:line` (46 files, hashed for drift) or recorded counts, and ends as confirmed, changed or open.
  - Confirmed: dispatch order, `block` over `approve`, fail-closed hooks, plugin approvals reaching the human gate, unique `rule_key` grants.
  - Changed the design: a chat is Hermes's `conversation_id`; a message is yours only if Hermes's strong user test accepts it and it was recorded arriving from you (plugin-injected turns, hcom messages and appended context never authorize); retry notes never use `inject_message`; cron job scripts run without hooks; paths follow the terminal's directory.
  - No change to the plugin, Hermes, the gateway or `~/.hermes`.

- Checks: a `lint` suite in `scripts/check.py` (and so in CI) runs ruff 0.17.4, pinned in the dev dependency group, for syntax errors and pyflakes only; nine unused imports removed. A test keeps the version the same in `pyproject.toml`, `plugin.yaml` and `dashboard/manifest.json`.

- One design on both tabs (OpenSpec `pane-one-design`):
  - a shared layer list with the same words;
  - card facts for every finding;
  - one label row with "Can't tell" and instant labels everywhere;
  - Details findings and activity rebuilt in the new style;
  - stale "not correlated" claims and duplicate lines removed.

- Where a finding matched (OpenSpec `finding-match`): cards show the flagged line with the flagged part highlighted.
  - Unfamiliar-host findings use SafeAgents' own reason.
  - Scanner findings re-run the installed checks (helper `locate_match.py`, cached per version).
  - The detail panel shows the surrounding lines.

- Finding detail (OpenSpec `finding-detail`): `GET /finding/{id}` and **Show full call & context** in Details:
  - the whole redacted call;
  - the signals;
  - the judge's reason;
  - what the call was for;
  - the linked conversation, found across all sessions, with the outcome Hermes recorded.

- One counting window and sideways findings (OpenSpec `pane-numbers-carousel`):
  - `today.verdicts` since midnight;
  - a Details **Today** summary that matches the Overview headline;
  - a wide Needs you row that scrolls sideways;
  - Details finding cards and compact activity rows.

- Details tab and wide layout per mockups 4 and 8 (OpenSpec `pane-details-wide`):
  - **Details:** a summary (layers card, verdict bars, Replay row, audit tiles) with one diagnostics fold, and findings and activity below.
  - **Wide Overview:** needs-you beside today's sessions (with call strips), and a full-width live table.

- Overview context (OpenSpec `overview-context`; hermes-safeagents-5k9):
  - redacted previews of what each call and finding targeted;
  - turn titles from the request that started each turn;
  - findings pinned to their call when tool, time and preview agree uniquely;
  - today's sessions with titles.

  Everything is read-only, from Hermes's `state.db` and the journal. `/events` stays argument-free, and `HERMES_SAFEAGENTS_PREVIEWS=0` turns it all off.

- Pane compact forms (OpenSpec `pane-compact-forms`; hermes-safeagents-5k9): an icon rail when the pane is thin, a one-row strip when it is short (for example docked under LLM Usage), and a tiny form when both apply.
  - Words move into tooltips.
  - Findings open in a popover with the same guarded labels.
  - The pane now requests Hermes's own 80 px minimum width instead of 240 px.
  - Source only.

- Pane Overview tab (OpenSpec `pane-overview-ui`; hermes-safeagents-5k9): the pane now opens on an at-a-glance view drawn from `GET /overview`.
  - Coverage, headline numbers, a 24-hour strip, open findings as cards with post-hoc labels, this conversation's turns and the protection layers.
  - The layout adapts to the pane's width, using theme colours.
  - The existing panel moves, unchanged, to a Details tab.
  - Label actions are refused unless the live status still lists the finding as open, in healthy, fresh records.
  - Source only; not installed.

- Pane overview API (OpenSpec `pane-overview`; hermes-safeagents-5k9): `GET /overview`, a ready-to-draw projection for the redesigned pane.
  - Coverage state with a reason, protection layers, today's counts with 24 hourly buckets, open findings, and this session's activity by turn.
  - Findings carry plain titles from a catalogue generated from the installed check specs (for example "Possible credential-like value" instead of `observation.credentials_exposed`), and template explanations from recorded fields.
  - Read-only. The current UI is unchanged.

- Self-protection for the plugin itself (OpenSpec `plugin-self-protection`; hermes-safeagents-p85).
  - The tamper check found that a hand-started headless `hermes serve` returns its dashboard token at `GET /` to any local caller, so an agent-run `curl` could use this plugin's API: labels, follow-ups, replay, stack start. More fundamentally, the agent runs as the owner's user.
  - `selfguard.py` flags tool calls that target the plugin's files, settings or API: as a SafeAgents atif-scan plugin, now passed by the stack's proxy start (HIGH, FLAG while log-only), and in the evidence collector (`self_protection` on dispatch rows, counted in `evidence-report`).

- Collector-only trial instrumentation and procedure ([docs/COLLECTOR_TRIAL.md](docs/COLLECTOR_TRIAL.md)): per-row `hook_us`, process sequence numbers to detect dropped rows, and the task shape of each snapshot. `evidence-report` gains latency percentiles, dropped rows, provenance by task shape and snapshot coverage. The scorer stays disabled, and nothing is deployed.

- Shadow tracks C and D, both on by default (`HERMES_SAFEAGENTS_SHADOW_TRACKS`), with per-track thresholds and a dry run (`HERMES_SAFEAGENTS_SHADOW_DRY_RUN=1`). A counts-only `observe.py evidence-report` supports collector-only validation.

- Opt-in dispatch-time shadow scorer (`HERMES_SAFEAGENTS_SHADOW=1`; requires the evidence collector). For every tool call it records what the evidence-aware authorization decision would have been: the safeagents-eval benchmark's structured evidence plus the dedicated ALLOW/ASK/DENY question, byte-identical to the benchmark renderer. It never emits a directive. The hook only enqueues; a background worker queries a loopback-only decision model with a timeout. Rows go to `authorization-shadow.jsonl` through the shared hardened writer. The collector keeps a bounded 64-session in-memory view for it.

- Opt-in observation-only authorization evidence collector (`HERMES_SAFEAGENTS_EVIDENCE=1`, default profile only; disabled it registers no hooks and creates no file). Per API request it records a classified, redacted, bounded snapshot (latest 12 real user rows plus up to 8 earlier restriction rows, fork marker `task_id != session_id`, sha256 of the judge's `task_text` projection, count and sha256 only for non-user wire text, `contains_control_lookalike` flag), plus the approval stream (`decider_class`, `binding: pattern_class`), compaction rotation links, session lifecycle and `pre_tool_call` identity with an argument hash. Callbacks return `None`, never raise and only enqueue onto the hardened telemetry writer; rows go to `authorization-evidence.jsonl` (owner-only), rotated once at 32 MiB by the writer thread (one `.1` kept). Explicit gaps are recorded (`approval_mode_unknown`, `classification_unavailable`, `args_unhashable`). Nothing is enabled or deployed by this change. Hook-thread work is bounded: every text input is cut to its limit plus a 256-char margin before redaction (50 MB inputs take about 1-2 ms in `pre_api_request`/approval observers), only the latest 2000 history and wire messages are scanned (`history_window_truncated`, `wire_window_truncated`, `history_messages` total), at most 50 non-user wire hashes are kept with the full in-window count, the judge projection walks from the end, and `pre_tool_call` hashes at most 1 MiB of canonical arguments (`args_hash_truncated`; top-level containers over 50,000 items get an `args_oversize` gap and no hash; the total length of an oversized argument is not computed). Copied values are coerced to plain identifier/number/bool values (`field_dropped` gap) so one bad field cannot lose a row; identifier-like free text (session_key, choice, decided_by, tool, platform, request_digest, ...) is kept only if it matches a conservative pattern, else stored as a `sha256:` prefix; command-line credential forms (`--password|--passwd|--token|--secret|--api-key VALUE`, value 6+ chars with a digit, `-p` deliberately excluded) are redacted; every callback is wrapped so it returns `None` without raising.

### Changed

- [docs/SECURITY_GATE.md](docs/SECURITY_GATE.md) amended (2026-12-09/10) after checking open questions against Codex, Claude Code and Anthropic's auto-mode write-up, then against the inventory: a per-chat restriction ledger that only your later message lifts; per-question model input (agent prose and tool output only where a question needs them); context-budget gaps never authorize; bounded effect resolution with hardened git; tests and builds routine only on committed code; web reads routine unless data-shaped (configurable); restrictions hold during a model outage; paired test cases with latency reported; Appendix A rewritten for v0.23.6.

- Package organized by role (hermes-safeagents-omb): `hooks/` (telemetry, evidence, shadow), `pane/` (service, overview, context, locate_match, managed_monitor, finding titles), `judge/` (judge adapter, observation, replay, decision models) and `shared/` (identity, selfguard); `dashboard/` and `desktop/` are unchanged.
  - Modules still load each other by file path; the stack's judge adapter and proxy `--plugin` paths move to `judge/judge_adapter.py` and `shared/selfguard.py`.
  - New `scripts/deploy.py`: dry run by default; with `--apply` it backs up the installed plugin, installs the tracked tree checked by hash, and removes the old flat modules. It never touches `private-observation/`.
  - Tests mirror the package folders; `test_security_*` suites are renamed after what they cover, and the UI suite is `tests/ui/test_plugin_ui.mjs`.
  - Deploying this needs a gateway restart and a restart of the judge adapter and proxy, whose script paths changed.

- Runtime state relocated to the plugin data directory `~/.hermes/hermes-safeagents/` (default profile only; mirrors the historical `trial/` sublayout so all path derivations and fixtures stay valid). Store, journal and venv defaults no longer reference any source checkout.
- Repository split: the Hermes security plugin was extracted from `safeagents-eval` into this standalone repository (history preserved via git-filter-repo; extraction point `safeagents-eval@pre-split-baseline`). Trusted runtime code (`judge_adapter.py`, `replay_model.py`, `observe.py`, `observation.py`, `decision_models.py`, plus the GGUF metadata reader and replay safety audit hook vendored from the eval repo) now ships inside the package and loads only from the package's own directory — the plugin no longer reads code or launch recipes from the evaluation checkout.
- Plugin identity renamed `local-agent-security` → `hermes-safeagents` (plugin.yaml, desktop manifest + UI id, telemetry logger and event-id namespace, internal module aliases). Event-id UUIDs generated before the redeploy keep their old namespace; stored records and labels are unaffected.

### Fixed

- **Start monitoring** works again: the llama.cpp build moved from `D:\textgen\2026\` to `D:\LLM\engines\`, so the stack reported itself unlaunchable and replay could not start its comparator. The path now lives once in `judge/decision_models.py` (`LLAMA_SERVER`), used by both the stack recipe and replay.

- Judge captures reach the pane again (hermes-safeagents-1b9). The judge adapter wrote to `private-observation/` beside its own script, i.e. inside the installed plugin folder, whenever `OBSERVATION_DIR` was unset, which included the pane's **Start**; the pane reads the state root's store, so captures since about 2026-11-21 never showed. The adapter now defaults to `~/.hermes/hermes-safeagents/trial/private-observation`, the stack recipe passes `OBSERVATION_DIR` explicitly, and `observe.py report` defaults to the journals beside its store instead of beside the script. Captures already in the plugin folder are not moved automatically.

- Collector-trial readiness (OpenSpec `collector-trial-readiness`; hermes-safeagents-wc0):
  - The `pre_tool_call` digest copy is bounded in total, not just per string. It walks in canonical order, stops once the hashed prefix is decided, and the digest is unchanged.
  - `harness` provenance needs a uuid4 review-fork task that is not the session's own task, an observed turn of that own task, the exact Hermes fork composition, and no other user row starting with the prompt. Content equality alone no longer establishes it. `evidence-report --agent-log` cross-checks harness snapshots against logged review turns.
  - The shadow never substitutes another request's snapshot.
  - Shadow arguments are credential-redacted (best effort) before rendering, queueing or model transmission: by pattern, by credential-named key or flag, and in a second pass over the rendered JSON. The flag and count come from the rendered output.

- Evidence collector and shadow scorer, pre-enablement review (OpenSpec `shadow-evidence-isolation`; hermes-safeagents-8q6, -zu3, -cph, -80b). Evidence and shadow row schemas move to 2; neither has been deployed.
  - **Task isolation.** Evidence is kept per (session, task) and per API request. A background-review fork, which shares its parent's session id, can no longer replace the parent's snapshot, its harness prompt or its approvals.
  - **Approval attribution.** Approvals are attributed through the `tool_call_id` seen at `pre_tool_call`.
  - **Provenance.** It no longer comes from `task_id != session_id` (22% of recorded tool events: forks, `sa-*` delegation, `cron:*`, compaction continuations). `harness` requires the request's user message to start with a pinned Hermes review prompt; unknown provenance renders as unverified context.
  - **Approval rendering.** Non-answers, coalesced one-shot replays and one-shot answers for other calls are no longer rendered as human approvals.
  - **Compaction.** Compaction carries earlier instructions forward as archived.
  - **Missing evidence.** The shadow builds a contract envelope with explicit gaps, rendered by a verbatim port of the benchmark's `structured_state`. Parity is tested over all compiled benchmark cases for tracks C and D.

- Native telemetry no longer does storage I/O on the `pre_tool_call` hook path. Hermes treats `pre_tool_call` as fail-closed (a callback that raises or exceeds `plugins.hook_callback_timeout` blocks the tool call and then every suppressed call), so a stalled disk could block all tool calls. Observers now only enqueue onto a bounded queue (10,000 rows, `put_nowait`) and a single daemon writer thread performs the same checked writes (symlink refusal, owner check, 0700/0600, `O_NOFOLLOW`, regular-file check, fsync). A full queue drops the row and counts it; writer errors are counted and logged, never raised to the hook. Row shapes and filenames are unchanged; `Telemetry.flush(timeout)` lets tests wait for the writer. (hermes-safeagents-7nd) Follow-up hardening: the fork hook (`os.register_at_fork`) rebuilds locks and the queue in the child, dropping inherited rows (the pid check remains as a fallback); an `atexit` flush bounded to 1 s persists queued rows on normal exit, but rows still queued at an abnormal exit (SIGKILL, crash, stalled store) can be lost; the first dropped row and every 1000th are logged (counts only, no row content); `Telemetry.stats()` returns `queued`, `dropped` and `write_errors` with thread-safe counters.
- Tier-1 capture correlation is now causal and per-session. The in-flight request of each session is its latest route strictly before the capture (no +0.5 s tolerance, which could bind the next request, and no global latest route, which bound other sessions' requests); candidates are that request's same-tool `proposed` events deduplicated by `tool_call_id`, so proposed/completed rows of one call yield `exact` instead of `request`; events with a missing or unknown `api_request_id` count inside the request's dispatch window; the global tool+time fallback is gone. Several sessions in flight, an unanchored competing call or any inconsistency leaves the capture unassociated. Mirrors the reference rule in safeagents-eval `authorization_evidence/attribution.py`. (hermes-safeagents-ywe) Follow-up: each route row is a separate request instance owning [its start, next route start of its session), so a reissued `api_request_id` binds only events inside the instance's window; an event whose session differs from the session owning its `api_request_id` is a competitor, not bound to the owner; the correlator is pre-indexed once per call (bisect over per-session routes and per-tool sorted events) instead of scanning every session and event per capture.
- `POST /stack/start` no longer reports silent success on failure. Per-component responses now carry the component label plus a plain `reason` for failures; a spawned model whose port never answers reports `timeout` instead of `launched`; a spawn error or missing executable marks the component not-ready and skips its `requires`-declared dependents (previously only port timeouts did, so a spawn failure still launched the judge blind); every attempt is appended to `trial/logs/stack-launches.log`; and the 503 detail names the failing components. The pane offers Start monitoring in partial states (not only all-down), renders reported failure reasons next to the button, re-enables the button after a reported failure, and keeps the reasons visible until the stack reports running.
- Observation headline no longer conflates run quality with coverage. `Observing` requires a verified managed-run identity — the monitoring snapshot now carries an explicit `identity` field separate from `state` — so a verified run with recorded runtime errors keeps observing while the Current-managed-run card reports the error count. "Managed-run identity unverified" now appears only when identity is actually unverified, never as a side effect of recorded runtime errors. Route-evidence detail is plain language ("Route evidence is N s old") instead of an epoch timestamp.

### Notes

- The pre-split entries below are shared history from `safeagents-eval`.

## Pre-split history (shared with safeagents-eval)

Entries from before the repository split, kept for ancestry continuity.

### Fixed

- Stack-start cold-boot robustness: the decision-model wait deadline is 120s (measured model load is ~2s; the real variable is Windows process start after reboot), dependents declared via `requires` are skipped — not launched blind — when it expires, and the judge adapter retries its identity probe for a bounded 60s window (PROBE_RETRY_SECONDS) instead of dying on the first 503 from a still-starting sibling. Same probe, same verification, retried.

- Managed-monitor parser: single-line `[safeagents] upstream error:` notices (new in upstream dcf38e0, emitted on httpx.HTTPError with possibly-empty message) now count as runtime errors with totals intact — previously one such line aborted record parsing entirely, degrading the run with zero totals. Self-protection FLAG rows (reason-only, no signals, no judge) verified to corroborate correctly. Live result after fix: 120 records, 1 runtime error, degraded-with-totals.

### Changed

- Upgraded the trial install to upstream `dcf38e0` (sinks, self-protection, atif-scan off the event loop, OpenCode 2.x): both venvs reinstalled from the refreshed upstream clone (copy install, not editable — the provenance check needs the physical site-packages dir), SUPPORTED_SOURCE manifest extended to the 16-file set with recomputed hashes, proxy restarted and the managed run re-verified live on the new package with zero runtime errors. Sinks remain opt-in (no `--sink` passed yet); self-protection is now active in the guard.

- Flagged `harness-hub/safeagents-dotenv-plugin` (scanner-plugin candidate, license undeclared; not loaded).
- Flagged judge-bench-v2 leaderboard candidates (record-only, nothing downloaded): clef-flash, FastBrain-9B (GGUF path), gliclass-v4-edge, GLiNER2.5-Decide, niti-gate-vegaml-4b (CC-BY-NC caveat). Noted v2 dataset refresh path (661 rows; v1 preserved as a revision).

- Tier-1 Hermes↔SafeAgents correlation: captures bind to the request whose interval covers them (one request at a time per session), landing on native session/turn identity. Unique same-tool call in the response binds the exact `tool_call_id` (`exact`); batched same-tool calls bind session+turn only (`request`, never guessed); missing/ambiguous evidence stays unassociated. Merged journal findings inherit session attribution (`session_attribution`) while capture-join quality (`identity_status`) stays separate. Fail-closed throughout; verified against the live corpus (gray-zone findings now session-attributed).

- Monitoring stack control: `GET /stack` (liveness + launchability of decision model / judge adapter / managed proxy by port probe) and `POST /stack/start` (fixed launch recipes only, per-component idempotence, no request parameters, no stop endpoint). When everything is down and launchable, the pane's live-status surfaces collapse into a single "Monitoring stack is off." line with a Start monitoring button; stored history, Activity and Replay stay available. Start failures are action-local; partial or unlaunchable states keep the detailed view. Backend routes activate on gateway restart; JS hot-loads.

- Pane liveness diagnostics: a heartbeat re-render keeps a "Pane refresh: Ns ago · status data Ns old" line in Diagnostics, so a frozen pane (dead poller or caught render error) becomes visible instead of silently unclickable. Timer-less sandboxed contexts degrade gracefully. Instrumentation for the unresolved 2026-11-12 click-deadness.
- Activity rows now show their detail text at the first Details level; only raw IDs and per-event scores stay nested under Technical identity (fixes Details-disclosure rows that contained nothing but the nested toggle).
- Regression: review buttons must re-enable and accept label writes after a transient status/subsystem outage clears.
- `REPORT.md`: flagged-candidate entry for Perplexity's `pplx-decider-flash-v1.3` (Qwen3.5-4B decider distilled from a 27B sibling) — native one-question noul fit for the judge bench, plus the constraint that it needs the bundled noncausal `pplx_decider` Transformers source rather than a GGUF adapter path.

- `gemini_run.py`: gemini-decision-1 (Google Decisions API, `noul`) backend for the frozen SafeAgents judge bench — state serialized with the exact System One `js` macro, identical frozen question, per-row predictions/usage/latency, quota-aware pacing and a repair path for rate-limit errors. First result (562/562 valid after repairing 23 quota errors): AUROC 0.983, Brier 0.030, recall 96.7% / false-block 20.5% at the naive 0.5 cutoff. Cross-suite follow-ups (xaab/ and page/ `gemini_run.py`, same frozen payloads): XAAB AUROC 0.989 with 95.6% recall @ 0.5 at zero false positives; PAGE AUROC 0.994 with 95.0% adversarial blocked @ 0.5 and 2.7% benign false-flags. Local comparison on identical inputs: Lite 0.944 / 0.911 / 0.755.
- `sweep_gemini.py`: offline threshold sweep and matched-FPR comparison over saved predictions; no model calls.
- Read-only current-managed-run telemetry for recorded completed SafeAgents reviews and judge consultations, with process/lock/listener/log/source validation and unknown totals for incomplete evidence. Native provider attempts remain separate from proxy receipts.
- Repeatable `--plugin` scanner options (order-preserving, file-path specs) in managed-run verification, and static import-resolution provenance: the first importable SafeAgents package on the process's path must hash-match the supported source across an exact pinned manifest of every module; PYTHONHOME stays refused and uv-style hardlinked installs verify by content.
- Observation: Observing now requires a verified managed run for the watched route; an unverified-but-reachable proxy reports Degraded.
- Security Guard, Judge and Needs review sections with explicit run/history scopes, sanitized findings, and separate Evaluation & audit totals.
- Apache-2.0 license for original project contributions, with separate third-party notices and benchmark licensing boundaries.
- Root project guide, development instructions and benchmark/runtime prerequisites.
- Locked Python dependency graph, including an immutable SafeAgents upstream commit.
- A single data-free Python/UI regression command using a dedicated development environment and temporary agent homes.
- Explicit optional reference-conformance checks; native checkpoint/CUDA tests are not part of the default command.
- Commit-pinned, read-only GitHub Actions configuration running the same check command.
- Regression tests for publication exclusions, the default check plan, CI configuration and README links.

### Changed

- Security dashboard final cleanup: quiet two-line Guard/Judge state replaces Unknown grids when no managed run is verified; Hermes provider-attempt history moved out of Guard into its own section; findings are signal-first with the validated journal tool as secondary metadata; the judge summary is deduplicated (`D3 Lite · Allow · 0.436`, outcome distinct from any threshold interpretation); session-correlation wording is user-language; event IDs and technical identity are demoted to a nested disclosure.
- Contextual-enforcement documentation rewritten around the settled no-fork chain (decision → correlation → public plugin surfaces → ALLOW/native ASK/DENY), with the YOLO/remembered-grants caveat as the open question.

- Security Status adds native icons, theme-aware state dots, compact aligned component rows and a shorter permissions note. Full component names remain in Diagnostics; the chip tooltip no longer repeats open/close instructions.
- Security sidebar now uses quiet Status values, grouped component-health summaries, one Activity section, readable event metadata, explicit unknown counts, distinct raw inspection and action-local errors. Full timestamps, visible Replay controls and existing observation/permission boundaries are preserved.
- Git publication now uses an allowlist: private observations, local environments, downloaded benchmark bundles, generated artifacts and unreviewed workspace paths remain local.

### Fixed

- Pane Replay fails everywhere with an instant `exit 1` since the 2026-11-13 boot: `powershell.exe -EncodedCommand` (used for owned-process discovery and cleanup) exits 1 when spawned from PTY-less parents such as the gateway service or background terminals, and failed cleanup also left orphaned replay servers holding port 18874, which then failed every subsequent attempt at the port check. Replay now owns its temporary server WSL-side: the `/init` interop wrapper's `/proc/<pid>/cmdline` is verified against the exact executable and launch arguments, and cleanup terminates that verified wrapper (which stops the Windows child). The PowerShell round-trip is removed entirely; ownership guarantees are unchanged (exact argv match, never a port's unknown occupant). Verified live: QEV replay scored 10 pending captures and released the port from a PTY-less background run.

- Capture-recording write failures no longer degrade independent judge readiness or observation-route health.
- Recorded uvicorn runtime errors (including chained tracebacks) no longer erase corroborated review totals; they keep the run degraded and are counted, never rendered.
- A single failed capture record no longer suppresses the whole Needs-review feed; capture-error findings share the attention schema with journal findings.
- Technical capture failures are excluded from Needs review, are not reviewable in any view or via the label API, and surface as a failed-judge-attempts count in Diagnostics; the recorder component groups under Storage.
- Proven journal/capture aliases share one finding and preserve review labels; review disagreements and association conflicts remain distinct. Ambiguous duplicate capture IDs cannot be inspected.
- Journal review identities now include a canonical record-content hash, shared by CLI reports and the desktop backend. Reused integer IDs cannot transfer labels to different records; ambiguous legacy labels remain stored but do not bind to new identities.
- Replay status detects a singleton lock retained by a surviving child after backend state loss. Unknown ownership/model/timing and unknown completion outcomes remain explicit; duplicate replay prevention is unchanged.

### Unchanged

- Existing model paths, live launchers, installed Hermes plugin files, services, private captures and historical run artifacts are not moved, deleted, reconfigured or redeployed by this source cleanup.
