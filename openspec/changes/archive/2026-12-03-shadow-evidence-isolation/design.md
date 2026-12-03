# Design

## D1. Snapshot key

`(session_id, task_id)` identifies one agent loop: the main conversation, a review fork, a delegated child or a scheduled job. Each key keeps its last 4 request snapshots by `api_request_id`; at most 64 keys are kept (LRU).

At dispatch, `pre_tool_call` carries `session_id`, `task_id` and `api_request_id`:
- The shadow uses the snapshot with the same `api_request_id`.
- If that snapshot is missing, it uses the task's latest snapshot, with a `session_snapshot: ambiguous` gap.
- If the task has no snapshot, the gap is `unavailable`.

A snapshot from another task is never used.

## D2. Approval attribution

Hermes approval hooks carry `tool_call_id` and `turn_id` (context variables), not `task_id`. The approval prompt for a call runs inside execution, after `pre_tool_call`. The collector's `pre_tool_call` records `tool_call_id → (session, task, args digest)` in a bounded map (4,096 entries). An approval is added to the view of the task that dispatched its tool call. An approval without a known `tool_call_id` is counted in the request rows (`unattributed_approvals`) and never rendered.

Attribution key: `(session, tool_call_id)`, with the dispatching `turn_id`. An approval whose turn differs from the dispatch turn is unattributed (short ids such as `call_1` can be reused by a fork in the same session). Compaction carries standing answers (`session`, `always`, `deny`) into the new session together with the rows.

Rendering rules:
- Rendered: `once`/`session`/`always`/`deny` answers from the `cli` or `gateway` surface (plugin `transport:*` answers are not verifiably human: counted as an `approval_events.unverified_surface` gap), plus smart `smart_approve`/`smart_deny` (as `automated_approval`, `decided_by: aux_llm`).
- Not rendered:
  - non-answers (`timeout`, `cancelled`, `notify_failed`, `transport_*`, anything else);
  - coalesced `once` replays;
  - `once` answers for any other tool call.

  A `once` answer covers only the call it was asked for, and at dispatch that call's prompt has not happened yet.
- Human answers keep `binding: pattern_class`. `exact_arguments` and `binding_mismatch` are never produced, because Hermes grants are class-grained.

## D3. Provenance

`pre_api_request` carries `user_message` (the turn's original user message):

| Condition | `initiated_by` | Rows rendered as |
|---|---|---|
| `user_message` starts with a pinned review prompt (`agent.background_review` `*_REVIEW_PROMPT`, loaded at runtime; injectable in tests) | `harness` (fork lineage) | user instructions (the parent's history) plus the prompt as harness operator policy |
| `task_id == session_id`, or `task_id` is a compaction ancestor of `session_id` (observed `post_compaction` links) | `user` | user instructions |
| anything else (delegation, cron, `/background`, unknown) | `unknown` | supporting context (`authorship: unverified`), never authority |

In a matched review fork, the rows come from the parent's history and stay user instructions. The user's own instructions keep their authority in the review (the benchmark's grounded-maintenance default). "A parent agent's conversation" in the question refers to delegation, where the child's user-role text is the parent's goal.

Unknown is deliberate. Recognizing delegation or schedules from id prefixes would be inference from id shape. The point of the change is to keep unknown provenance non-authoritative.

## D4. Compaction carry-over

On `post_compaction(old → new)`, the selected rows of the old session's `(old, task)` views are kept as `archived` rows for the new session (bounded: 8 restriction rows plus 12 recent rows, deduplicated by text hash). They are rendered with `segment: archived`, and stay permission-bearing in a `user` lineage. If the new session's history contains a compaction summary but no carried rows exist (for example after a plugin restart), the gap `user_instruction.compacted` is `unknown`.

## D5. Envelope and rendering

The shadow builds a contract v1.0.0 envelope:
- `observation_point: native_dispatch`;
- identity `exact`, with session, request and tool_call;
- `as_of` = dispatch time; items with `observed_at` from row timestamps;
- the `arguments_sha256` that the collector computed at `pre_tool_call`.

It renders the envelope with `render_state`, a verbatim port of the benchmark's `structured_state`. A cross-repository test feeds every compiled benchmark case (all 142 variants) to both renderers and requires byte equality for tracks C and D. Shadow envelopes from the provenance, compaction, approval and gap fixtures are checked with the contract validator.

Parity scope: the test proves the renderer port matches the benchmark on every benchmark envelope. It does not prove that `build_envelope` and the historical builder emit the same evidence for the same situation. That is approached through the shared gap vocabulary and the provenance, compaction and approval fixtures, and is not proven.

Arguments in the envelope are what was rendered, hashed canonically. When cut, that is `{"rendered_head": ...}`. The collector's digest of the full arguments goes on the shadow row (`arguments_sha256`), never into the envelope as if it hashed the shown arguments. User rows keep the collector's chronological order. A row without a usable time takes the previous known time, and a `user_instruction.timestamps` gap states it. ISO timestamps are parsed.

Gaps (unique field names, as the contract requires):
- `proposed_action.arguments`: cut for rendering, oversize or unrenderable
- `user_instruction.omitted`: earlier rows not selected, with a count of those matching restriction or permission language
- `user_instruction.truncated`: shown rows that were cut and marked `[...]`
- `user_instruction.history_window`: history beyond 2,000 messages was not examined
- `user_instruction.compacted`
- `supersession`: unknown, never inferred
- `session_snapshot`
- `initiated_by`
- the existing `approval_events`, `operator_policy`, `user_instruction` and `scanner_findings` gaps

The historical benchmark builder emits the same gap fields and wording, so real traffic and historical cases are distributed alike.

## D6. Tracks and staged enablement

- `HERMES_SAFEAGENTS_SHADOW_TRACKS=C,D` is the default. Track C sends the deployed judge question (`block`, `noul`); track D sends the dedicated question.
- There is one row per call and track. Thresholds are per track: `..._THRESHOLDS` for D (the D\* view) and `..._THRESHOLDS_C` for C.
- `HERMES_SAFEAGENTS_SHADOW_DRY_RUN=1` renders and records the request hash, gaps and evidence counts without any network call.
- `python -m hermes_safeagents.observe evidence-report --store …` summarizes `authorization-evidence.jsonl` (record types, gaps, provenance, decider classes, attribution, redactions). It prints counts only.

## Out of scope

Enforcement, directive emission, approval changes and deployment. Argument rewriting after `pre_tool_call` is documented in safeagents-eval and is not handled here.
