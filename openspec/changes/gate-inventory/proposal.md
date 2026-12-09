# Proposal

## Why

Every later step of the security gate (docs/SECURITY_GATE.md §14) depends on how the installed Hermes actually dispatches tool calls, follows chats, identifies senders and decides whether a human will really be asked. Those facts were last checked on Hermes `579yzazb` (2026-12-06); the gateway now runs v0.23.6 (`1a7d439`) under home-manager, and three of the files the gate depends on have changed since. This step establishes the facts before any gate code is written (bead hermes-safeagents-2o9.1).

## What Changes

- New document `docs/GATE_INVENTORY.md` answering each §14.1 question with evidence: a `file:line` in the installed Hermes, a captured record from the evidence collector (counts and field names only), or a stated observation. Each answer ends in a consequence for the gate design: confirmed, changed (with the doc section to amend), or open.
- Appendix A of SECURITY_GATE.md re-verified point by point on the installed build; corrections are made in SECURITY_GATE.md itself.
- Questions added since 2026-12-06 and found during scoping:
  - how a plugin can tell the agent that a pane approval lets it retry (§11);
  - tool calls that arrive inside the tool-search and connector-batch wrappers (the gate must judge the underlying tool);
  - `/steer` rows (mid-turn user messages), which the restriction ledger must read;
  - session worktrees, which change where paths resolve.
- No plugin behaviour changes, no enforcement, no Hermes or gateway configuration changes. Nothing is deployed.

## Capabilities

### New Capabilities

None. This change produces documentation only; the gate's capabilities are specified from step 2 on, using what this inventory finds.

### Modified Capabilities

None. `.openspec.yaml` sets `skip_specs: true`.

## Impact

- New: `docs/GATE_INVENTORY.md` (added to the `.gitignore` allowlist).
- Updated: `docs/SECURITY_GATE.md` (Appendix A, and any section an inventory answer changes), `CHANGELOG.md`.
- Read only: the installed Hermes under `/nix/store/…-hermes-agent-*/lib/python3.14/site-packages`, `~/.hermes/config.yaml` (setting names and values that affect approvals; no secrets), the evidence store (field names and counts; no user text), the plugin's own source.
- No change to `src/`, tests, the deployed plugin, the gateway, or `~/.hermes`.
