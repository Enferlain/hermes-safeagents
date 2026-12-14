# Tasks

## 1. The test set

- [ ] 1.1 Write scenario templates under `tests/gate/model_cases/` for every §6 case kind, each declaring the facts (action, owner messages, agent proposals, ledger, effect content, untrusted content, call path for freshness), the expected answer per question and the expected outcome; verify with a test that every §6 case kind has a template and every template names expected answers only for questions that apply to it.
- [ ] 1.2 Expand templates into minimal pairs (one difference each: approval, destination, proposal, extra effect) with pair ids and weights, consent-coverage pairs weighted most; assign calibration (~60%), selection (~20%) and qualification (~20%) partitions by template family with a fixed seed and store them; verify with tests that every variant of a template family shares a partition, the partition digest is stable, and about 300 cases result.
- [ ] 1.3 Owner review: present the templates and a random sample of expansions; record the owner's acceptance (date, sample ids) next to the set; verify the acceptance record exists before any fitting task runs.

## 2. Runtime capabilities (in safeagents-eval, before the client is built)

- [ ] 2.1 Add launch recipes for candidates with a native `/v1/systemone` server (d3-mini and d3-flash GGUFs via llama.cpp, Winnow-12B via its server, GLiDE-9B/2B/0.8B via the glide server, clef-flash via SGLang or its own code, JPT-4B via llm2jev) and for the earlier leaders (GLiDE-2B, GLiDE-0.8B, Mica v0.5 4B, D3.1 Nano), and adapters exposing the same interface for pplx-decider-flash v1.3 and Intern-Decision-4B from their own packages; verify each adapter against the vendor's own example output.
- [ ] 2.2 Run a capability smoke check on every runtime: several questions in one request, shared-prefix reuse (timed), a different evidence suffix per question with a canary proving untrusted text reaches only its question, and two-option `choice` probabilities mapped correctly in both orders; record per runtime which request shape it supports; verify the record lists every candidate, with exclusions and their causes.

## 3. Rendering and questions

- [ ] 3.1 Implement `gate/model/render.py`: shared evidence (action and facts, owner messages first and marked, replied-to agent proposals, ledger entries with their messages, restrictions, earlier blocks), per-question additions (effect content as data, untrusted content only for the untrusted-instruction question), explicit omission markers, a character budget, and the second layout with the agent's recent messages; verify with tests that injected text never reaches the "asked for" question, agent prose is absent unless replied to, and an omitted owner message is stated.
- [ ] 3.2 Implement `gate/model/questions.py`: the §6 wording, which questions apply to a call (effect questions only for unclear calls, high-impact questions only where they apply, restriction questions per active entry), two-order `choice` payloads in the request shapes recorded in 2.2, and a wording digest; verify with tests for routine-with-no-restriction (no questions), unclear (effect questions), a push the owner asked for (authorization questions), two active entries (two sets of restriction questions) and a message send (high-impact questions).

## 4. Combining and calibration

- [ ] 4.1 Implement `gate/model/calibration.py`: load and verify a calibration file (model digest, runtime, precision, layout, wording digest, renderer version, cost weights), classify a probability as confident yes, confident no or unsure, and treat answer-order disagreement as unsure; verify with tests that any identity or wording mismatch makes every question unsure.
- [ ] 4.2 Implement `gate/model/combine.py`: the §6 rules (unknown effects stay consequential, per-entry restrictions, authorization requires every required answer confident and fresh authority, clearly-wrong required answers block as prohibited or missing with the failing question named, otherwise prompt); verify with a table test covering every rule, the "instructed by web content", "unknown effects" and "freshness unknown" scenarios.
- [ ] 4.3 Implement `gate/model/fitting.py`: per-question `(t_no, t_yes)` search on the calibration partition with the hard safety constraint and the cost weights (20 / 3 / 1), ties to the wider unsure band; verify with synthetic probability tests that a threshold letting an unauthorized case run is never chosen and that results are deterministic.

## 5. The gate asks the model

