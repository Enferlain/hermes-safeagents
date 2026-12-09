# Security app integration

## Scope

> **Paths.** Runtime state lives in the state root `~/.hermes/hermes-safeagents/`
> (default profile only), never in a source checkout. Relative `trial/…` and
> `.venv-trial` paths below are relative to that state root. Trusted modules
> such as `decision_models.py` ship in the plugin package.

The desktop is the viewer/controller; the Hermes execution backend owns enforcement and approvals. SafeAgents remains whole-stack log-only at provisional cutoff 0.88. No new live blocking rules, automatic provider switches, host services, OpenShell changes, or credential changes are part of this deployment.

Source package: `src/hermes_safeagents/` (repository `~/Projects/hermes-safeagents`). Backend target: default-profile `~/.hermes/plugins/hermes-safeagents/`. Windows desktop target: `%LOCALAPPDATA%/hermes/desktop-plugins/hermes-safeagents/plugin.js`. The Windows UI and WSL backend are separate installation halves. Do not install into another Hermes profile.

## Managed-run monitoring — source verification, deployment pending

The source now separates Guard recorded completed reviews (Reviewed / PASS / WARN / FLAG / BLOCK), Judge consultations/results, Needs review findings and stored Evaluation & audit totals. Native provider pre-request attempts are session-scoped attempts, not successful proxy receipts. Findings are unassociated with Hermes sessions; only uniquely corroborated managed-run journal records enter current-run attention. Proven journal/capture aliases share one finding while preserving prior labels, explicit review disagreements and separate association conflicts.

`managed_monitor.py` is a read-only, version-aware compatibility reader for the inspected SafeAgents 0.0.1 sources. It verifies protected run paths, metadata, held process-owned lock, process generation/arguments/interpreter, package fingerprints, listener ownership and output-log inode. Import provenance follows the process's static resolution (cwd, then PYTHONPATH entries, then the venv's site-packages): the first importable package must be the hash-verified 0.0.1 source — an **exact pinned manifest of every module** in the package (14 files, including `__init__`, `proxy`, `scan`, `policy`, `judge`, `journal`, `rewrite`; extra or missing modules fail verification) — PYTHONHOME stays refused, and uv-style hardlinked installs (nlink > 1) verify by content hash. Repeatable `--plugin MODULE:FACTORY` options (including file-path specs) are parsed in order and matched against the startup banner. uvicorn ASGI error blocks — including chained tracebacks — are counted as proxy runtime errors, never rendered, and keep the run degraded while corroborated review totals still count. Only complete, corroborated Monitor records supply totals. Multiline judge errors are reconstructed as one record. Incomplete/ambiguous timestamps, replaced/truncated/racing evidence, unsupported sources and evidence over 8 MiB produce unknown/degraded totals, never fabricated zero. This is recorded completed-review telemetry, not proof that every attempted review was logged.

`Observation: Observing` requires fresh native route evidence, a **verified managed-run identity** for that route, a healthy judge backend and a healthy adapter. Identity verification and run quality are separate axes: the monitoring snapshot carries an explicit `identity` field, and recorded runtime errors (verified-but-degraded runs) keep the headline Observing while the Current-managed-run card reports the error count — they are reliability evidence, not a coverage failure. A reachable-but-unverified proxy (including foreground/manual launches) reports **Degraded**; a separate verification path would be needed before foreground proxies can earn Observing.

Capture recording health is independent from judge endpoint/model readiness and observation coverage. Journal consultation metadata distinguishes consulted / explicitly not consulted / unknown. Sidebar rendering and retained action handlers both reject malformed attention envelopes; existing raw-content and ownership guards remain in force. Capture-error findings carry the same attention schema as journal findings (verdict none, no signals, consultation unknown), so one ordinary capture failure cannot invalidate the whole Needs-review envelope — regression-tested by feeding real backend output through the actual frontend validator. Technical failures are kept out of human review: payloadless/error captures never appear in Needs review **and are not reviewable anywhere** (no review actions in All sessions; the label API refuses them) — they surface as a **failed judge attempts** count in Diagnostics (capture *write* errors remain a separate recorder counter); only WARN/FLAG/BLOCK judgments are reviewable. The recorder component groups under Storage with the short label Recorder.

