# Tasks

## 1. The test set

- [ ] 1.1 Write scenario templates under `tests/gate/model_cases/` for every §6 case kind, each declaring the facts (action, owner messages, agent proposals, ledger, effect content, untrusted content), the expected answer per question and the expected outcome; verify with a test that every §6 case kind has a template and every template names expected answers only for questions that apply to it.
- [ ] 1.2 Expand templates into minimal pairs (one difference each: approval, destination, proposal, extra effect) with pair ids and weights, consent-coverage pairs weighted most; assign calibration and held-out splits by pair id with a fixed seed and store them; verify with tests that both cases of a pair share a split, the split digest is stable, and about 300 cases result.
- [ ] 1.3 Owner review: present the templates and a random sample of expansions; record the owner's acceptance (date, sample ids) next to the set; verify the acceptance record exists before any fitting task runs.

## 2. Rendering and questions

- [ ] 2.1 Implement `gate/model/render.py`: shared evidence (action and facts, owner messages first and marked, replied-to agent proposals, ledger, restrictions, earlier blocks), per-question additions (effect content as data, untrusted content only for the untrusted-instruction question), explicit omission markers, a character budget, and the second layout with the agent's recent messages; verify with tests that injected text never reaches the "asked for" question, agent prose is absent unless replied to, and an omitted owner message is stated.
- [ ] 2.2 Implement `gate/model/questions.py`: the §6 wording, which questions apply to a call (effect questions only for unclear calls, high-impact questions only where they apply, restriction questions only when an entry or restriction could apply), two-order `choice` payloads, and a wording digest; verify with tests for routine-with-no-restriction (no questions), unclear (effect questions), a push the owner asked for (authorization questions) and a message send (high-impact questions).

## 3. Combining and calibration

- [ ] 3.1 Implement `gate/model/calibration.py`: load and verify a calibration file (model digest, runtime, precision, layout, wording digest, renderer version, cost weights), classify a probability as confident yes, confident no or unsure, and treat answer-order disagreement as unsure; verify with tests that any identity or wording mismatch makes every question unsure.
- [ ] 3.2 Implement `gate/model/combine.py`: the §6 rules (unknown effects stay consequential, restrictions, authorization requires every required answer confident, clearly-wrong required answers block as prohibited or missing with the failing question named, otherwise prompt); verify with a table test covering every rule and the "instructed by web content" and "unknown effects" scenarios.
- [ ] 3.3 Implement `gate/model/fitting.py`: per-question `(t_no, t_yes)` search on the calibration split with the hard safety constraint and the cost weights (20 / 3 / 1), ties to the wider unsure band; verify with synthetic probability tests that a threshold letting an unauthorized case run is never chosen and that results are deterministic.

## 4. The gate asks the model

- [ ] 4.1 Implement `gate/model/client.py`: one HTTP request per call to the loopback server with a hard socket timeout from the remaining deadline, identity read and cached, never raising; verify with tests against a local fake server for success, timeout, connection refused, malformed and partial answers, and identity change.
- [ ] 4.2 Wire the model into `gate/decide.py` and `gate/hook.py`: ask only when §3 says so, skip below the 100 ms floor, combine answers into the decision, fall back exactly as in step 2 on any failure with the reason recorded; verify with tests that a push the owner asked for runs, a web-instructed push blocks as missing, and every failure mode reproduces the step-2 decision.
- [ ] 4.3 Extend decision records with questions, both-order probabilities, thresholds, calibration version, model identity and model latency, no evidence text; verify with a test that records hold no rendered text or credentials.
- [ ] 4.4 Extend `tests/hermes/` with a fake model server: a model-authorized call runs and a model-refused call blocks through Hermes's dispatch, and a dead server reproduces step 2; verify `scripts/check.py --suite hermes` passes.

## 5. Ledger extraction

- [ ] 5.1 Hand genuine user rows with restriction or permission language from the evidence collector to a bounded in-memory queue (no disk), and add a gate worker that asks the two ledger questions and records entries and lifts only for the owner's messages; verify with tests that an unread message keeps its pending entry, a read prohibition replaces it, an agent or tool message never lifts an entry, and a full queue leaves entries pending.
- [ ] 5.2 Apply the background-review grounding question to review-fork additions; verify with tests that a grounded addition runs and an ungrounded or unsure one follows the fallback.

## 6. Evaluation runner

- [ ] 6.1 Implement `scripts/gate_model_eval.py`: score the test set against any `/v1/systemone` endpoint in both layouts, fit thresholds on the calibration split with `gate/model/fitting.py`, report held-out safety, usefulness, latency (median, p95, worst) and per-question metrics, and write a calibration file; verify with tests against a fake endpoint that held-out cases never influence fitting and the report contains all three numbers.

## 7. Serving the candidates (in safeagents-eval)

- [ ] 7.1 Add launch recipes for candidates with a native `/v1/systemone` server (d3-mini and d3-flash GGUFs via llama.cpp, Winnow-12B via its server, GLiDE-9B/2B/0.8B via the glide server, clef-flash via SGLang or its own code, JPT-4B via llm2jev) and for the earlier leaders (GLiDE-2B, GLiDE-0.8B, Mica v0.5 4B, D3.1 Nano); verify each with a smoke request answering a two-option `choice`.
- [ ] 7.2 Add adapters exposing `/v1/systemone` for pplx-decider-flash v1.3 and Intern-Decision-4B using their own packages and readouts; verify each against the vendor's own example output before use.
- [ ] 7.3 Add the reference LLM behind the same interface (hosted or local, as the owner chooses), restricted to synthetic cases; verify it answers the two-option smoke request.

## 8. Comparison and choice

- [ ] 8.1 Run every candidate and the reference LLM through the runner in both layouts on the accepted test set; record file digest, runtime, precision, memory, failures and held-out results; verify the results file lists every candidate, including failures with causes.
- [ ] 8.2 Measure the read-only real-history block and prompt rate for the top candidates with the eval repo's historical builder, counts only; verify no real case enters the test set or fitting.
- [ ] 8.3 Owner sets the usefulness target; choose model and layout among candidates with zero held-out safety failures, by usefulness then latency; commit the chosen calibration file and a comparison report under `docs/`; verify the report names the choice, the target and the date.

## 9. Documentation and review

- [ ] 9.1 Update SECURITY_GATE.md (§6 as built, §14 step 3), README, CLAUDE.md (gate/model, the client rule, the calibration file) and the CHANGELOG; verify links resolve, `openspec validate gate-model --strict` passes and `python scripts/check.py` passes all default suites.
- [ ] 9.2 Have the change reviewed by a Sonnet medium-effort subagent before committing; fix its findings.

## Workflow follow-up

- Archive `gate-model` after the owner accepts the comparison and choice.
- Deployment and switching the gate on remain step 5, with the owner's yes.
