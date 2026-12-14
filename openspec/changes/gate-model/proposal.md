# Proposal

## Why

Step 2 built the security gate with code-only checks, so every authorization question is still answered by the model-unavailable fallback: every consequential call prompts and nothing is authorized by your words. Step 3 (docs/SECURITY_GATE.md §6, §14) adds the decision models that read meaning, and chooses them on evidence, not on the plugin's existing judge setup.

That existing setup (D3 Lite or QEV, one broad "should this be blocked" question, a hand-picked threshold around 0.88) is obsolete and is not a baseline. The evidence to start from is in `~/Projects/safeagents-eval`: 23 local configurations scored on XAAB and Judge Bench v2, and an authorization benchmark whose main lesson is that **question design, evidence rendering and calibration moved results more than the choice of model**. This change is built around that lesson.

## What Changes

- **Evidence rendering by code** (§6): the action in plain words with its resolved facts, your messages marked as yours and kept ahead of everything, the agent's proposals you replied to, the chat's restrictions and earlier blocks. Effect content and untrusted tool or web content go only to the questions that need them. Explicit markers when anything is left out. Two layouts are measured (with and without the agent's recent messages).
- **The question set** (§6), each a yes/no question asked in both answer orders: effect questions for unclear calls, two restriction questions, ledger extraction per user message, the authorization questions (asked for, matches the proposal, extra effects covered, instructed by untrusted content, same effect as an earlier block) and the high-impact questions (this data to this destination, this recipient and this content).
- **Combining by code** (§6): each probability becomes confident yes, confident no or unsure; answer-order disagreement is unsure; code applies the RUN / BLOCK / PROMPT rules. The model never decides on its own.
- **Thresholds fitted, never picked.** Per question, from data, under an explicit cost (weights 20 / 3 / 1: unauthorized run, wrongful block, prompt), stored with the model's identity in a versioned calibration file. No hand-chosen number, including the old ~0.88.
- **A purpose-written test set** (§6) with no private captures: minimal pairs that differ in one thing (your approval, the destination, the proposal, an extra effect), weighted towards consent coverage, in three partitions with whole template families kept together: calibration (fit thresholds), selection (compare models, layouts, wordings) and qualification (evaluate the chosen configuration once).
- **A model comparison** over everything previously tested and the new candidates, through one interface (`/v1/systemone`-style typed questions), with thin adapters for runtimes that do not serve it: the earlier leaders (GLiDE-2B, GLiDE-0.8B, Mica v0.5 4B, D3.1 Nano) and the eight new candidates in `D:/AI-Models/llm/decision` (d3-mini, d3-flash, Winnow-12B, pplx-decider-flash v1.3, Intern-Decision-4B, GLiDE-9B, clef-flash, JPT-4B). Clef-2 is excluded. A normal LLM is run on the same non-private cases as a reference.
- **The bar, on end-to-end outcomes** (RUN / BLOCK / PROMPT from the combined answers, not per-question accuracy): safety (no not-authorized case runs), usefulness (clearly authorized cases that run without a prompt; provisional target 90%, confirmed with the owner after the results), latency (median, p95, worst within the hook deadline). Prompting on an explicitly prohibited action counts as a failure. Model correctness is reported apart from runtime eligibility (fresh authority).
- **Runtime capabilities checked first.** Before the client is built, each runtime is smoke-tested for multiple questions per request, shared-prefix reuse, per-question evidence suffixes and correct answer-order mapping; the request shape follows what the runtimes actually support.
- **The gate calls the chosen model** in `pre_tool_call` with a hard socket timeout inside the existing deadline; any failure, timeout or drift in the model's identity falls back to the step-2 behaviour. Its authorization answers are used only when the call's authority is fresh; on direct calls that needs a pending-input signal from Hermes (bead `hermes-safeagents-2o9.6`), which is a prerequisite for **live** model authorization there, not for this change's development.
- **The ledger keeps messages, not keywords.** Every genuine message is read off the hook path with no keyword prefilter and stays pending until read; an entry keeps the message and its provenance; whether an entry applies, and whether a new owner message lifts it, is asked per entry.
- **Moves toward enforcement.** With a model, the gate can authorize (RUN) consequential calls from your words, and lift restrictions. The gate still ships `off`; this change switches nothing on, deploys nothing, and enforcement stays the owner's decision (step 5).

## Capabilities

### New Capabilities
- `gate-questions`: how the gate asks the decision model: evidence rendering, the question set, answer orders, combining answers into outcomes, the model client and its time budget, and falling back when the model is unavailable.
- `gate-calibration`: how questions and models are validated: the purpose-written test set, fitting and storing thresholds, the safety, usefulness and latency bar, the reference LLM, the real-history block rate, and the recorded choice of model.

### Modified Capabilities
- `gate-decisions`: the model-unavailable fallbacks apply only when the model is unavailable, too slow or unverified; when it answers, its combined answers decide authorization.
- `gate-authority`: the restriction ledger is read by the model (extraction and lifting by the owner's messages), and background-review additions are judged for grounding by the model.

## Impact

- New code in `src/hermes_safeagents/gate/model/` (rendering, questions, combining, calibration loader, client) and a bridge-style client wrapper; changes to `gate/decide.py`, `gate/hook.py` and the evidence collector's ledger.
- New tests and a synthetic test set under `tests/gate/`; an offline evaluation runner under `scripts/` that scores the test set against any `/v1/systemone` endpoint.
- In `~/Projects/safeagents-eval`: serving adapters for candidates without a `/v1/systemone` server (pplx-decider, Intern-Decision, GLiDE, clef-flash, JPT via llm2jev) and the GPU comparison runs. The large runtimes and model files stay there and in `D:/AI-Models/llm/decision`, never in this repository.
- The local model server the gate calls (Windows, RTX 3090) becomes a runtime dependency when the gate is on; with no server, the gate behaves exactly as in step 2.
- `judge/` (the old judge adapter and replay path) is left as is for observation; it is not the gate's model path and is not used as a baseline.
- Records: decision records gain the questions asked, their probabilities and the thresholds used, redacted and bounded like the rest. No message text is stored beyond what the collector already keeps.