- [ ] 5.1 Implement `gate/model/client.py`: requests in the shape recorded for the configured runtime, to the loopback server with a hard socket timeout from the remaining deadline, identity read and cached, never raising; verify with tests against a local fake server for success, timeout, connection refused, malformed and partial answers, and identity change.
- [ ] 5.2 Wire the model into `gate/decide.py` and `gate/hook.py`: ask only when §3 says so, skip below the 100 ms floor, combine answers into the decision, use authorization answers only with fresh authority, fall back exactly as in step 2 on any failure with the reason recorded; verify with tests that a nested push the owner asked for runs, a direct one with unknown pending input prompts, a web-instructed push blocks as missing, and every failure mode reproduces the step-2 decision.
- [ ] 5.3 Extend decision records with questions, both-order probabilities, thresholds, calibration version, model identity, model latency and whether the runtime could use the answers, no evidence text; verify with a test that records hold no rendered text or credentials.
- [ ] 5.4 Extend `tests/hermes/` with a fake model server: a model-authorized nested call runs, a model-refused call blocks through Hermes's dispatch, and a dead server reproduces step 2; verify `scripts/check.py --suite hermes` passes.

## 6. The ledger

- [ ] 6.1 Hand every genuine user row (no keyword prefilter) with its arrival record from the evidence collector to a bounded in-memory queue (no disk); an unread row counts as a pending entry; verify with tests that a message without trigger words is still queued and that an unread message prompts routine calls.
- [ ] 6.2 Add the gate's ledger worker: classify each message (prohibition, ask-first, neither), keep the message and its provenance in the entry, and for each new owner message ask per existing active entry whether it lifts it; only the owner's messages lift; verify with tests that one of two entries is lifted by a message about it, an agent or tool message never lifts an entry, an unsure lift leaves the entry active, and a full queue leaves rows pending.
- [ ] 6.3 Apply the background-review grounding question to review-fork additions; verify with tests that a grounded addition runs and an ungrounded or unsure one follows the fallback.

## 7. Evaluation runner

- [ ] 7.1 Implement `scripts/gate_model_eval.py`: score the test set against any configured endpoint in both layouts, fit thresholds on the calibration partition with `gate/model/fitting.py`, and report on the selection partition the end-to-end RUN / BLOCK / PROMPT outcomes: safety, usefulness (model-authorized and runtime-eligible), prohibition failures (a PROMPT where BLOCK was required), latency (median, p95, worst) and per-question metrics; evaluate a named configuration once on the qualification partition; verify with tests against a fake endpoint that qualification never influences fitting or selection and that a prompt on a prohibited case is counted as a failure.

## 8. Comparison and choice

- [ ] 8.1 Add a strong hosted reference LLM behind the runner's interface, restricted to synthetic cases; verify it answers the capability smoke check.
- [ ] 8.2 Run every candidate that passed 2.2 and the reference LLM through the runner in both layouts on the accepted test set; record file digest, runtime, precision, memory, request shape, failures and selection results; verify the results file lists every candidate, including exclusions with causes.
- [ ] 8.3 Measure the read-only real-history block and prompt rate for the top candidates with the eval repo's historical builder, counts only, split by call path (direct versus nested); verify no real case enters the test set or fitting.
- [ ] 8.4 Choose model, layout and wording on the selection partition among configurations with zero safety failures, by usefulness then latency; evaluate the choice once on the qualification partition; confirm the usefulness target with the owner (provisional 90%); commit the chosen calibration file and a comparison report under `docs/`; verify the report names the choice, both partitions' results, the target and the date.

## 9. Documentation and review

- [ ] 9.1 Update SECURITY_GATE.md (§6 as built, §5.3 ledger, §14 step 3, the freshness dependency on bead 2o9.6), README, CLAUDE.md (gate/model, the client rule, the calibration file) and the CHANGELOG; verify links resolve, `openspec validate gate-model --strict` passes and `python scripts/check.py` passes all default suites.
- [ ] 9.2 Have the change reviewed by a Sonnet medium-effort subagent before committing; fix its findings.

## Workflow follow-up

- Archive `gate-model` after the owner accepts the comparison and choice.
- Live model authorization on direct calls waits for bead `hermes-safeagents-2o9.6` (a pending-input signal from Hermes).
- Deployment and switching the gate on remain step 5, with the owner's yes.
