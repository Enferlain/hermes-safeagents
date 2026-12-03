# Spec Delta

## MODIFIED Requirements

### Requirement: Collector-only validation
An `evidence-report` command SHALL summarize the evidence store with counts only, so that the collector can be validated before any model scoring:
- record types, gaps, decider classes, approval attribution and redactions;
- provenance by task shape;
- hook latency percentiles per record type;
- rows missing from each process's sequence;
- snapshot coverage of dispatched calls.

#### Scenario: Report on a store
- **WHEN** `observe.py evidence-report --store DIR` runs
- **THEN** it prints JSON counts and no recorded text

#### Scenario: Dropped row
- **WHEN** a row of a process's sequence never reaches the store
- **THEN** `dropped_rows.missing_in_sequence` counts it

## ADDED Requirements

### Requirement: Harness authorship is structural
A request SHALL be classified `harness` only when all of these hold:
- its user message is exactly Hermes's review-fork composition of a pinned prompt;
- its task id has the review-fork shape (uuid4) and is neither the session's own task nor a compaction continuation;
- a turn of the session's own task was observed;
- no other user-role row in the request's history starts with that prompt.

A rejected match SHALL be recorded as `harness_prompt_unverified`.

#### Scenario: User pastes the review prompt
- **WHEN** a user's own message in the session task, in a `/background` task, or in a uuid4 entry point without an observed session task starts with a pinned review prompt
- **THEN** the request is not classified `harness`, and the gap is recorded

### Requirement: Harness cross-check
`evidence-report --agent-log` SHALL cross-check every harness snapshot against a logged background-review turn of its session. It reads only session ids and times from the log.

#### Scenario: Harness without a review turn
- **WHEN** a harness snapshot has no logged review turn of its session within 10 minutes before it
- **THEN** the report counts it in `harness_without_review_turn`

### Requirement: Bounded argument digest
The `pre_tool_call` argument digest SHALL hash at most 1 MiB of canonical bytes, with total copying and allocation bounded independently of the number of items, and the same digest as hashing the full canonical encoding up to the cap.

#### Scenario: Many large strings
- **WHEN** arguments hold 40,000 references to a 2 MB string
- **THEN** the digest completes in well under a second, marked truncated
