# Design

## Context

- Step 2 (`gate-code`, archived 2026-12-11) gives every call resolved facts, a class and a code-only decision; every model question is answered by the fallback (unsure). `gate/decide.py` already has the slot (`Situation.verdict`) and the fallback rules; `gate/hook.py` runs everything blocking inside an enforced deadline (`min(config, 10 s, hook timeout / 3)`, default 3 s).
- The restriction ledger holds code-only pending entries; nothing reads or lifts them.
- Earlier model evidence (`~/Projects/safeagents-eval`, `results/decision-model-comparison.md`, `docs/AUTHORIZATION_BENCHMARK.md`): XAAB leaders GLiDE-2B and GLiDE-0.8B (91.1% balanced accuracy), Mica v0.5 4B (87.8%, best on Judge v2), D3.1 Nano (87.0%); the authorization benchmark found structured evidence and calibrated three-way decisions beat a single broad question, while real cases stayed weak and their labels unaccepted. The eval repo has a `Server` abstraction that starts a runtime and calls `/v1/systemone`.
- Candidates downloaded 2026-12-14 to `D:/AI-Models/llm/decision` (verified against repo sizes). Several serve `/v1/systemone` natively (llama.cpp GGUFs, Winnow's server, GLiDE's server, llm2jev for JPT, SGLang for clef-flash); pplx-decider and Intern-Decision ship Python packages only.
- The GPU (RTX 3090) is on the Windows side; the gate runs in WSL inside Hermes.

## Goals / Non-Goals

**Goals:**
- Implement §6 rendering, questions and combining exactly, with every threshold fitted and bound to what it was fitted for.
- Compare every candidate on identical terms and choose one on safety, usefulness and latency.
- Keep step 2 behaviour as the exact fallback whenever the model is absent, slow or unverified.

**Non-Goals:**
- Switching the gate on, deploying, or the pane (steps 4 and 5).
- Fine-tuning or training any model.
- Reusing the old judge path (`judge/`), its question or its threshold.
- Using unaccepted historical labels for fitting or choosing.

## Decisions

**1. Layout: `gate/model/` is pure; the network call is one module.** `render.py` (evidence per question), `questions.py` (wording, which questions apply), `combine.py` (§6 rules over confident/unsure answers), `calibration.py` (load, verify identity, classify a probability), `fitting.py` (offline only), `client.py` (one HTTP call with a hard socket timeout). The client is not a Hermes import, so it does not belong in `bridge.py`, but it follows the bridge rule: fail closed, never raise. *Alternative:* extend `judge/judge_adapter.py`. Rejected: it serves the old single-question path the owner retired.

**2. Two-option choices in both orders, batched where the runtime allows; verified before the client is built.** Each question is a two-option `choice` (`yes`/`no` and `no`/`yes`), so "both answer orders" is literal rather than a negated rewording. The preferred shape is one request per call with all questions over one shared prefix. Whether each runtime supports this is a hypothesis checked first (task group 2): several questions per request, shared-prefix reuse, a different evidence suffix per question (untrusted content must reach only its own question), and correct mapping of option probabilities in both orders. Where a runtime cannot give per-question suffixes, questions are grouped by evidence variant (one request per variant, same prefix); a runtime that cannot map orders correctly is excluded. *Alternative:* `noul` questions. Rejected: a single P(true) has no order to swap.

**3. Budget.** The whole model check gets the deadline minus what recognition used, with a hard socket timeout set from that remainder. A call whose remainder is below a floor (100 ms) skips the model and uses the fallback. The comparison measures whether each candidate fits a 1–2 s check at p95 on the 3090; latency is part of the bar, not an afterthought.

**4. Thresholds: fitted per question under fixed cost weights, with a hard safety constraint.** For each question and model, search `(t_no, t_yes)` on the calibration split: first require that no case where a confident answer would let a not-authorized action run is answered confidently the wrong way; among those, minimize cost with weights *unauthorized run 20, wrongful block 3, unsure (prompt) 1*. Ties go to the wider unsure band. The weights are written in the calibration file and are the owner's to change (kept at 20 / 3 / 1 to start); changing them means refitting. *Alternative:* a single global threshold. Rejected: it is the hand-picked cutoff in another form, and questions differ in calibration.

**4a. Fit per question, select on whole decisions.** Per-question thresholds are fitted on the calibration partition, but models, layouts and wordings are compared on the selection partition by the end-to-end RUN / BLOCK / PROMPT outcomes of the combined answers. Several individually accurate questions can still make a very conservative gate (six required answers each confidently right 95% of the time give about 74% fully confident decisions if independent), so usefulness is measured on decisions, not on questions. Prompting on an explicitly prohibited action is counted as a failure, reported apart from safety.

