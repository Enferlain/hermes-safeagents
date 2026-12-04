# Proposal

## Why

The pane is being redesigned around three everyday questions: am I covered, does anything need me, and what has the agent been doing. The design is in the concept mockups linked from bead hermes-safeagents-5k9.

Today the UI stitches its answers together from `status` and `events`. It also turns detector ids and reason codes into text itself, and some findings show raw ids such as `observation.credentials_exposed`. The new UI needs one projection of the backend's data that is ready to draw, built only from recorded facts.

## What Changes

- **`GET /api/plugins/hermes-safeagents/overview?session_id=`**, a read-only projection of the existing status and event data. It returns:
  - a coverage `state` (`watching` / `partly_watching` / `not_watching` / `unknown`) that keeps the existing rules: observing requires verified managed-run identity; the reason comes from the first unhealthy component;
  - protection `layers`;
  - `today` counts and 24 hourly buckets;
  - `needs_you` findings, each with a plain title and a one-line explanation;
  - this session's activity grouped by turn.
- **`finding_titles.json`**, generated from the installed SafeAgents and atif-scan check specs by `scripts/build_finding_titles.py`. Reason-code text moves from the UI into the backend, and selfguard titles are added. Unknown ids fall back to a readable form of the id. Titles are never invented.
- **Explanations** are fixed templates over recorded fields only (verdict, judge outcome and consultation, execution status). No model writes them.

## Capabilities

### New Capabilities
- `pane-overview`

## Impact

A new pure module `overview.py`, a service method, an API route, the catalogue and its generator, and tests. The existing endpoints and the current UI are unchanged. Nothing is deployed.
