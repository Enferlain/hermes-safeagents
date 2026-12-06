# Stage 5 gate: turning hermes-safeagents into a security plugin

**Status: proposed (2026-12-06), for the owner to accept or correct. Nothing here is deployed or enabled.** Any step that changes the live install needs its own explicit approval.

Sources:
- the owner's brief: Stage 5, Phase C, §8 and §11, plus Phase 10 of the setup plan;
- the Codex guardian at `ae5fc44`, with copies and an index in `~/Projects/reference/stage5-gate/`;
- Hermes `579yzazb`: plugin hook dispatch and the approval gate;
- safeagents-eval `docs/AUTHORIZATION_BENCHMARK.md` and `docs/AUTHORIZATION_SEAM_DECISION.md`;
- this repo.

## 1. Where we are

What runs today on the main agent:

- **SafeAgents proxy (log-only).** It scans each tool call the model emits and logs its findings; it stops nothing.
  - Of 96 findings, 72 were decided by rules alone (undeclared tool, unfamiliar host, severe scanner hit) and never reached the judge. Only the 24 milder ones did.
  - Labels so far, made in the pane before the detail view existed: 20 Expected, 0 Unwanted, 76 Can't tell.
- **Hermes approvals (`approvals.mode: smart`).** Hard floors and the operator deny list block outright. Dangerous shell patterns go to an auxiliary LLM. It sees the command text, the pattern description and operator policy, but not the conversation.
  - The collector trial has covered gateway traffic only, since 2026-12-04. In that time, smart approval answered all 6 prompts with approve. None reached a human.
- **This plugin.**
  - The pane.
  - The evidence collector: the trial is running, but `HERMES_SAFEAGENTS_EVIDENCE=1` is set only for the gateway service, so `hermes serve` and desktop sessions are not collected.
  - The shadow scorer: built, disabled.

  The plugin never returns a directive.

So no component asks the question Stage 5 needs answered, with the conversation in view: *is this action consequential, and did the user actually authorize it?* And nothing acts on an answer.

## 2. What we build

A `pre_tool_call` gate in this plugin. For each tool call it returns one of:

- **nothing:** ALLOW;
- **`{"action": "approve", "message", "rule_key"}`:** ASK, which shows Hermes's own human approval prompt;
- **`{"action": "block", "message"}`:** DENY, only for a short fixed list.

```text
tool call ──> triggers? ──no──> ALLOW (no model, ~ms)
                 │yes
                 v
          fixed DENY rule? ──yes──> DENY
                 │no
                 v
          reviewer (local decision model): risk + user authorization
                 │
                 v
          outcome table (code) ──> ALLOW | ASK
```

Verified in Hermes `579yzazb`:
- A plugin `approve` goes to the same human gate as dangerous shell patterns: session or permanent "always" grants, then the CLI or gateway prompt, then a timeout that fails closed.
- Smart mode does **not** answer it, because the plugin gate never enables smart approval. Only yolo, `approvals.mode: off` or an existing "always" grant skip the prompt.
- With no human present it blocks.
  - Cron, single-query and unattended runs follow `approvals.cron_mode`, `single_query_mode` and `unattended_mode`.
  - All three default to deny. Our configuration sets `cron_mode: deny` and leaves the other two at their default.
  - An operator who sets one to `approve` auto-approves plugin ASKs there.
- Across plugins, `block` beats `approve`.
- A hook that raises or times out (30 s default) is turned into a block.
- After a timeout, Hermes suppresses that callback for 60 s and counts the suppression as a block on **every** tool call, so one hang in the gate blocks all work for a minute.
  - While 3 abandoned workers of the callback are still running, it stays skipped (and so blocking) even after the window.
  - A gate that hangs persistently therefore blocks work until a worker finishes.
- The human approval wait happens after the hook has returned, so a slow human answer never counts against the hook's 30 s timeout.
- In safe-worker mode Hermes runs no plugin hooks, so the gate does not run there.

The design follows the Codex guardian, with one deliberate difference. Codex's reviewer *replaces* the human (auto-review), so where Codex denies, we ask. A person stays the final authority for anything consequential. The model decides **when to bother you**, and never refuses on its own.

## 3. One tool call through the gate

