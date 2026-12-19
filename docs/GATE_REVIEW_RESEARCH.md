# SafeAgents reviewer research

**No inference engine or reviewer architecture has been selected.** This note collects findings from the six cloud research questions for the [security gate](SECURITY_GATE.md). It distinguishes local observations, upstream capabilities and proposals. The research does not change enforcement.

## 1 of 6 — KV cache branching and reuse

Source material is the cloud report *Research 1/6 — KV cache branching and reuse* and the owner's clarification, both dated 2026-12-19.

### What we know locally

**Strata was the first engine tried.** The owner tested conversation caching to host RAM only. With too little cache, the engine can drop the actor's cached context. NVMe spill, reliable actor preservation and the cost of resuming after a security review remain unverified locally. An auxiliary route in a configuration file establishes neither the active configuration nor the outcome of that test.

The [dedicated classifier comparison](GATE_MODEL_SMOKE.md#matched-model-comparison-2026-12-19) measured roughly 3–10 GiB of idle GPU memory per usable runtime. None met both safety and usefulness goals. Sharing the main model's weights could avoid that extra allocation. A second context still costs memory and may displace cached experts.

### What the report changes

| Capability | What it buys us | What still needs evidence |
|---|---|---|
| Shared weights | A reviewer can use the loaded model. | How much extra state the review allocates and how much it slows the actor. |
| Prefix reuse | Matching leading tokens can avoid repeated prefill. | The actual token match after the chat template, tool definitions and reviewer instructions are rendered. |
| Disposable request | Review state can be discarded after a verdict. | Whether the parent remains available under pressure and resumes correctly. |
| Copy-on-write branch | Divergent requests can share immutable attention blocks. | How the engine handles recurrent state, eviction, cancellation and concurrent requests for the specific model. |

**Engine evidence.** [Strata's documentation](https://github.com/Niko1221/Strata/blob/main/docs/DETAILS.md) describes `strata_checkpoint: false` for one-shot requests. It does not guarantee that the actor stays resident. The [proposed fork change](https://github.com/Niko1221/Strata/pull/7657) was withdrawn. PolyStrata merged [CUDA BasinKV prefix sharing](https://github.com/simplexai-labs/PolyStrata/pull/767) and [follow-up cache work](https://github.com/simplexai-labs/PolyStrata/pull/788). These are upstream results. Local support depends on the model, build and backend. The report also identifies Xolotl, Project Maya and RustingStrata as candidates. It uses SGLang as an architectural reference. This list conveys no preference order.

### What a useful comparison would measure

Compare uninterrupted actor generation with a disposable shared-prefix review, an independently cached reviewer with separate instructions, and a native branch where supported. Repeat the same actor → review → actor sequence with cache budgets below and above the working set. Measure RAM alone separately from NVMe spill. Record the engine revision, model, template, context length, cache limits and memory pressure with each result.

Measure **review time plus the additional cost of resuming the actor**. Record median and p95 delay, actor tokens reprocessed, cache evictions, peak extra VRAM and RAM, disk traffic and actor throughput. Check continuation against an uninterrupted control, including cancellation and cache exhaustion. Distinguish a correct but expensive replay from lost or contaminated state. The report's estimates and suggested budgets are hypotheses, not local measurements or adopted limits.

### Implications for security

Reusing a long actor prefix also exposes the reviewer to the actor's instructions and untrusted material. A separate reviewer prefix may trade some reuse for better isolation. Either way, the host must prevent reviewer tool execution. A failed review supplies no authorization. Cache performance alone cannot establish that the reviewer makes independent judgments.

## Research scope

The remaining questions cover same-model oversight (2), Claude Code and Codex Guardian architecture (3), cache-friendly reviewer designs (4), evidence representation (5) and low-overhead alternatives (6). Findings are tracked in Beads under `hermes-safeagents-aqw`.
