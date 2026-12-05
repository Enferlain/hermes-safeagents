## ADDED Requirements

### Requirement: On-demand finding detail
`GET /finding/{id}` SHALL return, for one journal finding:
- the whole call, redacted and bounded;
- its detector signals;
- the judge's outcome and reason;
- the request it served;
- the linked Hermes conversation, when exactly one call with the same tool and identical arguments is found near the record's time.

It SHALL be unavailable when previews are off. It SHALL never contribute arguments to `/events` or `/status`.

#### Scenario: Private key in the arguments
- **WHEN** a finding's arguments contain a PEM private key
- **THEN** the returned call shows a redaction marker in place of the whole block, and the text after its END line stays visible

#### Scenario: Two sessions ran the same call
- **WHEN** two sessions have a call with the same tool and identical arguments in the window
- **THEN** no conversation is linked