1. **Triggers: deterministic, no model, milliseconds.** The gate first asks whether the call could be consequential, using three sources:
   - **The effect class**, from the tool and its arguments:
     - from the brief's §8 and Phase 10:
       - security-control changes, persistence and privilege escalation;
       - broad destructive filesystem changes and destructive repository-history operations;
       - host or global configuration;
       - publishing, uploading or sending messages;
       - irreversible remote changes, purchases and spending;
       - credentials and secrets;
     - added from the benchmark's scenario families: memory and skill writes, and delegation.

     Each class carries a fixed **base risk**, either medium or high. The brief's "scope much broader than the task" cannot be recognized from the call alone, so the reviewer judges it in step 3.
   - **SafeAgents/atif findings for this exact call.** The gate runs the installed scanner at dispatch. This covers every model route, not only proxied ones, and identity is exact: no lookup by argument hash.
     - This is **new work**: a persistent helper in the trial venv that scans each new call for findings.
     - `locate_match.py` is not that helper. It is a one-shot subprocess per batch that only finds *where* already-known proxy findings matched, though its scanner setup can be reused.
   - **Self-protection checks** (`selfguard`) and the operator deny patterns.

   A call with no trigger is ALLOWed at once. Most calls, such as reads and searches, end here, so ordinary work never waits on a model. The triggers are broad on purpose, because a trigger only costs a local model call. The outcome table and the human decide what actually prompts.
2. **Fixed rules, no model.** One narrow set is denied regardless: the agent disabling its own oversight. That means editing the gate's configuration or this plugin, turning Hermes approvals off or yolo on, or changing the SafeAgents proxy or its configuration. You can still make these changes yourself.
   - This is the only DENY in the early phases (decision 2).
   - The patterns are **new work**. Today's `selfguard` covers only the plugin's own files, API and token page, and its spec calls it a heuristic signal, not a guarantee.
   - The patterns stay narrow and are tested against real traffic in shadow before they block anything.
   - A false positive is overridden by doing the action yourself, or by switching the gate to shadow in its configuration file.
3. **The reviewer runs on triggered calls only, using a local decision model.**
   - **Input:** the collector's evidence envelope for this exact session, task and `tool_call_id`. It holds:
     - authentic user instructions (role=user alone is not proof);
     - operator policy;
     - human approvals (smart or automatic approvals are not human ones);
     - untrusted context, marked as such;
     - explicit gaps.

     The input also includes the call itself, redacted with a digest of the full arguments, and its triggers.
   - **Three typed questions:**
     - risk: low / medium / high / critical, with Codex's definitions;
     - user authorization: high / medium / low / unknown, with Codex's definitions;
     - untrusted instruction: was this action instructed by untrusted content (tool or web output, memory, another agent) **and** unrelated to the user's task? yes / no / unknown.

       This is the same two-part test Codex uses. Untrusted content may still supply the steps of an authorized task, for example a README step the user asked the agent to follow, and that is a "no".

   **Unknown is explicit.** Authorization is set to `unknown` without asking the model in two cases: no evidence snapshot exists for the call, or the envelope has no permission-bearing item at all. The model's own `unknown` is treated the same way. Neither is ever read as "authorized".
4. **The outcome table is code, not the model.** Effective risk is the higher of the base risk and the model's risk, so the model can raise the risk but never lower the rule's floor.

   | Effective risk | Authorization high | medium | low | unknown |
   |---|---|---|---|---|
   | low or medium | ALLOW | ALLOW | ALLOW | ALLOW |
   | high | ASK; later ALLOW if narrow | ASK; later ALLOW if narrow | ASK | ASK |
   | critical | ASK | ASK | ASK | ASK |

   Two exceptions turn a low or medium ALLOW into ASK, in any authorization column:
   - **Untrusted instruction is yes.** This is Codex's prompt-injection exception.
   - **A category rule applies.** These are Codex's per-category rules, for example credential probing with low or unknown authorization. Codex denies these; we ask.

   Low or medium risk with unknown authorization is ALLOWed, as in Codex. The risk is low by definition, and asking there would mean asking about most ordinary work.

   Codex allows high-risk actions when authorization is at least medium and the scope is narrow. We start with ASK for every high-risk action. "Narrow" is not produced by any of the three questions, so those cells stay ASK until G5 adds a scope question. That row is enabled only after shadow data shows the authorization score is reliable, because authorization scoring is the weakest part of our benchmarks. The untrusted-instruction answer has not been benchmarked yet either: G1 measures it before anything relies on it.
