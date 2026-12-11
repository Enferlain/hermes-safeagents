# Proposal

## Why

The security gate (docs/SECURITY_GATE.md) is agreed and its Hermes assumptions are verified (docs/GATE_INVENTORY.md). Step 2 builds everything the gate decides by code alone, so that step 3 only adds the decision model's answers and step 5 only switches enforcement on. It also carries three requirements the owner added when accepting the inventory: only the owner's approval answers count, nested dispatch paths are proven to honour the gate, and a child agent does not inherit all of its parent's permissions (bead hermes-safeagents-2o9.2).

## What Changes

- **New gate in `pre_tool_call`**, with a mode in its own config file: `off` (default; nothing registers), `observe` (decides and records, never returns a directive), `enforce` (returns `block` or `approve`). This change ships `off`; `enforce` is exercised only by tests until step 3 adds the model, and switching on is step 5. A small owner CLI sets up and accepts the gate's files until the pane (step 4) does.
- **Recognition (code):** per-tool recognizers that turn a call into resolved facts and an effect state (established / unknown; "inferred" needs the step-3 model) and a class (routine / consequential / unclear). Covers shell commands through Hermes's own pure detection functions, file tools, `execute_code`, skills, memory, cron, delegation, process input, web reads, browser and MCP tools, and the tool-search and connector-batch wrappers. Bounded per call; nothing executes while resolving; hardened git.
- **Authority (code):** owner identity recorded when each user message arrives (historical rows never authorize); authority used only when it is current; a per-chat restriction ledger (code fills it from restriction language until the step-3 model does); the rules file (never / ask / always, trusted repositories, always-ask list, web-read setting); grants (once / session / always) that must cover every effect of a call; owner-only mirroring of Hermes approval answers; delegation scope for child agents; recorded authority for cron jobs and a maintenance policy for background reviews.
- **Decisions (code):** the §3 flow without the model; the oversight block; outcomes with code-written messages; the model-unavailable fallbacks (which stand in for every model answer until step 3); the "will Hermes really ask" check, extended so a prompt is never sent where a non-owner could answer it, and turned off when Hermes's approval code drifts; block streak and chat limits; an enforced deadline; fail-closed handling of internal errors and missing identity fields; records of decisions and prompt outcomes.
- **Nested dispatch proof:** an integration suite, run against the installed Hermes, showing that `block` and `approve` are honoured on direct, wrapped, connector-batch, `execute_code` and MCP-server paths.
- **Evidence collector:** records `conversation_id`, classifies user rows with Hermes's strong test, and records each user message's arrival and sender for the gate.
- Pane (step 4) and model questions (step 3) are out of scope; records are written so the pane can read them.

## Capabilities

### New Capabilities

- `gate-recognition`: turning a tool call into resolved facts, an effect state and a routine / consequential / unclear class, within a bounded budget.
- `gate-authority`: who the owner is, what the owner restricted, and what the owner allowed: arrival records, freshness, the restriction ledger, the rules file, grants and their coverage, approval answers, delegation scope, and the authority of cron jobs and background reviews.
- `gate-decisions`: the gate's mode, its decision flow and fallbacks, the oversight block, outcomes and messages, whether Hermes would really ask, limits, failure handling, nested-dispatch coverage and decision records.

### Modified Capabilities

- `evidence-collection`: rows carry `conversation_id`; user rows are classified with Hermes's genuine-inbound-message test; each user message's arrival and sender are recorded for the gate.

## Impact

- New package folder `src/hermes_safeagents/gate/` (allowlisted), registered from `__init__.py` only when the gate's config says `observe` or `enforce`.
- `hooks/evidence.py` changes (conversation id, user test, arrival records); its existing tests are updated.
- New state under `~/.hermes/hermes-safeagents/gate/`: config, rules file and grant list (owner-only), decision records.
- Imports Hermes internals read-only (`approval/detection/*`, `approval/gate.py` predicates, `tools/terminal_tool.tool_session_cwd`, `agent/conversation_compression._is_real_user_message`); the inventory's file hashes are checked at startup and drift is reported.
- New local-only test suite against the installed Hermes (skipped in CI, where Hermes is absent).
- No deployment, no enforcement, no Hermes configuration change.
