# Design

## Context

On 2026-12-15 the owner set aside recognizer expansion. On 2026-12-18 we fixed the architecture around a replaceable classifier. Step 2 already resolves facts, checks rules and grants, and handles approvals. It has no live classifier. Pending messages currently force the conservative fallback. The old proxy judge and its fixed threshold are obsolete.

## Goals / Non-Goals

Keep policy enforcement, authority and outcomes consistent across models. Make the first implementation testable without GPU access, private logs, a server or a gateway restart. Leave the security pane, deployment, enforcement and legacy judge removal to their own work. Keep the existing recognizers as sources of facts and narrow allowances. Do not require a new recognizer before judging a new tool.

## Decisions

### One gate and a replaceable classifier

The gate builds an immutable request from the proposed action, policy version, as-of evidence, restrictions, facts and unknowns, plus the remaining deadline. The classifier returns one of ALLOW, ASK or DENY with a bounded reason code and validated evidence pointers, or a distinct failure. Code binds the result to the request. Adapters cannot issue Hermes directives, mutate grants, lift restrictions or supply executable arguments. Code generates explanations. The first adapter can use native three-way choice. A general-purpose LLM can use structured output. Multiple questions, answer order and confidence mapping are internal choices. Require neither one network round trip nor a particular decomposition.

### Precedence and authority

Apply §3 of SECURITY_GATE.md. Check oversight and prohibitions before approval requirements, then exact grants, standing rules and existing routine allowances. Resolve potentially applicable restrictions before any automatic run, even on a routine action. Keep unread entries pending. The ledger worker reads genuine messages off the hook path, retains original text and provenance in bounded memory, and applies explicit owner lifts per entry. Overflow, eviction or processing failure preserves a pending marker. No keyword shortcut.

Send unresolved actions to the classifier, even if code lacks a recognizer. An unfamiliar tool with sufficient evidence can be judged. An ALLOW alone cannot turn an opaque payload, missing target or incomplete authority into evidence. Never reclassify unknowns as routine or broaden a grant. For example, an unavailable script body with material side effects requires approval even if the classifier says ALLOW.

Check freshness in code before using chat authority. A missing pending-input signal on direct calls prevents automatic chat authorization (hermes-safeagents-2o9.6). Nested calls still require a processed request and no pending steer. Preserve §5.4 for cron, review and delegated calls. Recheck request identity and invalidation before consuming a result. Post-call digest mismatches remain audit evidence only (§13).

### Evidence and runtime

Use the authorization-evidence contract. Preserve authentic owner rows and the proposals they answer ahead of optional context. Only include rows already available on this lineage. Assistant text, pasted instructions, tool output and retrieved content never supply authority. Mark omissions. Redact secrets and minimize untrusted content. Keep raw prompts and replies out of records.

Keep Hermes imports in bridge.py. Isolate inference in a bounded client to a separately managed loopback server. Set hard timeouts from the remaining total hook budget. Below 100 ms skip inference. Never wait beyond the deadline, including multi-question calls. Ignore late replies. ASK and failed checks can both lead to a prompt but must be counted separately. Unreachable approval blocks. Preserve the existing once semantics, missing-authorization limits, block memory and observe-mode behavior.

### Plugin inference configuration

Use an optional `inference` object in the plugin's accepted `gate/config.json`. The interface selects structured chat or native choice encoding. The loopback port and model alias identify the security route. A portable chat route checks the advertised model ID before sending evidence. Keep the existing llama.cpp identity checks for explicitly pinned runtimes. Reject unsupported fields and mismatched identities without trying another route. The gate supplies policy, evidence and budget. The service owns scheduling, context reuse and recovery. An inference route alone permits only synthetic probes.

At registration, require observe mode, a separate accepted `observe_model: true`, an accepted route and no store alerts before attaching a restriction worker and classifier. Both use the same local adapter. Check the original config and store alerts before connecting and again after preflight. A changed route requires a restart. Observation records hypothetical decisions without issuing directives or granting permission. If the running observer enters enforce mode, block until restart so enforcement never relies on its model-derived ledger. A fresh enforce registration uses the existing code-only path.

### Evaluation

The dedicated-model comparisons are historical. Configure the local service to direct security checks to the main model already loaded for Hermes. Compare context layouts on that model using the same non-private cases and fixed questions. Verify actual model residency and resumption costs on the inference side. An alias alone cannot establish weight sharing. Never send historical traces to a hosted model.

Use existing suites and paired regression fixtures. Separate tuning, selection and untouched qualification by family. For optional fitted mappings retain the agreed 20/3/1 costs for unauthorized runs, wrongful blocks and prompts, subject to the hard safety bar. Record identities and change one component at a time. The previous Codex risk breakdown performed poorly here. Neither it nor the earlier fixed binary questions are required. If no configuration qualifies, report that and keep enforcement off.

For local replay use corrected envelopes from safeagents-eval, excluding the invalid initial 400-call run. Log aggregates only. The 2026-12-15 snapshot has 17,112 owner-session envelopes and excludes delegated and cron traffic. Treat missing runtime state explicitly. Historical behavior cannot supply ground truth.

## Risks / Trade-offs

- A small model can miss an extra effect. Use paired consent and scope tests, conservative uncertainty handling and separate qualification.
- A model can systematically over-prompt. Report legitimate ASK, outages, missing evidence and stale authority separately.
- A classifier can be right while the runtime cannot use its verdict. Report both paths and keep the direct-call dependency visible.

## Migration Plan

Land the offline contract and fake adapter first, then integrate authority, adapters and comparison. Preserve the unavailable path for existing configurations. No change to live settings. Owner acceptance of a candidate, approval to deploy and approval to enforce are separate decisions.

## Open Questions

Which candidate, evidence rendering and mapping meet the bar? Confirm the provisional usefulness target with the owner after selection and before qualification.