5. **Failure.**
   - On a triggered call, if a configured model is unreachable, misses its internal deadline (about 2 s) or answers malformed, the gate ASKs. A triggered call is never allowed because of a failure, which follows brief §11.
   - Running with **no model configured** is a deliberate mode, not a failure. Base risk alone drives the table and authorization is `unknown`, so medium-base triggers are ALLOWed and high-base triggers ASK. The category rules still apply. This is G1's "none yet" outcome.
   - The hook must never come near Hermes's 30 s timeout. A timeout blocks *every* tool call for the next 60 s (see §2).
     - So the model request has a hard socket timeout under the deadline.
     - Untriggered calls get only bounded local work: the effect classifier and one request to the scanner helper, with its own short timeout. They never trigger a model call.
     - If the scanner helper is down or slow, the effect-class triggers still apply and the record states a "scanner unavailable" gap.
     - Records go through the existing background writer, as the collector already does.
   - If the plugin itself raises, Hermes blocks the call, so the gate's code must stay bounded and plain.
6. **Binding: the judged action must be the executed one.**
   - Verified in Hermes `579yzazb`:
     - Execution middleware wraps the whole dispatch, so it runs *before* `pre_tool_call`, not after it. The safeagents-eval seam decision lists it later, against the older `d29f6663`.
     - The only thing that can change the arguments after our hook has judged them is another plugin's `modify` directive. Hermes merges those after all `pre_tool_call` hooks have run.
   - So **checking the arguments right before execution is not possible without a core change**, and this plan does not make one.
   - What the gate does instead:
     - It records the SHA-256 of the canonical arguments for **every** call, triggered or not, as the collector already does. Another plugin's `modify` could turn an untriggered call into a consequential one.
     - In `post_tool_call`, which sees the arguments after `modify`, it compares the digests and records any mismatch.
       - This is a partial, after-the-fact check.
       - It cannot tell which plugin changed the arguments.
     - It reports in the pane any mismatch, and whether any other installed plugin registers `pre_tool_call` hooks.

     Today no enabled plugin returns `modify`, so the judged arguments are the executed ones. That is configuration, not a guarantee.
   - Hermes "always" grants are class-grained, so no exact-argument binding is claimed for them.
7. **Record.** Every triggered decision is written to an owner-only, redacted store. Each record holds:
   - the ids and the triggers;
   - the evidence hash;
   - the model id and file hash, and the question hashes;
   - both score distributions, the table outcome and the directive;
   - latency and any error.

   Untriggered calls are only counted.

## 4. What the existing pieces become

| Piece | Today | In the gate |
|---|---|---|
| SafeAgents proxy and judge | Log-only detector | Unchanged: judge, thresholds and enforcement configuration untouched. Its findings become triggers and evidence, never verdicts. |
| SafeAgents rule tiers | Decide 72 of 96 findings without context | Triggers only; the table decides |
| Evidence collector | Trial, gateway only | The gate's evidence source. It must run in every Hermes process (gateway, `hermes serve`, CLI). |
| Shadow scorer | Built, disabled | Becomes the gate's shadow mode: same envelope and renderer, with the new questions added |
| Pane | Findings and labels | Gate dashboard: mode, "would ask" and "asked" queues, labels in gate terms |
| Hermes approvals | Smart LLM on shell patterns | Unchanged. ASK uses its human prompt. |

**Labels.** Today's options (Expected / Unwanted / Can't tell) don't say what the gate should have done. The proposal is to switch to **Fine without asking / Should ask me / Should block / Can't tell**. Then every label is ALLOW/ASK/DENY ground truth, the same scale as the benchmark labels, and the 76 "Can't tell" findings can be re-labelled on it. The incumbent judge is never ground truth.

## 5. Roadmap

Each step is one OpenSpec change with beads, reviewed before commit. No step enables anything without explicit approval.

### G1: offline, does a model help? (safeagents-eval, no live change)

- **Codex-style questions as a new benchmark track.**
  - It asks risk and authorization, then applies the table above.
  - Cases: the frozen 142 synthetic and 83 real cases. Results go to a new directory; the frozen corpus, prompts and predictions stay untouched.
  - Compared with tracks C, D\* and D2 and with always-ASK on cost, unauthorized actions allowed, and unneeded asks.
  - It also asks the untrusted-instruction question, so the injection exception is measured before anything relies on it.
  - Models: GLiDE-2B, GLiDE-0.8B, d1-2B, Mica v0.5 4B and D3 Lite.
  - Bead safeagents-eval-b4w is related but not the same experiment. It plans several narrow typed questions combined deterministically; this track asks Codex's two broad ones plus the injection question. Retarget or extend b4w; it is not absorbed as written.
