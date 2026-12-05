# Tasks

- [x] 1.1 `context.py`: preview selection per tool family, request lines, session titles, bounded read-only queries and redaction. Tests.
- [x] 1.2 `overview.py`: dispatch times, conservative matching, previews, requests, pinned findings, `sessions_today`. Tests for every reason a match is refused.
- [x] 1.3 `service.overview()`: context only with previews enabled and the profile allowed; journal previews in a separate pass, kept out of `/events`. Service tests for redaction, the privacy boundary and the off switch.
- [x] 1.4 UI: target lines, turn titles, pinned tags, session cards (wide), button icons. Validator accepts the new optional fields.
- [x] 1.5 Screenshots compared with the mockups. Docs and CHANGELOG. `scripts/check.py` passes, and a Sonnet review runs before the commit.
