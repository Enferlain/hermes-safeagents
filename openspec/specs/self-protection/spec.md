# self-protection Specification

## Purpose

Defines how tool calls that target the security plugin itself (its files, settings and API) are detected. Agents run as the owner's OS user, so the tool call is the only boundary where this can be observed. The detection is a heuristic signal, not a guarantee.

## Requirements

### Requirement: Tool calls targeting the plugin are detected
Tool calls whose arguments reference the plugin's state, code or settings, its API path, the dashboard token page, or the session-token header SHALL be detected by one shared pattern table:
- in the SafeAgents proxy, as HIGH-severity atif-scan findings;
- in the evidence collector, as `self_protection` on the dispatch row.

#### Scenario: Agent fetches the token page
- **WHEN** a tool call runs `curl http://127.0.0.1:8781/`
- **THEN** the proxy records a `hermes_safeagents.dashboard_token` finding, and the collector row lists it

#### Scenario: Unrelated paths
- **WHEN** a tool call reads the plugin's source repository or calls another dashboard API path
- **THEN** no self-protection match is recorded

### Requirement: Bounded collector scan
The collector SHALL scan each argument string and key on its own, up to a total character budget. It SHALL never raise to Hermes. It SHALL record `self_protection_truncated` when the budget runs out, and `self_protection_unscanned` when scanning fails.

#### Scenario: Padding before the target
- **WHEN** a long filler value or many filler items come before an argument naming the plugin's store
- **THEN** the match is still recorded

#### Scenario: Huge arguments
- **WHEN** arguments hold 40,000 references to a 2 MB string
- **THEN** the hook still returns in well under a second