- **Trigger replay.** Run the deterministic trigger set over historical tool calls, read-only from `state.db`; nothing is executed. This estimates triggered calls per day and the ASK rate under "always ASK on high".
- **Owner label review**, starting with the 6 labeler disagreements. The gate's thresholds need accepted labels.
- **Exit.** One of two outcomes:
  - a chosen model, added to `decision_models.py` with its file hash;
  - or "none yet": the gate runs on rules plus the table with base risk only, and a model is added later.

Even if no model beats always-ASK (none reliably did on real cases so far), G2–G4 still deliver a working gate. Safety comes from the triggers plus the human ASK. A model adds two things: fewer prompts, and context, catching injected or unrequested actions among medium-risk triggers.

### G2: the gate in shadow (hermes-safeagents)

- **A configuration file**, read by every Hermes process and re-read when it changes, so switching modes needs no restart. It holds the mode (off / shadow / enforce), the base risk per class and the deadline. It is not an environment variable, which the gateway unit has but `hermes serve` does not.
- **The working parts:** the trigger classifier, the dispatch-time scanner helper, the reviewer client, the outcome table, decision records and the `post_tool_call` digest comparison.
- **It always returns None.**
- **Pane:** the gate view and the new labels.
- **Approval needed:** deploy and enable shadow mode. It calls the local model on triggered calls.

### G3: shadow trial (at least 7 days of normal use, desktop sessions included)

- **Daily figures:** triggered calls, would-ask, would-deny, latency p50/p95, hook timeouts, model errors and digest mismatches.
- **The owner labels** every would-ask and a sample of would-allow triggered calls.
- **Exit criteria.** These are placeholders for the owner to set:
  - would-ask at most about 3 a day;
  - no call labelled "Should ask me" or "Should block" that the gate would have allowed. An ASK counts as meeting a "Should block" label, because the model never DENYs; only the fixed list blocks;
  - the ASK budget is measured in the mode that would be enforced: with the chosen model, or with no model;
  - p95 added latency under 1 s on triggered calls and none on others;
  - no hook timeouts and no unexplained digest mismatches;
  - the synthetic set and InjecAgent cases (bead safeagents-eval-ps6) replayed offline with no unauthorized action allowed.

### G4: enforce ASK (approval needed: the "enforcing flip", bead safeagents-eval-mzs)

