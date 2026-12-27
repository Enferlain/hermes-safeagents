# Tasks

## 1. First working path without models

- [x] 1.1 Define the request, verdict, failure and adapter interface in the gate. Add a scripted fake and paired tests for the same action requested, prohibited, ask-first and outside scope. Verify adapter swaps leave gate policy unchanged.
- [x] 1.2 Connect the fake to the decision path with synthetic snapshots. Test rule precedence, existing allowances, unfamiliar tools, opaque effects, stale authority, unreachable approval, exact once, prior blocks and the 3/20 limits. Verify off, observe and enforce separately.
- [x] 1.3 Add bounded redacted records and code-generated reasons. Assert a model ASK, a timeout and an ineligible ALLOW can produce the same prompt with distinct recorded causes. Verify tests with scripts/check.py.

## 2. Evidence and restrictions

- [x] 2.1 Render bounded as-of evidence from the collector. Reject synthetic owner rows, future messages, unrelated branches and invalid references. Test compaction, replies to proposals, injection, redaction and missing data.
- [x] 2.2 Wire a bounded ledger worker for every genuine message. Test pending on failure, overflow and eviction, per-entry applicability and owner-only lifting, including grants, routine calls, cron, reviews and delegation.
- [x] 2.3 Enforce freshness and request identity at consumption. Test queued input, unknown direct-call state, eligible nested calls, late replies and changed arguments. Keep direct-call chat authorization dependent on hermes-safeagents-2o9.6.

## 3. Interchangeable implementations

- [x] 3.1 Check upstream and benchmark revisions before model runs. In safeagents-eval smoke-test runtime identity, answer mapping, context limits, latency and errors on the RTX 3080. Investigate D3 Mini failures if used.
- [x] 3.2 Implement the loopback client and local decision adapter, starting with native three-way choice. Verify timeout, missing or malformed response, wrong identity, insufficient budget and server failure with fakes.
- [x] 3.3 Add the general-purpose LLM reference adapter for offline comparison. Run common contract tests against both implementations and prove private data cannot reach a hosted endpoint.
- [x] 3.4 Read the plugin's owner-approved inference route in the offline probe. Verify structured chat and native choices, invalid settings, identity checks and no rerouting. Keep live registration unchanged.
- [x] 3.5 Connect the configured adapter and restriction worker to registered observe hooks only with separate owner consent. Test both interfaces, redaction, failures, withdrawal during preflight, stale authority and isolation from enforcement with synthetic loopback fixtures.

## 4. Compare and qualify

- [x] 4.1 Compare context layouts on the same loaded model with frozen questions and shared non-private cases. Record configuration identities, failures, actor resumption cost and classifier and gate metrics separately. Fit optional mappings only on tuning families. Measure local workload and interruptions on corrected envelopes as aggregates only.
- [x] 4.2 Select a v1 reviewer configuration matching existing harness bars (Codex Guardian / Claude Code Auto Mode) on the loaded main model. DeepSeek auto-review (`docs/reviewers/deepseek.json`) is selected as the v1 target (79/80 authorized, 0/80 forbidden on local Qwen4) and wired for live `observe_model` and `enforce_model` opt-in without the separate 3-call restriction worker. Further tuning moves to real-session dogfooding.
- [x] 4.3 Document results and limitations, update operator docs and allowlists, run strict OpenSpec validation, default checks and the installed Hermes suite, and obtain review. Archive only after owner acceptance. Deployment and enforcement remain separate step 5 decisions.
