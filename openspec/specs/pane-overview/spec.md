# pane-overview Specification

## Purpose

Defines the read-only overview projection the redesigned Security pane draws from: coverage, protection layers, today's counts, open findings with plain titles and template explanations, and session activity, with unknown values reported as null.

## Requirements

### Requirement: Overview projection
`GET /overview` SHALL return the coverage state, protection layers, today's counts with 24 hourly buckets, open findings and the session's activity grouped by turn. Everything SHALL be derived from the same records as `status` and `events`. Missing data SHALL be returned as `null`, never as an invented zero.

#### Scenario: Unverified run
- **WHEN** the route is observed but managed-run identity is unverified
- **THEN** the state is `partly_watching`, with a reason, never `watching`

#### Scenario: Missing journal
- **WHEN** no proxy journal exists
- **THEN** `today.findings` and `today.block_level` are `null`

#### Scenario: Unhealthy review store
- **WHEN** the review subsystem is unhealthy
- **THEN** `needs_you.count` is `null`

### Requirement: Plain titles and explanations
Each finding SHALL carry a title from the generated catalogue, the rule-reason table or the selfguard titles, in that order of specificity, with a readable form of the id as the fallback. Its one-line explanation SHALL come from fixed templates over recorded fields only. It SHALL never claim that a call was stopped while monitoring only observes.

#### Scenario: Block-level verdict while observing
- **WHEN** a journal verdict is `blocked` and enforcement is off
- **THEN** the explanation says the call was scored block-level and nothing was stopped

#### Scenario: Credential detector
- **WHEN** a finding's signal is `observation.credentials_exposed`
- **THEN** its title is "Possible credential-like value"