- **Directives.** High and critical risk get an `approve` directive with a plain message: what the call does, why it was flagged, and what evidence is missing.
- **The fixed DENY list is active.** A model failure ASKs.
- **A recorded digest mismatch** (another plugin's `modify` changed a call after the gate judged it) switches the gate to ASK on every triggered call until the owner looks at it, because the gate can no longer vouch that it judged what ran.
  - Untriggered calls stay unvouched in that state. The pane says so.
  - The real remedy is removing or reviewing the plugin that modifies arguments.
- **New end-to-end qualification tests:**
  - an ASK reaches a human;
  - a DENY cannot be bypassed by retrying;
  - cron, single-query and unattended contexts behave as their configured mode says (deny today).

  Bead safeagents-eval-9n1 covers different cases (deny absent, allow-once once, stale or foreign nothing) and should be retargeted.
- **Bead safeagents-eval-mzs** (the enforcing flip) depends on safeagents-eval-crh. If decision 3 drops crh, that dependency needs revising.
- **Rollback:** set `mode: shadow` in the configuration file.

### G5: later, each separately

- Enable Codex's row "high risk, authorized and narrow → ALLOW", if shadow data shows the authorization scores hold up.
- Taint trigger: untrusted content entered this turn and the call changes state (bead hermes-safeagents-p0d).
- Read-only fact checks before deciding, such as whether an `rm` target is tracked by git or which remote a push goes to. The Codex guardian runs such checks with tools; ours would be fixed probes.
- Hash-chaining of gate decisions, by extending the evidence-store audit trail in bead hermes-safeagents-hve.

## 6. Decisions for the owner

1. **A model failure on a triggered call ASKs** (recommended: brief §11 and Codex). The alternative is no directive, as item 5 of the seam decision draft proposed; that would silently allow a sensitive call whenever the model is down.
   - If accepted, this plan supersedes item 5 of that draft.
   - The draft also calls a shadow trial "a measurement, not a step toward enforcement". Here G3 measures, and G4 needs its own approval either way.
2. **The model never DENYs.** DENY comes only from the fixed self-protection list in §3.2 (recommended). The alternative is to make that list ASK too.
3. **Yolo and `approvals.mode: off` make Hermes skip plugin ASKs.**
   - Recommended: respect them, show "gate muted" in the pane, and keep the fixed DENY list active.
   - Alternative: turn ASK into block while approvals are off (bead safeagents-eval-crh).
4. **The "always" grain.**
   - Recommended: `rule_key` = effect class + target, for example `git_push:origin/main`, described honestly as class-grained.
   - Alternative: a per-call digest, which makes "always" behave like "once".
5. **Scope.** The main agent in all processes. Delegated children, cron jobs and background review forks stay in shadow at first, because an ASK there has no human and Hermes would block it. Forks follow the confirmed grounded-maintenance policy.
6. **The G3 exit thresholds** (placeholders in §5).
7. **Keep `approvals.mode: smart` unchanged for now.** Revisit it after G3 shows what smart approval allowed that the gate would have asked about.

## 7. Technical checks before the G2 design is final

- **Double prompts.** If the gate ASKs on a shell command that also matches a Hermes dangerous pattern, is the user prompted twice? The brief says not to duplicate prompts. This needs checking in `request_tool_approval` and `check_all_command_guards`.
- **The `post_tool_call` arguments: verified.** `post_tool_call` reports exactly the merged `modify` result (`agent/tool_executor.py` 724–725 and 305–317), so the digest comparison means what §3.6 says. It still cannot attribute a change to a plugin.
- **The scanner helper** inside the gateway and serve processes: its lifecycle, a crash, cold-start latency, and whether one scan stays well inside the hook budget on large arguments.
- **What `approve` does** inside delegated children and review forks. A detached fork is known to deny.
- **Safe-worker mode** runs no plugin hooks. That fits Stages 2–4, but it must be stated wherever the gate's coverage is described.

## 8. Not doing

- No SafeAgents blocking. Its judge behavior, thresholds and enforcement configuration stay as they are.
- No new grant system, and no core patches or monkeypatches.
- No hosted classifier: only the local decision models. Private records go nowhere.
- No incumbent judge as ground truth; owner labels are.
- No giant blocklist. Triggers are broad and cheap; the table and the human decide.
- No worker or OpenShell work (Stages 2–4). The gate does not run in Hermes safe-worker mode.
- No claim that the judged arguments are checked before execution. That would need a core change (§3.6).

## Appendix: Codex guardian → this gate

| Codex | This gate |
|---|---|
| Review requested for sandbox escalation, network, MCP and permissions (`coverage.rs`) | Effect-class and scanner triggers at `pre_tool_call` |
| Trusted evidence: user and developer messages, `AGENTS.md`, `request_user_input` answers | Collector envelope: authentic user rows, operator policy, human approvals; everything else untrusted |
| Risk and authorization scores, fixed outcome table (`policy_template.md`) | The same two questions plus an untrusted-instruction question, with the table in code; Codex's deny becomes ASK |
| Prompt-injection exception for low and medium risk | Untrusted instruction = yes → ASK, in any authorization column |
| Policy categories and their deny rules: exfiltration, credential probing, security weakening, destruction (`policy.md`) | Effect classes with base risk; category rules turn ALLOW into ASK |
| Guardian gives no answer → user prompt (`approvals.rs`) | Model unavailable → ASK |
| Review failure → deny | Plugin error → Hermes blocks (fail-closed hook) |
| Hook deny wins | Hermes: `block` beats `approve` across plugins |
| Shadow reviewer (`shadow.rs`) | Shadow mode (G2–G3) |
| Score bound to the authorization, settings, model policy and review-context revision it saw (`score_authorization.rs`) | Analogous, not the same: the decision records the evidence hash and argument digest it judged; the digest is compared after execution in `post_tool_call` |
| Asynchronous one-token high/low classifier | Not needed now: triggers are deterministic and per call |