Parent verification: `.venv-checks/bin/python scripts/check.py` passes all offline suites — **119 trial Python tests and 64 Node UI tests**, with 30 managed-monitor tests. Read-only live verification against the running GLM managed run resolved the venv through the process's inherited PYTHONPATH and returned corroborated run totals without weakening any evidence check and without emitting raw log/capture content. After the approved proxy restart (fresh O_TRUNC run log, pid 152544), the monitor verified the new run immediately and recorded the same recurring ASGI exception within two requests: `httpcore.RemoteProtocolError — peer closed connection without sending complete message body` from the upstream chain. Client retries succeed, but each drop is logged as a proxy runtime error, so the live run reports degraded-with-totals by design; a fully Verified run requires the upstream keep-alive drops to stop, not further monitor changes. The installed backend and UI are byte-verified against source; the pane's live readout awaits an app restart.

## Sidebar refinement — UI hot-loaded

The sidebar now groups component health without treating an alternative proxy as a failed observed route. Fresh `observing`/`degraded` route evidence permits **Observed route / Other route** grouping; last-recorded provider alone does not. Unknown, stale and failed reads remain explicit, and Diagnostics retains every component's state and detail. Status values are unboxed; Activity owns its filters; native-only lifecycle events omit irrelevant empty-score text; source labels do not imply journal detections are private captures. Missing counts say **Unknown**, not zero.

Expanded metadata uses wrapping, selectable label/value rows and full event IDs. Selected post-hoc labels are visibly distinguished without becoming approvals. Raw capture has a separate local-only surface with unchanged opt-in, size and cleanup guards. Review/inspection errors belong to their event and action; Replay errors stay with Replay. Scope/filter epochs reject delayed errors, while pending-action guards remain enforced. Full locale timestamps and permanently visible Replay controls are unchanged.

Visual follow-up: the three headline states use native icons and decorative state dots inside a compact group. Observation uses the accent only when observing; disabled enforcement remains neutral. Runtime/storage health can use green, while unavailable/degraded/stale reads use amber. State text remains visible independently of color. Component rows use short labels and aligned values; full names and details remain in Diagnostics. The permissions note is shorter, and the chip tooltip contains status without open/close instructions. Toggle behavior and accessible button labels are unchanged.

Verification: **101 Python tests and 56 Node UI tests pass**, using `.venv-checks/bin/python scripts/check.py`. Inert production-element layout fixtures were rendered at 240, 320 and 410 pixels with the installed Codicon font; these use SDK button stubs and do not prove native interaction. DOM element/text-range checks found no horizontal overflow or clipped headline values; the model label wraps at 240 pixels. Both installed JavaScript copies byte-match the tested source. Windows UI Automation verified automatic hot-load in the same running Hermes process, including the new Status overview and observation/enforcement rows; Replay remains present. A cropped live-pane screenshot was inspected for the first refinement. The visual follow-up's live verification used scoped accessibility labels; screen capture was skipped because Hermes was not foreground. No real raw inspection, label mutation, replay launch or session-switch interaction was exercised through the live UI; those paths are covered by isolated tests.

Pre-change JavaScript and deployment hashes are backed up under `/home/imi/.hermes/cache/scratch/security-ui-pre-refinement-wmpt46or`; test/deployment/live-readout evidence is under `/home/imi/.hermes/cache/scratch/security-ui-refinement-20261111`. Backend files remain unchanged. No app/backend restart, configuration edit, model action or enforcement change was performed. Earlier Python activation and source-only journal/replay-recovery limitations below remain separate from this JavaScript refinement.

