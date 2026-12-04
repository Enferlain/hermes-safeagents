# Proposal

## Why

The tamper check (bead hermes-safeagents-p85) confirmed the following:
- A hand-started headless `hermes serve` returns its dashboard session token in `GET /` to any loopback caller. With that token, this plugin's API accepts writes: labels, follow-ups, replay, stack start.
- More fundamentally, the agent runs as the owner's OS user. It can also edit the plugin's store, code and settings directly.

API authentication cannot be the boundary. The tool call is. SafeAgents' own self-protection matches only `~/.safeagents` and its CLI, not this plugin.

## What Changes

- `selfguard.py`: one table of patterns for the plugin's state and code paths, its settings, and its API, including the token page and the session header. It has two consumers:
  - an atif-scan `--plugin` factory (`checks()`, HIGH severity) that the plugin's stack start now passes to the SafeAgents proxy;
  - `matches()`, used by the evidence collector on a bounded copy of each dispatched call's arguments. The result is recorded as `self_protection` on `tool_dispatch` rows and counted in `evidence-report`.
- While SafeAgents runs log-only, matches become FLAG findings. Under any future enforcement, they would block.

## Capabilities

### New Capabilities
- `self-protection`: detection of tool calls targeting this plugin.

## Impact

- Adds `selfguard.py`, a proxy argument in `service.py`, a field on collector rows, and tests.
- Live effect only after the plugin files are reinstalled and the stack is restarted. Both need owner approval.
- The token page itself is Hermes behaviour. Raising it upstream would be a public issue and needs the owner's decision.
