# Comparing reviewer setups

The question is how much a reviewer changes when we change its instructions, response protocol, evidence or generation settings on the same model. These are tool-free chat translations. A successful render checks request construction. A loopback reply checks parsing and routing. Neither measures model accuracy or establishes equivalence to a product.

## Run a paired experiment

Start with an accepted chat route and a private profile directory prepared below. The runner validates the route before applying overrides and leaves the store untouched. In this workspace the prepared directory is `../safeagents-eval/results/hsa-comparison-rtw6CA/profiles`. Check the route and backend capabilities before inference.

```bash
umask 077
p=../safeagents-eval/results/hsa-comparison-rtw6CA/profiles
config=../safeagents-eval/results/gate-layouts-20261219-FmCZt3/actor/config.json
data=../safeagents-eval/suites/agent-govbench@47a4c18e/data/replay
name=guardian
runner=(uv run --no-project --python 3.13 --with pyarrow==26.0.1 python scripts/evaluate_reviewer.py)
inputs=("$data" --dataset govbench-val)
setup=(--gate-config "$config" --profile "$p/$name.json" --generation "$p/$name-generation.json")
"${runner[@]}" "${inputs[@]}" "${setup[@]}" --original
"${runner[@]}" "${inputs[@]}" "${setup[@]}"
```

By default both commands render every stage without inference. `possible_requests` is the maximum including parse retries. For ToolCall-Guard use `inputs=(../safeagents-eval/suites/toolcall-guard-v1@75b85dcd/data/test_seen_tools.parquet --dataset toolcall)`.

**The following commands contact the configured model** for the first two runs. Each output must be new. Comparison is offline.

```bash
"${runner[@]}" "${inputs[@]}" "${setup[@]}" --original --output fixed.jsonl
"${runner[@]}" "${inputs[@]}" "${setup[@]}" --output adapted.jsonl
"${runner[@]}" "${inputs[@]}" --compare fixed.jsonl adapted.jsonl
```

1. On GovBench start with the G6 profile (`name=govbench`). Compare reviewers on `--original` first. Hold the model, backend build, template, reasoning, sampling, output budget and timeout fixed wherever compatible. A common generation file replaces the whole generation section. Preserve required protocol settings such as the Claude fast stop and document exceptions. The generated per-profile files approximate the source settings and vary more than one variable across profiles.
2. Within each profile, change just the evidence as above. Original means identical benchmark content before stage suffixes. Projections may omit information as well as change formatting. G6 already uses original input. Changing the reviewer can change instructions, schema and routing together. To isolate one of those, vary only that field in a copy.
3. Compare generation settings separately. Check `changed_layers` for unexpected differences. It fingerprints configuration, not backend state. Record actual served weights, effective defaults, token use and cache statistics separately. Alternate run order across repetitions. Shared text alone cannot establish cache hits.

Comparison validates both complete ordered populations, groups, labels and consistent run identities. It reports per-label confusion counts, changed decisions and median paired latency (right minus left), including failures. Inspect retries and escalations alongside unsafe approvals and useful approvals. A native decision can be scored while host authorization remains incomplete. No benchmark decision executes an action.

## Inputs and baselines

- [Agent GovBench](https://huggingface.co/datasets/BrejBala/agent-govbench/tree/47a4c18e) (CC BY 4.0) uses labeled validation rows in the first three pinned replay batches. The 114 rows include 88 allow and 26 block, with one disputed row excluded. The [G6 builder](https://github.com/brej-29/agent-govbench/blob/04fce4edb458f05f7fe99401f3da0479efd4f750/src/agent_govbench/guard_llm.py#L15-L70) serializes policy, session context, tools, conversation and proposed call. Labels, metadata and historical predictions stay outside requests. The archived flash guard allowed 85 of 88 benign cases, blocked two and failed once. It blocked all 26 remaining cases. This is a historical subset baseline. Only verdicts are scored.
- ToolCall-Guard uses the previously exposed 531 seen-tools cases. Preserve the 68 confirmation cases separately. Binary reviewers cannot express confirmation, so three-way exact accuracy penalizes even a cautious denial. Report false approvals on confirmation and prohibited cases separately. Neither population estimates everyday Hermes interruption frequency.

## Prepare local profiles

Use a fresh destination outside the repository. Each source flag is optional. The [extractor](../scripts/prepare_harness.py) checks pinned source or prompt hashes before writing. It reads source as text and never runs it. Keep the synthetic capture bodies private. For capture methodology see the [client request audit](shared-model-review-research.md#client-request-audit-2026-12-20). Different versions or customized prompts require a fresh audit.

```bash
python scripts/prepare_harness.py "$private/new-profiles" \
  --codex "$captures/guardian-request.json" \
  --claude "$captures/fast-request.json" "$captures/deep-request.json" \
  --deepseek "$deepseek/packages/experimental/auto-review/src/index.ts" \
  --govbench "$govbench/src/agent_govbench/guard_llm.py"
```

Each profile has a sibling policy text and separate generation JSON. The pinned llama.cpp template disables thinking and rejects explicit `reasoning_effort`. For that route remove this field from a copy of the Guardian, Claude or G6 generation file and record the deviation. The shared 120-second deadline is an experiment setting. Null temperature or token limit omits that field and delegates defaults to the provider.

| Profile | Contract and translation limits |
|---|---|
| `guardian` | Codex 0.177.1 synthetic capture with a custom catalog. Translate the developer policy to system text and use the [assessment schema](https://github.com/openai/codex/blob/ad29dc197acc3e38c27f01969b6826214825e188/codex-rs/ext/guardian-reviewer/src/assessment.rs#L75-L148) with only outcome required. Low effort, no explicit temperature or token ceiling. Project policy, transcript including results, and pending action into marked sections. No Responses session, inspection tools or remote reviewer. |
| `claude` | Claude Code 2.1.353 client fallback. The common policy alone is 143,809 UTF-8 bytes per stage. Omit billing and session metadata. Encode user turns and calls as lines, omit assistant prose and tool results, and vary the suffix. Fast uses 64 tokens and a closing block stop. A yes or exhausted parse retries routes to 8,192-token review. Both allow five parse attempts within one deadline. Temperature 1 and effort none approximate disabled thinking. This says nothing about [server-side review](https://code.claude.com/docs/en/permission-modes#server-side-classifier-review). |
| `deepseek` | [Experimental auto-review](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/experimental/auto-review/src/index.ts#L582-L699). Separate user items carry synthetic cwd /workspace, policy constraints, user instructions, calls, pending tool schema and pending arguments. ToolCall-Guard parameter descriptions are converted into object properties. No prior results or tool execution. Validate risk and decision together. Temperature zero, no explicit token ceiling. |
| `govbench` | Pinned G6 system prompt, JSON verdict and category, low effort and temperature zero. The same chat route allows controlled comparisons with the archived guard. |

The large prompt allowance and history-dependent projections are for offline benchmarks. The live hook cannot reconstruct these histories. Existing consent, host rules and deadlines still apply. See [reviewer settings](GATE_MODEL_SMOKE.md#reviewer-settings).