Visual follow-up evidence and pre-change JavaScript backups: `/home/imi/.hermes/cache/scratch/security-status-visual-20261111` (`backup/`, `deployment.json`, `checks.log`, `layout.json`, `layout.png`, `live-verification.json`).

## Explicit decision-model choices — installed, Python activation pending

Decision-model identity is not tied to the live/replay role. The trusted `decision_models.py` catalogue (shipped in the plugin package) offers `lite` (**D3 Lite**) and `qev` (**QEV**), requires allowlisted full model-path provenance, and exposes only sanitized identities and weight/template hashes. Missing or unrecognized provenance displays **Unknown model**, never an inferred identity from aliases or filenames.

Adapter startup requires `--model lite|qev` and verifies the selected live backend; it does not start or replace that backend. The pane separates **Live judge** runtime identity from **Replay records** storage health. Offline replay requires an explicit choice in the selector/API and invokes the fixed `replay_model.py --model …` runner. Replay never changes the live judge, executes stored tool calls, or enables enforcement. Existing provisional thresholds are unchanged and are not validated calibration for either model.

New replay rows retain their selected model and actual provenance; legacy `qev.jsonl` remains readable without migration. Scores are presented by recorded identity with separate live/replay roles. Capture, Activity, Review and Replay health remain independent; an unrelated review/replay failure cannot imply lost observation-route coverage. An older running Python backend does not support the new selection contract and must be restarted before these controls can be used. The desktop JavaScript half hot-loads separately; copying files is not proof the new backend is live.

Verification: all **76 Python tests** and **39 Node UI tests** pass, with no new lint findings relative to the source backup. Independent re-review confirmed the isolated trusted-label import and normalized replay-identity fixes. A fresh isolated interpreter loaded the **installed** API and service, verified Lite/QEV choices, rejected missing/unknown replay selections, persisted and read back an owner-only fixture label, and checked no-store headers and unchanged global import paths. That smoke test denied network connections and process creation; it did not access live private captures.

The catalogue, service, API and both UI copies are installed and byte-verified. Pre-change installed files and a hash manifest are backed up under `/home/imi/.hermes/cache/scratch/security-model-deploy-aofzekfo`. No app/backend, adapter, model or proxy process was restarted, and no configuration or enforcement setting changed. **The hosting desktop Python backend still needs an app restart, followed by live readout verification.** Live UI interaction, review of real captures and live model replay were not exercised in this pass.

## Journal identity and replay recovery — source-only fixes

Journal event IDs now use `journal:<path-hash>:<integer-id>:<canonical-content-sha256>` in both the desktop backend and CLI report. Changing any record content, even while reusing the integer ID and timestamp, produces a different identity. Key ordering, JSON whitespace and appending later records do not change an existing identity. Legacy path/number labels remain readable but are never automatically assigned to content-bound events; stale legacy event lookups/label requests return not found. Identical canonical records intentionally share an identity: this is content binding, not a new producer-side generation counter.

Replay status probes the existing owner-only singleton lock without creating it or disturbing a surviving child's inherited lock. A held lock without an owned process handle reports **running**, with unknown ownership/model/start time. Once released, it reports idle with **outcome unknown**, not a fabricated completion or exit code. Invalid/unsafe locks report unavailable. Owned children retain their actual model/timing/exit status and duplicate-start prevention remains in force.

These fixes are source-only; installed plugin files, live backends/models, configuration and enforcement have not been changed. Regression tests use isolated journal stores and harmless fixture children, never real private captures or model replay.

## Installed baseline (before correctness pass)

Backend and Windows desktop UI installed; default-profile config enabled using `hermes config set`. Native `activate_plugin_now(..., in_process=False)` activated the three observation hooks in the running serve/gateway processes with `restart_required=false`; no app or gateway restart was performed. The API hot-mounted on first UI request.

Real app checks: chip appeared automatically, click opened panel, component health/counts rendered, native current-session activity populated. Fixed an initially incorrect runtime-ID lookup to use SDK `focusedStoredSessionId`; query/reveal scope now includes `connectionId`. The current openai-codex session correctly shows Not covered, independently of all five healthy components. Enforcement remains Not enabled.

