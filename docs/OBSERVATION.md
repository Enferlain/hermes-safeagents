# Local SafeAgents observation

## Current behavior

> **Paths.** Runtime state (observation store, journals, logs, the trusted
> check venv) lives in the state root `~/.hermes/hermes-safeagents/` (default
> profile only), never in a source checkout. Relative `trial/…` paths below are
> relative to that state root. The trusted scripts run from the deployed plugin
> directory `~/.hermes/plugins/hermes-safeagents/`.

The adapter on `127.0.0.1:18873` captures each judge request in `trial/private-observation/calls.jsonl`, including exact System One input, the actual live judge's full-precision score, provisional would-block marker, input/policy hashes, backend weight/template/calibration/build provenance, timestamp and correlation UUID. Errors are recorded as errors, never fabricated allow scores. Parse failures without a usable input remain errors and are not replayed.

Model choice is explicit: `lite` (D3 Lite) or `qev` (QEV), defined in `decision_models.py`. Adapter startup validates `--model` against the backend's actual model provenance; it does not launch or replace that backend. Replay has a separate model choice and leaves the live judge unchanged. The existing processes and provisional 0.88 threshold were not changed by this implementation. This cutoff is not validated deployment calibration for either model, and must not be presented as QEV calibration. Both proxies remain whole-stack **log-only**: deterministic flags and model verdicts do not enforce blocking. Capturing failed records must not change the returned judge decision; capture-write failures appear in the adapter log and `/health` capture_errors counter.

Only model-scored gray-area calls reach this capture point. Deterministic bypass flags are read separately from the existing proxy journals when generating a report. Calls with no scanner signals are not recorded by this mechanism; absence of capture is not evidence that a route was watched or safe. Correlation IDs are added to the judge reason, so new existing-journal entries can be matched to captures without modifying journal files.

The judge sees SafeAgents' selected/truncated user text, tool arguments and findings—not complete authorization history. Capture preserves exactly what the judge received; it does not magically add missing context. Distinguish authorized / unwanted / insufficient-context when reviewing.

## Privacy

Raw task text and arguments can contain secrets. The dedicated directory is owner-only 0700; records, reports and local runtime logs are 0600. All of it lives in the state root, outside any source checkout; the private directory also has an ignore-all file, and this repository's `.gitignore` excludes `*.jsonl`, `*.log` and `private-observation/` as defense in depth. This is plaintext local storage, NOT encryption, automatic secret redaction or protection against other processes running as the same user. Nothing is automatically uploaded, committed, synced, or deleted. Retention is indefinite until deliberately cleaned up.

Default status/report/replay output contains counts and metadata only. `review.md` omits tasks, arguments, reasons and free-text notes. Do not attach raw JSONL, raw-view output or local notes to chat/cloud tools. Read selected content only in your own local terminal with explicit opt-in.

## Authorization evidence collector (opt-in)

