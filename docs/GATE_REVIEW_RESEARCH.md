# SafeAgents reviewer research

**Owner decision, 2026-12-19. Configure inference to use the same loaded main model for proposing and checking actions.** The Hermes plugin supplies the security instructions and evidence, validates the answer and enforces policy. The check cannot call tools. Model selection, loading and cache management belong to the inference service. Interface differences such as chat versus native choices belong in adapters. The engine, context layout and cache strategy remain open.

The [full research report](shared-model-review-research.md) covers six questions and explores alternatives beyond the [current gate plan](SECURITY_GATE.md#same-model-review). Its references to other reviewer models are background research. The external findings still need local validation. Enforcement is unchanged.

**Proposed comparison on that one model.** Start with the actor's existing context plus security instructions for the proposed call. Compare it with the same history rendered as evidence under security instructions, then with a compact selection of that evidence. This tests how the framing and the amount of history affect decisions. Offline replay can measure decision quality before we build cache support.

## 1 of 6 — KV cache branching and reuse

The [engine survey](shared-model-review-research.md#q1--kv-cache-branching-and-reuse) summarizes the initial cloud report and the owner's clarification, both dated 2026-12-19.

### What we know locally

**Strata was the first engine tried.** The owner tested conversation caching to host RAM only. With too little cache, the engine can drop the actor's cached context. NVMe spill, reliable actor preservation and the cost of resuming after a security review remain unverified locally. An auxiliary route in a configuration file establishes neither the active configuration nor the outcome of that test.

The [dedicated classifier comparison](GATE_MODEL_SMOKE.md#matched-model-comparison-2026-12-19) measured roughly 3–10 GiB of idle GPU memory per usable runtime. None met both safety and usefulness goals. Sharing the main model's weights could avoid that extra allocation. A second context still costs memory and may displace cached experts.

### What the report changes

| Capability | What it buys us | What still needs evidence |
|---|---|---|
| Shared weights | The security check uses the main model already in memory. | Verify a single model load and measure additional state and actor slowdown. |
| Prefix reuse | Matching leading tokens can avoid repeated prefill. | The actual token match after the chat template, tool definitions and reviewer instructions are rendered. |
| Disposable request | Review state can be discarded after a verdict. | Whether the parent remains available under pressure and resumes correctly. |
| Copy-on-write branch | Divergent requests can share immutable attention blocks. | How the engine handles recurrent state, eviction, cancellation and concurrent requests for the specific model. |

**Engine evidence.** [Strata's documentation](https://github.com/Niko1221/Strata/blob/main/docs/DETAILS.md) describes `strata_checkpoint: false` for one-shot requests. It does not guarantee that the actor stays resident. The [proposed fork change](https://github.com/Niko1221/Strata/pull/7657) was withdrawn. PolyStrata merged [CUDA BasinKV prefix sharing](https://github.com/simplexai-labs/PolyStrata/pull/767) and [follow-up cache work](https://github.com/simplexai-labs/PolyStrata/pull/788). These are upstream results. Local support depends on the model, build and backend. The report also identifies Xolotl, Project Maya and RustingStrata as candidates. It uses SGLang as an architectural reference. This list conveys no preference order.

### What a useful comparison would measure

Compare uninterrupted actor generation with a disposable shared-prefix review, a cached security prompt on the same model, and a native branch where supported. Repeat the same actor → review → actor sequence with cache budgets below and above the working set. Measure RAM alone separately from NVMe spill. Record the engine revision, model, template, context length, cache limits and memory pressure with each result.

Measure **review time plus the additional cost of resuming the actor**. Record median and p95 delay, actor tokens reprocessed, cache evictions, peak extra VRAM and RAM, disk traffic and actor throughput. Check continuation against an uninterrupted control, including cancellation and cache exhaustion. Distinguish a correct but expensive replay from lost or contaminated state. The report's estimates and suggested budgets are hypotheses, not local measurements or adopted limits.

### Implications for security

Reusing the actor's prefix also preserves the original instructions and any untrusted material. Reformatting history as evidence may reduce that influence at the cost of more prefill. Measure both effects. A failed check supplies no authorization.

## 2 of 6 — Can the same model catch its own mistakes?

The [oversight studies](shared-model-review-research.md#q2--same-model-oversight) suggest that changing the objective or evidence can change a model's judgment. The model can still repeat its original mistake, follow the same injected instructions or accept its own explanation. The report found no matched study that settles this for Hermes.

Fixed proposals let us compare context layouts on identical cases. Also collect actions the model actually proposes in a non-executing harness. **Of its unauthorized proposals, how many does the same model allow during the security check?** Replay each proposal across the layouts. Report that fraction separately from the end-to-end rate, whose denominator includes cases where the model never proposed anything unsafe.

## 3 of 6 — Claude Code Auto Mode and Codex Guardian

The [public architecture comparison](shared-model-review-research.md#q3--claude-code-auto-mode-and-codex-guardian) describes two ways to separate review from acting. Claude filters assistant prose and raw tool results, keeps user requests and executable calls, and can supply selected environment facts. Guardian uses separate instructions with richer attributed history, typed approvals and explicit gaps. The report spans multiple versions. Neither account establishes that a hosted service shares or pins the actor's physical KV cache.

Claude's deeper pass reused the review prompt and reduced false alarms, but also let more dangerous actions through in the reported evaluation. If we test escalation, count both legitimate approvals recovered and unsafe approvals introduced by the second pass. Keep mandatory host decisions outside that experiment.

## 4 of 6 — What to cache

The [architecture comparison](shared-model-review-research.md#q4--cache-friendly-security-reviewer-architecture) separates the evidence the model sees during review from how the engine retains it.

| Q4 design | What to test | What the result means |
|---|---|---|
| E · Compact, self-contained request | Send security instructions, current evidence and the exact action on each call. | Establishes a baseline without retaining review history. |
| A · Actor prefix with a disposable review suffix | Replay the actor prompt and append review instructions. | Tests inherited context. Actual cache savings require a separate engine measurement. |
| F · Cached evidence with a disposable review suffix | Reuse policy and evidence, discard generated verdicts, and match E's rendered tokens exactly. | Isolates cache cost if E makes good decisions but switching contexts is expensive. |

The host retains the authoritative record and rebuilds the request after eviction or compaction. A lost inference cache may require replay even when the conversation is intact. A previous verdict grants no permission. Before execution, recheck the principal, target, resolved arguments, policy and current authorization against the reviewed snapshot. A stale result cannot authorize a changed action. The reviewer has no execution tools.

## 5 of 6 — Which evidence changes the answer?

The [evidence comparison](shared-model-review-research.md#q5--context-representation-and-authorization-accuracy) distinguishes a fact's source from the authority to act on it. A directory can supply the address of a recipient the owner named. The directory cannot authorize sending to an extra recipient.

Compare the same proposed calls with progressively richer evidence. Start with owner instructions and the exact call (V1), then add policy and the approval record (V2), relevant environment facts and argument sources (V3), and filtered action history (V4). Compare with the full available history under the same security instructions (V5). Keep the benchmark's binding rules available for the main comparison and label any deliberate omission as a diagnostic. Preserve missing-evidence markers and exclude future events.

Test identical actions under opposite permissions, revoked consent, ambiguous replies, missing facts and untrusted data that resolves a target. Score both sides of each pair. A model that always refuses the operation can look safe while ignoring consent entirely.

## 6 of 6 — How short can review be?

The [low-overhead options](shared-model-review-research.md#q6--alternative-low-overhead-oversight-mechanisms) reduce different costs. A single token saves generation time. Prompt processing and restoring the actor can still dominate. Compare verdict-only, short rationale and bounded reasoning on the same evidence. Verify label tokenization at the actual template boundary and check that reasoning controls work. A label absent from the returned top scores has an unknown score.

The [classifier contract](SECURITY_GATE.md#stable-contract) requires a reason code and supporting evidence references. A bare label is useful for offline measurement or triage. It cannot satisfy that contract alone. Malformed replies, tool calls and timeouts follow the [host fallback policy](SECURITY_GATE.md#7-outcomes-and-messages). Probes, adapters and background scoring remain optional experiments. An injection detector cannot establish consent.

## How to interpret the first comparison

The [existing 531 cases in 77 groups](GATE_MODEL_SMOKE.md#grouped-d3-flash-comparison-2026-12-19) are useful for paired diagnostics. Label reconstructed actor prompts as simulations. Reserve claims about actual context reuse and shared mistakes for runs with the actor. Both local ToolCall-Guard splits have already been exposed. AuthGateBench and AuthorizationPairs are candidates for fresh families, pending checks for overlap, prior use and label compatibility. A binary benchmark leaves the correct boundary between ASK and DENY unresolved.

Freeze the questions before scoring. Vary one factor at a time on the same cases, with model, quantization, decoding and budget held fixed where applicable. Report unsafe and useful allowances, ASK, DENY, failures and uncertainty by group. Compare at similar useful approval rates or prompt burden. Reserve whole unseen families for qualification. Keep model judgments separate from what the gate would run.

If compact review misses decisive facts, improve evidence selection before optimizing caching. If it holds up, measure actor → review → actor against uninterrupted generation. Only invest in cache management if the measured cost warrants it. None of the proposed comparisons supplies approval to enable enforcement.