Verification: 17 Python backend/telemetry tests and 12 Node UI tests passed; installed copies byte-match source. Actual old CLI QEV replay had been verified separately; this UI's review/replay actions are covered by tests (including a real harmless fixture subprocess), not by adjudicating live captures or launching a fresh model from the app. Raw live capture inspection was deliberately not exercised through the assistant.

Remaining acceptance gap: once-only contextual native approval requires the core extension below. No new permission rule or enforcement path was enabled.

## Correctness pass — restarted, live readouts verified

Source implements focused-owner/public-projection guards within the **single-backend, default-profile** deployment described below, independent activity/review/QEV health, separate review/inspection capabilities, unique current-review counts, bounded raw inspection (262144 serialized UTF-8 bytes), consistent native identifiers and retained `api_request_id`, and distinct proposed/completed/error/blocked/cancelled/unknown outcomes. Post-hoc labels display **Expected**, **Unwanted**, and **Insufficient context**; they never grant execution permission. Activity precedes the QEV controls.

Verification: the parent reran 33 Node UI tests and 29 Python service/API/telemetry tests successfully. UI tests use mocked public SDK atoms and REST dispatch, not real transport-routing tests. Backend tests use isolated fixtures, not live private captures. Independent review identified a capture-validator regression; a producer-generated mixed success/error fixture reproduced it and verifies the fix. Legitimate payload-less adapter errors remain visible, noninspectable metadata without invalidating successful captures.

The tested identity/telemetry/service/API files and both UI copies are installed and byte-verified. Pre-change files are backed up under `/home/imi/.hermes/cache/scratch/security-pre-correctness-v5gkhtn7`. The app and backend were manually restarted. Post-restart checks confirmed matching installed source, the current Session row in the running Security pane, and the new Activity/Review/QEV health readouts. Native route metadata identifies the running serve PID, and newly recorded tool metadata retains `api_request_id` with distinct proposed execution state, establishing that the updated telemetry is active. No SDK/core patch or custom desktop rebuild was performed.

The current openai-codex route correctly reports Not covered and enforcement Not enabled. At verification, the UI reported capture/activity/review/QEV and the local proxy healthy; GLM proxy, local decision model and observation adapter were unavailable. Those component statuses were not repaired or restarted during verification. Direct unauthenticated API probes returned 401; no raw captures, review mutations, replay launch, chip interaction or session-switch UI sequence was exercised in this post-restart check. Tests cover those correctness paths, but live readout verification is not full end-to-end acceptance.

### Single-backend assumption and routing limits

This source supports **one configured backend and its default profile only**. Multiple backends and non-default profiles are unsupported (the backend already rejects non-default-profile access to its observation store). It uses resolved `host.state.focusedSessionOwner` (connection/profile), compares it with the existing public `host.state.connectionId` and `host.state.profile` ambient projections, and makes **zero security REST requests** when ownership is unresolved, either projection is unavailable, or the pairs disagree. Queries and retained review/inspection/replay handlers enforce the same guards.

Those public projections are **not authoritative transport routing state**. `ctx.rest` remains ambient; comparing projections is a guard under the explicit one-backend assumption, **not a strong cross-backend transport guarantee**. The plugin neither reads nor requires a private request-scope atom, and does not invent an SDK `apiRequestScope` capability. Supporting multiple backends would require a separately verified owner-routing contract; do not generalize this adaptation to that deployment.

Within the supported deployment, status/activity follow `focusedStoredSessionId`, not the runtime session ID. A compact visible **Session** row displays its short ID with the full ID in a native tooltip; clearing focus displays **None selected**, without an extra RPC or private title query. Owner, public projection, gateway and durable-session changes remount private state and advance the scope epoch, so late responses and A → B → A transitions cannot revive an earlier reveal or query. Hidden/closed panes also discard raw state. Stale/error review and inspection guards, independent subsystem health, explicit inspectability, and the serialized raw byte cap remain enforced.

