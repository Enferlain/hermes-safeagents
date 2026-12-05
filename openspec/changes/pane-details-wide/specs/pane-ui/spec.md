## ADDED Requirements

### Requirement: Details summary
The Details tab SHALL open on, in this order:
1. a protection layers card;
2. verdict totals for the current managed run;
3. the Replay controls;
4. the audit counts;
5. one collapsed diagnostics fold, holding component health, raw diagnostics and the Guard and Judge evidence.

Findings, follow-ups and activity SHALL follow, with their existing guards. Raw route diagnostics SHALL appear only inside the fold.

#### Scenario: Not covered with a routing diagnostic
- **WHEN** the observation state carries a raw routing diagnostic
- **THEN** the layers card shows "Not covered" with a fixed description, and the diagnostic text appears only after opening the fold

### Requirement: Wide overview sections
The wide Overview SHALL show a headline band with the healthy layer count, then Needs you beside Sessions today, then a full-width table of this conversation's newest calls. The table rows SHALL show time, tool, target, the pinned finding's title, and its tag or the call status.

#### Scenario: Pinned finding in the live table
- **WHEN** a finding is pinned to a call in this conversation
- **THEN** that row is highlighted and shows the finding's title and tag