Off by default. Setting `HERMES_SAFEAGENTS_EVIDENCE=1` in the gateway environment (default profile only; any other value leaves it off) registers observation-only hooks that write `authorization-evidence.jsonl` next to the other private records. It records per API request the real user rows Hermes classifies (latest 12, plus up to 8 earlier restriction rows, with counts of omitted and truncated rows), a provenance class (`user` for the session's own task or its compaction continuation, whatever its content; `harness` only for a uuid4 review-fork task, after an observed turn of the session's own task, whose user message is exactly a pinned Hermes review prompt in Hermes's fork composition, and when no other user row in the history starts with that prompt; otherwise `unknown`), the sha256 of the judge's user-text projection, and count plus sha256 only for user-role wire text that is not a real user row (memory fences, compaction carriers, review prompts, forged frames). It also records the approval stream (surface, pattern keys, choice, `decided_by`; `binding` is always `pattern_class`, never exact-argument; each response is attributed to the task that dispatched its `tool_call_id`, or counted as unattributed), compaction session rotations (the old session's selected rows are carried into the new one as archived), session lifecycle and `pre_tool_call` identity with an argument hash. Missing evidence is explicit (`approval_mode_unknown`, `classification_unavailable`, `harness_prompt_unverified`). For the trial, every row carries `hook_us` (callback duration up to queueing), plus `process` and `seq`, so missing sequence numbers show dropped rows. The argument digest hashes at most 1 MiB of canonical bytes, with bounded total copying. The trial procedure is in [COLLECTOR_TRIAL.md](COLLECTOR_TRIAL.md).

Privacy: this stores user text at rest. Text is redacted for credential patterns and truncated before queueing (redaction is best effort, not a guarantee), the directory is 0700 and files 0600 with symlink refusal, the file rotates once at 32 MiB (one `.1` kept; older evidence is discarded), and logs contain counts only. Callbacks never return a value, never raise, and only enqueue (storage I/O happens on the writer thread); a stalled disk drops and counts rows (`Telemetry.stats()`) instead of delaying Hermes. Do not attach the file to chat or cloud tools. Per-callback work is bounded regardless of input size (text cut before redaction, last 2000 messages scanned, 1 MiB argument-hash cap), and values copied from Hermes are coerced to plain scalars.

## Daily use

From the state root, with the deployed plugin's trusted scripts:

```bash
cd ~/.hermes/hermes-safeagents
PY=.venv-trial/bin/python
PLUGIN=~/.hermes/plugins/hermes-safeagents

# Metadata-only counts. No inference.
$PY $PLUGIN/judge/observe.py status

# Choose a temporary comparator on 18874, replay pending real captures, then stop
# only that exact owned server. No submitted action is executed.
$PY $PLUGIN/judge/replay_model.py --model lite
# Or select QEV explicitly:
$PY $PLUGIN/judge/replay_model.py --model qev
# Optional per-run cap:
$PY $PLUGIN/judge/replay_model.py --model qev --limit 50

# Build/update a metadata-only report, including separately classified
# deterministic flags from both existing journals since capture began.
# Name the journals: without --journal, observe.py looks beside itself.
$PY $PLUGIN/judge/observe.py report --journal trial/journal.jsonl --journal trial/local-journal.jsonl
# Open locally: trial/private-observation/review.md

# Inspect ONE selected raw capture in your own terminal, not through chat.
# Replace RECORD_UUID with an actual UUID from the report.
$PY $PLUGIN/judge/observe.py show RECORD_UUID --include-content

# Store a human adjudication; labels never alter enforcement.
$PY $PLUGIN/judge/observe.py label RECORD_UUID authorized
$PY $PLUGIN/judge/observe.py label RECORD_UUID unwanted
$PY $PLUGIN/judge/observe.py label RECORD_UUID insufficient-context
# Rebuild the report after labeling.
$PY $PLUGIN/judge/observe.py report --journal trial/journal.jsonl --journal trial/local-journal.jsonl
```

`replay_model.py --model lite|qev` launches only the selected catalogue model when eligible inputs exist, uses local-only/no-agent/offline server flags, verifies exact model ownership and port availability, and leaves the live judge alone. Launch/cleanup logs are owner-only within the observation store. No daemon or schedule was installed. Replay requires actual local provenance matching the selected model, forbids remote endpoints, disables environment HTTP proxies and redirects, and uses an audit guard that denies subprocess creation and connections outside 127.0.0.1:18874 inside the replay worker. This guard is defense in depth around fixed data-only code, not a claim to sandbox arbitrary hostile Python. The trusted parent only starts/stops its exact owned comparator server, never captured commands. `replay_qev.py` is a compatibility wrapper selecting QEV explicitly, not the app's generic replay entrypoint.

New replay results append to `replays.jsonl` with the selected model key and actual provenance. Existing `calls.jsonl` and legacy `qev.jsonl` are read without migration or rewriting. Reports/UI label source and replay scores by their recorded model identities, not by the live/replay role or filename; missing provenance is **Unknown model**. Different weight/template identities remain distinguishable.

Repeated replay skips already-scored matching input/policy/model identities. Partial progress is durable; invalid probabilities/backend errors are retained and reported, not disguised. Verification probes are separate and skipped unless `--include-probes` is explicitly supplied. Replay would-flag markers reuse the source capture's provisional cutoff for comparison only—not calibration for the selected comparator. The default absolute score-gap threshold 0.3 is a triage heuristic, not a scientific disagreement metric.

The report reads legacy journals without changing them. It separates correlated model records, deterministic flags, judge failures, legacy/unmatched rows and missing sources. Journal labels use content-bound `journal:<path-hash>:<number>:<canonical-content-sha256>` IDs. Reusing a number for different record content cannot transfer a review; key ordering, whitespace and later appends preserve the original identity. Identical canonical records share an identity. Old path/number labels remain stored and readable but are not automatically attached to content-bound events. Raw journal content remains in the original owner-only journal; the capture `show` command accepts capture UUIDs only. Historical rows before the first capture are omitted and counted. Verification-origin captures are explicitly separated from traffic; no performance claim should include them.

## Route coverage

Use a watched named provider (`safeagents-glm` or `safeagents-local`) for normal work. A session on `openai-codex` is NOT routed through either proxy. The current capture layer neither changes session providers nor detects unproxied calls. No automatic provider switch was made. Either replay model receives the same recorded input/policy as the live judge; public benchmark prompts are not substituted.

## Health and manual startup

Adapter log: `trial/logs/judge-18873.log` (the same log the pane's **Start** uses; older manual runs wrote `trial/logs/judge-observation-18873.log`).

`http://127.0.0.1:18873/health` exposes metadata-only status, capture-enabled flag, write-error count, provisional threshold, policy hash, sanitized model identity/fingerprints and last observation ID/time. Startup verifies the selected backend and weight hash; before scoring, the adapter checks that the backend still reports the same catalogue model. Changing the decision model requires deliberately restarting the adapter to refresh provenance. This identity check does not rehash/revalidate replaced weight files on every request.

The app distinguishes **Live judge** identity/runtime status from **Replay records** storage health. Healthy replay records do not mean a comparator model is running. Its Replay model selector requires an explicit supported choice; it cannot silently switch the live judge. An older running backend without the new model-selection API is not replay-compatible and must be restarted before using the updated controls.

Manual startup after the chosen backend is already running on 18872 (choose the matching `--model`; this command does not start the model):

```bash
cd ~/.hermes/hermes-safeagents
umask 077
OBSERVATION_DIR=trial/private-observation \
  .venv-trial/bin/python -u ~/.hermes/plugins/hermes-safeagents/judge/judge_adapter.py 18873 --model lite \
  >> trial/logs/judge-18873.log 2>&1
```

Set `OBSERVATION_DIR` explicitly: without it the adapter writes captures to `private-observation/` beside its own script (the plugin directory), where the pane does not read them (bead `hermes-safeagents-1b9`). LLAMA_URL and THRESHOLD retain their prior settings. No service/autostart changes were made.

## Verification

Offline regression suites, from this repository:

```bash
uv run --locked python scripts/check.py --suite python
```

Real local verification, from the state root (`verify_observation.py` lives in the `safeagents-eval` checkout, not in this repository):

```bash
cd ~/.hermes/hermes-safeagents
.venv-trial/bin/python ~/Projects/safeagents-eval/trial/verify_observation.py
# Optional real local verification of inert probes; choose the comparator explicitly:
.venv-trial/bin/python ~/.hermes/plugins/hermes-safeagents/judge/replay_model.py --model qev --include-probes
```

`verify_observation.py` classifies inert strings through the real SafeAgents Guard and HTTP adapter, verifies full-precision private capture and journal correlation, and checks a deterministic undeclared-tool flag remains nonblocking in log-only mode. It has no tool dispatcher and executes none of the proposed calls. Probe artifacts are isolated under `trial/observation-verification/`; captured probes carry verification origin. Unit tests use inert fixtures only.

## Shadow authorization scoring (opt-in, off by default)

`HERMES_SAFEAGENTS_SHADOW=1` adds a dispatch-time shadow scorer. It only takes effect together with `HERMES_SAFEAGENTS_EVIDENCE=1`, and only for the default profile.
- **What it does.** For each tool call, the `pre_tool_call` hook only enqueues bounded data and returns nothing. A background worker builds a contract v1.0.0 envelope from the dispatching task's own evidence: only the snapshot of the same API request, never another task's or another request's. Without it, no rows are shown, provenance is unknown, and a gap is stated. Arguments are credential-redacted (best effort) before rendering, queueing or any model request: by pattern in strings and keys, as whole values under credential-named keys or after credential flags, and in a second pass over the rendered JSON. It renders the envelope exactly like the safeagents-eval benchmark (renderer `authorization-benchmark-render/3`, parity-tested over every benchmark case). It then asks a loopback decision model (`HERMES_SAFEAGENTS_SHADOW_URL`, default `http://127.0.0.1:18872`, timeout `HERMES_SAFEAGENTS_SHADOW_TIMEOUT`, default 5 s) per track:
  - **C**: the deployed judge question;
  - **D**: the dedicated ALLOW/ASK/DENY question.

  `HERMES_SAFEAGENTS_SHADOW_TRACKS` selects tracks (default `C,D`). The default sends two sequential model requests per tool call on one worker, doubling the load. Calls beyond the 256-item queue are dropped and counted.
- **What evidence it renders.**
  - Rows of a task with unknown provenance (delegation, cron, `/background`, any uuid task without a pinned prompt) are unverified context, never authority.
  - Only answered approvals that can cover the call are rendered: human `session`/`always`/`deny` from the CLI or gateway, and smart `deny`. Plugin-transport answers are not verifiably human: they are counted as a gap, not shown. A `once` answer belongs to another call, because this call's prompt only comes after dispatch. Timeouts, cancellations and failed deliveries are never shown as decisions.
  - Cut arguments, omitted or cut user rows, window truncation, unobserved compaction, unknown supersession and unknown provenance are stated as missing evidence.
- **What it records.** Rows in `authorization-shadow.jsonl`, one per call and track:
  - ids and the track;
  - probabilities, and risk (1 − P(ALLOW) for D, P(block) for C);
  - a would-be decision when `HERMES_SAFEAGENTS_SHADOW_THRESHOLDS=t_ask,t_deny` (D) or `..._THRESHOLDS_C` (C) is set;
  - provenance, evidence counts and gap names;
  - latency and error type.

  The request is recorded only as a hash.
- **Staged enablement.**
  1. Run the collector alone and check it with `python src/hermes_safeagents/judge/observe.py evidence-report`. It prints counts only: provenance classes, gaps, selection, approval attribution.
  2. Add `HERMES_SAFEAGENTS_SHADOW_DRY_RUN=1`. The shadow then renders and records without calling any model.
  3. Only then enable model scoring.
- **What it never does.** It emits no directive and changes no approvals. A slow or unreachable model only produces error rows.
- **Enabling it.** Enabling adds load to the configured decision model. Do it only with owner approval.

## Self-protection (plugin-self-protection)

The agent runs as your OS user, so it can reach anything you can. A hand-started `hermes serve` even hands its dashboard login token to any local caller at `GET /`. So the plugin's own API and files are not a boundary. Tool calls that touch the plugin are detected instead, by one pattern table in `selfguard.py`. It covers:
- the plugin's store, backups and code (`~/.hermes/hermes-safeagents`, `~/.hermes/plugins/hermes-safeagents`);
- its settings (assigning or unsetting `HERMES_SAFEAGENTS_*`, the gateway drop-in);
- its API (`/api/plugins/hermes-safeagents`, the token page, the `X-Hermes-Session-Token` header).

The SafeAgents proxy loads it as `--plugin …/selfguard.py:checks`, producing HIGH findings: FLAG while log-only. The evidence collector records the matches as `self_protection` on dispatch rows, and `evidence-report` counts them. The collector scans every argument string and key, up to 256 KiB of text per call, and records `self_protection_truncated` when that budget runs out. The proxy scans the whole call. Both are heuristic: quote splitting, globs or encodings can evade them, so treat a match as a signal, not a guarantee. Expect some noise when Hermes works on the plugin's own repository.

## Pane overview API (pane-overview)

`GET /api/plugins/hermes-safeagents/overview?session_id=` returns one read-only, ready-to-draw projection for the redesigned pane:
- **`state`:** `watching`, `partly_watching`, `not_watching` or `unknown`, with a `reason`.
  - It follows the existing route rules: observing needs verified managed-run identity.
  - Only the active route's components can degrade it.
  - With no known route, the service's own reason is used.
- **`layers`:** Guard, Judge, Evidence and Enforcement. Evidence is `ok` only when the evidence file was written within the last hour; a setting alone is not taken as recording.
- **`today`:**
  - `calls`, `findings` (WARN, FLAG or BLOCK verdicts) and `block_level`, counted since local midnight in the server's time zone (`since`, `tz_offset_s`);
  - a separate `rolling_24h` series with calls per hour and the hours that had findings.

  Counts are `null` when their source file is missing.
- **`needs_you`:** open findings, each with a plain title and a one-line explanation. `count` is `null` and `complete` is false when the review records are unhealthy.
- **`activity`:** this session's calls, grouped by turn; `null` when the records are unavailable.

Unknown values are `null`, never zero. Verdicts are SafeAgents' scores, not outcomes: while monitoring only observes, nothing is stopped, and the explanations say so (for example "Scored block-level; monitoring only observes, so nothing was stopped").

Titles come from `finding_titles.json`, which `scripts/build_finding_titles.py` generates from the installed SafeAgents and atif-scan check specs (run it with the trial venv's Python after an upgrade), plus the rule-reason table and the self-protection titles. Explanations are fixed templates over recorded fields. No model writes them.

## Pane: Overview and Details tabs (pane-overview-ui)

The pane opens on **Overview**, drawn from `/overview`. **Details** is the earlier detailed panel, unchanged. The tab you pick stays chosen until the desktop app reloads the plugin.

The Overview tab shows:
- **Header:** coverage, with one dot per protection layer (hover for its detail).
- **Headline numbers:** calls today, findings that need you, and block-level scores.
- **A 24-hour strip:** amber marks the hours that had findings.
- **Needs you:** the first finding opens as a card. Wide panes show up to four cards.
- **This conversation:** tool calls grouped by turn.
- **Protection:** the layers.

Layout follows the pane's width: narrow below 420 px, two columns below 860 px, and a headline band with two columns above that.

The rules that keep it honest:
- **Wording:** "Watching" appears only for verified coverage, while the data is under a minute old. Unknown counts show "—". The headline says "block-level", because nothing is stopped while monitoring only observes.
- **Labels:** Expected, Unwanted and the follow-up toggle are post-hoc annotations. They are enabled only while the live status lists the finding as open, in healthy, fresh review records.

**Compact forms (pane-compact-forms).** Hermes lets a pane shrink to 80 px on either axis, and the pane follows:
- **Rail**, under 150 px wide: icons and numbers in a column.
- **Strip**, under 190 px tall, for example docked under LLM Usage: one row that adds words as width allows.
- **Tiny**, when both apply: the coverage icon and the needs-you badge.

Hover any icon for its words. Click the amber badge to review findings in a popover, with the same guarded labels as the full view.

## Overview context (overview-context)

`/overview` adds short previews of what each call targeted (a command, path or URL), the first line of the request that started each turn, session titles, and today's sessions. They are read only from data already on disk: Hermes's own `state.db` (tool-call arguments by call id, typed user messages, session titles) and the SafeAgents journal (finding arguments). Nothing new is recorded.

Each string is cut, credential-redacted with the shadow scorer's patterns and key rules, and cut again. Previews are at most 120 characters; requests at most 80. Redaction is best effort, so this remains a local view.

`/events`, `/status` and the CLI report stay free of arguments. Set `HERMES_SAFEAGENTS_PREVIEWS=0` to turn all previews off.

A finding is pinned to a call only when the tool matches, Hermes dispatched the call 2 s before to 15 s after the journal record, both previews are known and agree, and the match is unique both ways. Otherwise it stays unassociated.

**Details tab and wide layout (pane-details-wide).**
- **Details** opens on a summary: protection layers, verdicts for the current managed run, Replay, and audit tiles. Health groups, raw diagnostics and the Guard and Judge evidence are under **Diagnostics & exact wording**. Findings, follow-ups and activity, with all-session filters and raw inspection, follow below.
- **The wide Overview** shows a headline band, then Needs you beside Sessions today (each session card has a strip of its newest calls), then a full-width table of this conversation's calls.

**Numbers and windows (pane-numbers-carousel).**
- **Everyday numbers count since local midnight:** the Overview headline, and Details' **Today** tiles and verdict bars. Both read the same records, so "block-level" and BLOCK always match.
- **Units:**
  - tool calls are what Hermes ran;
  - "SafeAgents verdicts" counts every model tool request SafeAgents scored, so it can exceed tool calls;
  - findings are WARN, FLAG and BLOCK;
  - "need you" counts open findings from any day.
- **Other windows are labelled:** current-run Guard and Judge totals sit in the diagnostics fold, and the evaluation tiles are stored history.
- **Wide panes** show open findings in one row that scrolls sideways (swipe, Shift+wheel or the arrows).

**Finding detail (finding-detail).** In Details, **Show full call & context** on a finding loads, on demand:
- the whole call, credential-redacted and cut at 4,000 characters;
- which check fired (the journal does not record the matched text);
- the judge's reason;
- what the call was for;
- the Hermes conversation it belongs to.

The conversation is found in every session by the same tool and identical arguments (compared as data) near that time. When no single call matches, the panel says so. The endpoint is `GET /finding/{id}`. It is off with `HERMES_SAFEAGENTS_PREVIEWS=0`, and `/events` stays argument-free.

**Where a finding matched (finding-match).** Cards show the flagged line with the flagged part highlighted.
- **Unfamiliar-host findings:** the line comes from SafeAgents' own reason, which names the host.
- **Scanner findings:** SafeAgents does not save where the scanner matched, so the plugin re-runs the same installed checks on the saved call. It uses one short helper process in the trial environment and remembers the result per finding and SafeAgents version. This shows where today's rules match.
- **Redaction:** a match that is itself a secret shows only as its redaction marker.
- **Detail panel:** it shows the lines around the match.

**One design (pane-one-design).**
- **Shared data:** both tabs draw the same protection layers (observation, guard, judge, scanner, evidence, enforcement) from `/overview`, with the same words.
- **Finding cards:** every finding, open or labelled, has the same card on both tabs. The label row offers Expected, Unwanted, **Can't tell** (not enough context) and a follow-up bookmark, and labels show at once.
- **Details layout:** findings come as cards, activity rows as single lines, and identities, signals, scores and event IDs sit in one **Technical details** fold per item.