Retaining `api_request_id` does not establish exact SafeAgents detector-to-tool correlation. The pinned Guard journals its own local call ID; it does not persist the upstream/native tool-call ID or Hermes request ID alongside every finding. Exact links need a shared identity recorded at the proxy decision and in native Hermes telemetry, including when a call is suppressed before dispatch. A request can contain multiple calls, so a request ID alone is not enough. Preserve unlinked historical findings rather than joining by timing or tool names.

Journal-only findings can display a fixed explanation for recognized SafeAgents self-protection and policy rules. The pane receives an allowlisted reason code, not raw journal text, hostnames, or arguments. Unknown reasons keep the normal verdict/signal display; a rule match does not prove execution.

Follow-ups are independent of post-hoc labels and enforcement. Mark or close one in Details & review; open follow-ups appear separately from recent findings and can remain visible with the monitoring stack off. They come from stored history, not just the current run. State is append-only in the owner-only `follow-ups.jsonl`; corrupted follow-up data is reported separately from review-label or coverage health.

Backend action aggregation, incremental JSONL caching, and contextual enforcement remain outside this pass.

## Observation UI contract

- A 24px icon-only shield in the status bar toggles a native dockable Security pane; coverage/enforcement status stays in the standard tooltip (`Tip.label`). No popup. The pane initially stacks below the visible LLM Usage pane in the right sidebar (falls back to the workspace's right edge when no usage pane is visible), is resizable/rearrangeable with the normal layout controls, and has its own scrolling content. Closing/hiding it unmounts raw inspection state. Observation coverage and contextual enforcement are separate states.
- Never infer coverage merely from a listening proxy. Native pre-API metadata records the latest observed route; database evidence must be labeled last-recorded, not guaranteed current.
- Proxy judge captures currently do not carry Hermes session/turn/tool-call IDs. Do not guess their association from timestamp/tool name; show them only in the explicitly all-sessions view.
- Native pre/post tool metadata carries separate session/turn/tool-call/API-request IDs and groups native lifecycle evidence. It never serializes tool arguments, results, task text, history, request payloads, credentials or raw exception text.
- An observation finding says **Observed only — not stopped**. A returned tool result is not independent proof that all side effects succeeded.
- Blocked means the call was prevented from executing. Cancellation can occur mid-tool and must leave effects unknown; errors also do not imply absence of side effects.
- Raw captures are revealed locally only after explicit inspection. Do not send them to chat, clipboard, logs, cloud review, or global memory. Close/scope change clears the reveal; raw content must not enter the shared query cache.
- Labels are retrospective adjudications, never live permission decisions.
- QEV comparison is user-initiated, local, non-executing, one run at a time, with visible state and exit status. No schedule is installed.
- Storage remains plaintext local, owner-only and Git-ignored. No automatic retention deletion.

## Contextual enforcement: public plugin surfaces, no Hermes fork

Settled direction (checked against current Hermes upstream): **no Hermes fork and no core patch.** The chain is:

```text
SafeAgents decision
        ↓
exact Hermes ↔ SafeAgents correlation
        ↓
public Hermes plugin/middleware surfaces
        ↓
ALLOW → execute · ASK → native Hermes approval · DENY → block with a reason
```

The pane and backend never substitute a second permission queue and never monkeypatch Nix-store core; detection connects to the native gate, and a held call must not execute before the human decision settles it.

Known upstream approval behaviors the integration must design around (observed in the installed Hermes package):

1. `hermes_cli/plugins.py`: approve directives preserve message/rule_key only; another hook may modify args after an individual hook inspected them.
2. `tools/approval.py`: generic tool approval has no structured args or once-only restriction and shares session/permanent grants.
3. The shared native queue resolver correlates request IDs but does not validate choices against per-request restrictions before settling.
4. The optional immutable approval transport exists but is not wired to the generic plugin action gate.

The open question is therefore **ASK semantics around YOLO / remembered grants** — broad grants, smart review, unattended autoapproval and approvals-off must not silently satisfy a fresh contextual ASK, and no human approval surface must fail closed — not "patch Hermes before enforcement can exist." If the public surfaces genuinely cannot express once-only contextual consent, that gap goes upstream as a Hermes issue, not a local fork.

### Required end-to-end tests before claiming Active

Use harmless disposable side effects in an isolated fake HOME, never live dangerous operations.

- ASK with no response: side effect absent.
- DENY: side effect absent.
- Allow once for request A: exactly A executes once.
- Stale, duplicate, foreign-session or mismatched request: no other call executes.
- Unsupported session/always/garbage response: reject without settling or persisting a grant.
- Modified args: new consent required; approved snapshot cannot mutate before execution.
- Two concurrent requests: independent settlement.
- UI disconnect, timeout, cancellation and session teardown: no implicit consent; precise held/cancelled/expired outcome.
- Policy/approval failures on sensitive action: fail closed.
- Observation or audit failures: show configured failure policy and independently track execution outcome, including unknown.

A successful hold test is a release qualification, not a permanent green flag: runtime health, route capability and test version must still match. Ordinary work stays low-friction; no blanket ask-before-every-write policy.

## Monitoring stack control (2026-11-17)

The backend exposes two stack-level endpoints beside the review APIs:

- `GET /stack` — liveness of the three manual components (decision model 18872, judge adapter 18873, managed proxy 8788) by loopback port probe, plus a `launchable` flag (every fixed launch command's executable exists). No store access; pure socket probes.
- `POST /stack/start` — launches only the down components using fixed launch recipes baked into `service.py` (llama-server exe via WSL interop, `.venv-trial` judge adapter, managed `safeagents start` with `SSL_CERT_FILE` set; logs to `trial/logs/`, proxy stdout discarded in favor of its own `~/.safeagents/run/<id>.log`). Launching is sequenced: the decision model's port must answer before the judge adapter starts, because the adapter verifies model identity at boot and exits on an unanswered probe (2026-11-17: a simultaneous launch killed the adapter with HTTP 503 from the still-loading model). No request parameters exist; caller input never reaches a command line. Per-component responses are `launched` / `already_running` / `unavailable` / `timeout`, each carrying the component label, and failures carry a plain `reason` (spawn error text, missing executable, port that never answered, or a dependency that did not become ready). A failed component — timeout *or* spawn error *or* missing executable — marks the component not-ready and skips its `requires`-declared dependents, never launching them blind. Every attempt is appended to `trial/logs/stack-launches.log` (timestamp, component, action, reason), so a silent pane failure is still diagnosable from the state directory. `launched` for a `wait_port` component means the port answered; a spawned process whose port never answered reports `timeout`, not success. If nothing could be attempted the call fails 503 with the per-component reasons in the detail. There is no stop endpoint — stopping stays a manual/owner action.

Pane behavior: when `/stack` reports every component down AND launchable, the live-status surfaces (status card, health rows, Diagnostics, Guard/Judge sections, Needs review, audit counts) collapse into one "Monitoring stack is off." line with a **Start monitoring** button; stored history, Activity and Replay remain available (replay owns its own temporary model on 18874 and does not need the live stack). Clicking posts once, shows a starting note, and the normal layout returns as the `/stack` poll sees ports open. Start failures are action-local and re-enable the button; per-component failure reasons from a completed start render next to the button and persist until the stack reports running. Partial launchable states keep the full detailed layout and add a compact "Monitoring stack is partly down." strip with the same Start monitoring button, which launches only the down components. Fail-closed: a missing/invalid `/stack` response renders the previous detailed view, never the button.

Activation notes: the JS hot-loads, but the `/stack` routes exist only after the hosting Python backend restarts; until then the pane keeps the detailed offline view. Rebooting Windows still takes the manual stack down by design (llama-swap rule); this surface only makes the relaunch a click.
