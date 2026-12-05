# Proposal

## Why

The owner asked whether a Details finding card has everything needed to label it. It does not. The card is missing:
- the whole call: it shows only the first line, and the line that tripped the check is usually further down;
- the judge's reason, which is recorded but not shown;
- what the call was for;
- which conversation it came from: older findings show as "Not correlated to a Hermes session".

Its technical identity is also mostly "Unknown" rows.

## What Changes

- **`GET /finding/{id}`** (journal findings only, on demand, never polled in bulk) returns:
  - the whole call, rendered from the journal's arguments with the shadow scorer's redaction, plus PEM blocks (from the header or the shared header marker through the END line) and credential flag values, at most 4,000 characters, with multi-line values shown as written;
  - the detector signals with their titles. The journal does not record the matched text, and the response says so;
  - the judge's outcome and recorded reason, redacted, at most 800 characters;
  - the Hermes conversation, found in every session in `state.db`: a call with the same tool, a call id and identical arguments (compared as data) within 15 s before to 120 s after the journal record, unique or nothing. Fetched once per opening and cached. When found, it includes the title, the typed request and the outcome Hermes recorded;
  - otherwise the latest user text the proxy saw, labelled as possibly including harness text.

  It returns 404 with `HERMES_SAFEAGENTS_PREVIEWS=0`, for non-journal ids, and outside the default profile. `/events` stays argument-free.
- **Details finding cards** get **Show full call & context**, which loads this panel. Technical identity drops its Unknown rows for journal findings.

## Capabilities

### Modified Capabilities
- `pane-overview`
- `pane-ui`

## Impact

- `context.py` (`full_arguments`, `reason_text`, `proxy_request`, `find_call`), `service.finding`, a route, `plugin.js`, and tests.
- The backend change needs a `hermes serve` restart.
