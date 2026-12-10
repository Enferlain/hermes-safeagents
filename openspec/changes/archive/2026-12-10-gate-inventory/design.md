# Design

## Context

The installed Hermes is a Nix build (home-manager unit `hermes-agent.service`, v0.23.6 `1a7d439`); its Python sources are readable under `/nix/store/…/site-packages`. Read-only reference copies from the earlier build (`579yzazb`, 2026-12-06) sit in `~/Projects/reference/stage5-gate/hermes/`; of the files copied there, `agent/tool_executor.py`, `agent/turn_context.py` and `session_rules/turns.py` have changed. The evidence collector has been recording real gateway traffic since 2026-12-04, so some questions (compaction links, fork tasks, approval events) can be checked against observed rows, not only code.

## Goals / Non-Goals

**Goals:**
- An answer with evidence for every §14.1 question and every Appendix A point, so step 2 can be specified without guessing.
- Answers that can be re-checked when Hermes updates.

**Non-Goals:**
- Designing the gate's recognizers or questions (steps 2 and 3).
- Changing Hermes, its configuration, the gateway or the deployed plugin, even temporarily.
- Covering tools' argument semantics in depth: this step lists tool names and argument shapes; recognizers come later.

## Decisions

**1. Evidence order: source, then recorded behaviour, then isolated probes.**
- Read the installed source first and cite `file:line`.
- Where the code path depends on runtime state (approval mode, hosted-room policy, session lineage), confirm against what the evidence store already recorded, using field names and counts only.
- Only where both leave the answer ambiguous, run a probe: a throwaway plugin loaded by a Hermes process with a temporary `HOME` and `HERMES_HOME` (as `scripts/check.py` does), no model credentials, no gateway. Probes are scripts in the scratchpad, never committed, and their transcripts are summarized, not pasted.
- *Alternative considered:* probing the live gateway with a logging plugin. Rejected: it changes the running system and would capture real conversation data.

**2. One section per question, with a fixed shape:** question; answer; evidence (`file:line`, record counts, or probe summary); consequence for the gate: **confirmed** (SECURITY_GATE.md stands), **changed** (the section is amended in this change), or **open** (becomes a question for step 2, with its bead).

**3. Pin what was read.** The inventory header records the Hermes version, upstream commit and store path, and a table of the cited files with their sha256. When Hermes updates, comparing hashes shows which answers need re-checking.
- *Alternative considered:* copying the cited files into the repo. Rejected: it duplicates upstream code in a published repo; hashes suffice to detect drift, and the reference copies stay local.

**4. Corrections land in SECURITY_GATE.md in the same change,** so the agreed design and the facts never disagree on `main`. Appendix A is rewritten against the installed build.

**5. Privacy.** The inventory never contains user text, captured arguments, tokens or `.env` values. Config is cited by setting name and value only for approval-related settings (`approvals.*`, `cron_mode` and similar), never secrets.

## Risks / Trade-offs

- [A home-manager update replaces Hermes mid-step] → The header pins the build; re-run the hash comparison before closing the step and re-check any changed file.
- [Static reading misses a dynamic path, e.g. a plugin or hosted-room policy that sets the effective approval mode at runtime] → Trace each decision to the function that computes it, not to config alone; mark anything not traced as open.
- [The evidence store covers gateway traffic only] → Answers that need desktop or CLI behaviour say so and rely on source or an isolated probe.
- [A probe accidentally touches real state] → Probes run only with temporary `HOME`/`HERMES_HOME` and no network credentials; the task list checks `~/.hermes` is unchanged afterwards (mtime of `config.yaml`, `.env`, the plugin directory).
