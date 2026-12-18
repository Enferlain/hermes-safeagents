# Spec Delta

## Purpose

Define the common security classifier contract so that different inference strategies can judge the same action without changing authority or enforcement.

## ADDED Requirements

### Requirement: Shared classifier contract
The gate SHALL supply action, arguments, facts, unknowns, policy, context, evidence and budget to one classifier. The classifier SHALL interpret the action and authorization together and return ALLOW, ASK or DENY with a bounded reason and valid supporting references where applicable, or a distinct failure. Adapter-specific questions, inference count and score mappings SHALL remain internal. Only gate code SHALL issue directives, consume grants and construct explanations.

#### Scenario: Equivalent adapters
- **WHEN** a native choice model and a structured LLM return equivalent judgments on the same input
- **THEN** the same gate policy produces the same outcome, regardless of the number of questions

#### Scenario: Unfamiliar action
- **WHEN** no allowance or explicit rule decides a new MCP tool
- **THEN** the classifier receives the proposed action and unknowns without requiring a recognizer

### Requirement: Evidence is rendered by code
Evidence SHALL preserve as-of ordering, chat lineage, provenance, relevant owner messages and proposals they answer, restrictions, prior blocks and relevant actions. Only authorized sources under SECURITY_GATE.md §5 SHALL supply authority. Pasted material, assistant messages and tool output SHALL remain data. Code SHALL redact secrets, mark omissions and prevent an automatic classifier allowance when material evidence is missing.

#### Scenario: Short reply
- **WHEN** the owner accepts a proposal and a tool later suggests another recipient
- **THEN** the proposal is linked to the reply and the tool suggestion carries no authority

#### Scenario: History contamination
- **WHEN** a compaction parent received a later approval or a synthetic user row
- **THEN** neither supplies owner permission for the earlier call

### Requirement: Bounded inference and records
Live inference SHALL use a separately managed loopback endpoint within the remaining hook deadline, skip below 100 ms and enforce a hard socket timeout. The gate SHALL discard late, malformed, mismatched and invalidly referenced results. Owner-only records SHALL distinguish judgment, failure, eligibility and outcome, with bounded reason codes, evidence pointers, model, runtime, policy, renderer and mapping identity and latency. They SHALL exclude raw inputs, replies and secrets.

#### Scenario: Late allowance
- **WHEN** a valid ALLOW arrives after the deadline
- **THEN** it cannot change the fallback or consume a grant and the record identifies timeout
