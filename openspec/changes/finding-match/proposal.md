# Proposal

## Why

The command box on a finding showed a guessed line, for example `tok = get_access_token()`, unrelated to why the call was flagged. Better information exists:
- **For an unfamiliar-host finding,** SafeAgents' own reason names the host.
- **For a scanner finding,** atif-scan computes the exact match location, but SafeAgents keeps only the check's id. Its checks are deterministic and installed locally, so re-running the same check on the recorded call finds the same spot.

## What Changes

- **`locate_match.py`,** a helper run by the service with the trial environment's Python (`-I`, a fixed argv, one process per batch of new findings, 20 s timeout). It re-runs the installed scanner on each recorded call. It returns the check, the matched argument text and the scanner's own character offsets, plus the SafeAgents and atif-scan versions. It reads nothing else, and executes, writes and sends nothing.
- **`context.locate_host` and `context.excerpt`:**
  - the host from the reason is found in the call's argument strings;
  - the excerpt is the matched line, redacted, split around the match for highlighting, plus up to three redacted lines either side;
  - the matched text is shown only if it survives redaction unchanged, otherwise its redaction marker is highlighted.
- **`service._matches`:** results are remembered per finding. Re-check results are dropped when the SafeAgents or atif-scan version changes. A failed helper run is retried later and hides only the re-check. It is off with `HERMES_SAFEAGENTS_PREVIEWS=0`.
- **`/overview`** needs-you items and **`/finding/{id}`** gain `match`.
- **The pane:** cards show `line N · …` with the flagged part highlighted, plus what was flagged and how it is known: SafeAgents' reason, or a re-check with the installed rules and its version. The detail panel shows the lines around the match. With no match, the old preview stays.

## Limits

A re-check uses today's rules on the call alone. For older findings it shows where today's rules match. The clean fix is SafeAgents recording the location itself; that is an upstream change, not made here.

## Capabilities

### Modified Capabilities
- `pane-overview`
- `pane-ui`

## Impact

`locate_match.py` (new), `context.py`, `service.py`, `overview.py`, `plugin.js`, tests, docs. It needs a `hermes serve` restart.