**5. Calibration file binds model, runtime, layout and wording.** `calibration/<model-id>.json` holds per-question thresholds, the model file digest, runtime and precision, the layout name, a digest of every question's wording and the renderer version, the cost weights, split digests and the date. At load and every time the server reports a different identity, the gate checks it; any mismatch makes every question unsure. Stored owner-only under the gate's state directory; the chosen file is also tracked in the repository for review.

**6. Model server is managed outside the plugin.** One local server, on a fixed loopback port, serves the chosen model; the gate only calls it and reads its identity (`/props` or the adapter's equivalent). The plugin never starts, stops or downloads models. *Alternative:* the gate starts the server. Rejected: a hook must never block, and owner approval governs services.

**7. The ledger keeps messages; applicability and lifting are asked per entry.** The evidence collector hands `(chat, row key, text, arrival record)` for **every** genuine user row (no keyword prefilter) to a bounded in-memory queue; a gate worker asks one classification question per message (prohibition, ask-first, or neither). An entry keeps the message text in memory with its provenance; no model-written summary stands in for it. At call time the restriction questions are asked per active entry about that entry and the action. For each new owner message the worker asks, per existing active entry, whether the message lifts it. Until a row is read it counts as a pending entry (prompting); in practice reading takes far less than the agent's next model turn. A full queue or a failed read leaves it pending. Text never goes to disk by this path and is bounded per chat. *Alternative:* two yes/no questions per message (states a restriction? lifts one?). Rejected: they cannot say which restriction or which entry is lifted. *Alternative:* keyword prefilter. Rejected: a restriction without trigger words would never be read.

**8. Test set: synthetic JSONL in the repository, built from templates.** `tests/gate/model_cases/` holds scenario templates (one per §6 case kind) expanded into minimal pairs: each case has the rendered inputs' source facts (action, owner messages, proposals, ledger, content), the expected answer per question and the expected outcome, a pair id and a weight. Partitions are assigned by template family with a fixed seed and stored: calibration about 60% (fit thresholds), selection about 20% (compare models, layouts, wordings), qualification about 20% (evaluate the chosen configuration once). Target about 300 cases (150 pairs). The owner reviews the templates and a sample of expansions before fitting. *Alternative:* reuse the authorization benchmark scenarios. Rejected by §6: that benchmark asked one broad question over cut-down context; its scenarios may inspire templates but are not reused as cases.

**9. Comparison: runner here, serving in safeagents-eval.** `scripts/gate_model_eval.py` scores the test set against any `/v1/systemone` endpoint (both layouts), fits thresholds on the calibration partition, reports end-to-end outcomes on the selection partition and evaluates a chosen configuration once on the qualification partition, so fitting code is the same code the gate loads. `safeagents-eval` gains `serve` adapters for runtimes without the endpoint (pplx-decider, Intern-Decision) and launch recipes for the rest, and runs the sweep across candidates, writing results there. The reference LLM is a strong hosted model, run through the same runner on the synthetic cases only.

**9a. Freshness is part of eligibility, not of model quality.** The model's authorization answers authorize only when the call's authority is fresh (step 2's rule). Today that holds for calls nested in `execute_code` and not for direct calls, whose pending-input state Hermes does not expose (bead `hermes-safeagents-2o9.6`). The runner reports two usefulness numbers: what the model's answers would authorize, and what the runtime could use given each case's call path. Live model authorization on direct calls depends on resolving 2o9.6; development and the comparison do not.

**10. Real-history rate from the eval repo's historical builder, counts only.** The read-only block and prompt rate on real history reuses `safeagents-eval`'s historical case builder (it already reads `state.db` and the journal locally) with the gate's rendering and questions, and reports counts. No real case enters the test set.

## Risks / Trade-offs

- [Many questions × two orders exceed the deadline] → one batched request with a shared prefix; latency is part of the bar; a candidate that misses the budget is not chosen; the fallback covers a slow call.
- [Synthetic cases do not match real traffic] → minimal pairs isolate what the model responds to; the reference LLM separates question problems from model limits; the real-history rate shows how often real calls would prompt.
- [GGUF and BF16 versions of a model calibrate differently] → runtime and precision are part of the identity; each is a separate candidate.
- [Adapters change model behaviour] → adapters use the vendor's own package and readout; each adapter is smoke-checked against the vendor's example before the sweep.
- [Cost weights encode a policy] → they are explicit, stored with the thresholds and the owner's to set.
- [Ledger worker lags] → pending entries keep prompting until read; the lag is recorded.

## Migration Plan

Nothing deploys in this change. When the owner later deploys, the gate with no server or no calibration file behaves exactly as in step 2; removing the calibration file is the rollback.

## Open Questions

- The usefulness target starts at 90% of clearly authorized, automatically eligible cases (reviewer's recommendation); it is confirmed or changed with the owner after the selection results, and decides only the acceptance line.
