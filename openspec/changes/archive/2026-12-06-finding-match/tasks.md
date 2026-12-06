# Tasks

- [x] 1.1 The `locate_match.py` helper (trial environment, batch, versions).
- [x] 1.2 `locate_host` and `excerpt` (redaction-safe highlight, context lines). Tests, including a match that is itself a credential.
- [x] 1.3 `service._matches` (cache, version reset, failure isolation) wired into `/overview` and `/finding`. A test with a mocked helper.
- [x] 1.4 UI: match box, note and detail context with highlight. A UI test.
- [x] 1.5 Real-data smoke test: 32 of 32 scanner findings and 23 host findings located, about 0.65 s first and cached after. Docs and CHANGELOG. A Sonnet review runs before the commit.
