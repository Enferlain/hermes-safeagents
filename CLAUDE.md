# Project Instructions for AI Agents

This file provides instructions and context for AI coding agents working on this project.

<!-- BEGIN BEADS INTEGRATION v:1 profile:minimal hash:46cd31e7 -->
## Beads Issue Tracker

This project uses **bd (beads)** for issue tracking. Run `bd prime` to see full workflow context and commands.

### Quick Reference

```bash
bd ready              # Find available work
bd show <id>          # View issue details
bd update <id> --claim  # Claim work
bd close <id>         # Complete work
```

### Rules

- Use `bd` for ALL task tracking — do NOT use TodoWrite, TaskCreate, or markdown TODO lists
- Run `bd prime` for detailed command reference and session close protocol
- Use `bd remember` for persistent knowledge — do NOT use MEMORY.md files

**Architecture in one line:** issues live in a local Dolt DB; sync uses `refs/dolt/data` on your git remote; `.beads/issues.jsonl` is a passive export. See https://github.com/gastownhall/beads/blob/main/docs/core-concepts/sync-concepts.md for details and anti-patterns.

## Agent Context Profiles

The managed Beads block is task-tracking guidance, not permission to override repository, user, or orchestrator instructions.

- **Conservative (default)**: Use `bd` for task tracking. Do not run git commits, git pushes, or Dolt remote sync unless explicitly asked. At handoff, report changed files, validation, and suggested next commands.
- **Minimal**: Keep tool instruction files as pointers to `bd prime`; use the same conservative git policy unless active instructions say otherwise.
- **Team-maintainer**: Only when the repository explicitly opts in, agents may close beads, run quality gates, commit, and push as part of session close. A current "do not commit" or "do not push" instruction still wins.

## Session Completion

This protocol applies when ending a Beads implementation workflow. It is subordinate to explicit user, repository, and orchestrator instructions.

1. **File issues for remaining work** - Create beads for anything that needs follow-up
2. **Run quality gates** (if code changed) - Tests, linters, builds
3. **Update issue status** - Close finished work, update in-progress items
4. **Handle git/sync by active profile**:
   ```bash
   # Conservative/minimal/default: report status and proposed commands; wait for approval.
   git status

   # Team-maintainer opt-in only, unless current instructions forbid it:
   git pull --rebase
   bd dolt push
   git push
   git status
   ```
5. **Hand off** - Summarize changes, validation, issue status, and any blocked sync/commit/push step

**Critical rules:**
- Explicit user or orchestrator instructions override this Beads block.
- Do not commit or push without clear authority from the active profile or the current user request.
- If a required sync or push is blocked, stop and report the exact command and error.
<!-- END BEADS INTEGRATION -->


## Build & Test

```bash
uv sync --locked
uv run --locked python scripts/check.py              # full data-free suite (what CI runs)
uv run --locked python scripts/check.py --suite python
uv run --locked python scripts/check.py --suite ui   # Node.js 24+
uv run --locked python scripts/check.py --suite lint # ruff, pinned in the dev group
uv run --locked python scripts/check.py --suite hermes # gate inside the installed Hermes (not in CI, not default)
```

Backend tests need Linux/WSL (POSIX ownership, fcntl). `check.py` runs them under a
temporary HOME. Tests must never start real models, touch `~/.hermes`, or read real
captures: synthetic owner-only fixtures only.

## Architecture Overview

Hermes plugin for local security observation and a security gate. Observation is
**log-only**; the gate (`gate/`, docs/SECURITY_GATE.md) can block or ask for approval, but
only when its own owner-only config says `observe` or `enforce` (it ships `off`). Nothing
here executes captured calls, and private records stay on this machine. See README.md for
the module map.

- `src/hermes_safeagents/` is organized by role: `hooks/` (runs inside Hermes),
  `pane/` (pane backend), `judge/` (judge and replay scripts), `gate/` (security gate),
  `shared/`, plus `dashboard/` and `desktop/`, whose locations Hermes fixes.
- `scripts/deploy.py` installs the tracked tree to `~/.hermes/plugins/hermes-safeagents/`
  (dry run unless `--apply`; backs up first; removes code files the tree no longer ships)
  and optionally `desktop/plugin.js` to the Windows desktop plugin folder. There is no
  build step; `plugin.js` ships as one file.
- Runtime state lives in `~/.hermes/hermes-safeagents/` (the "state root";
  `trial/private-observation/`, `trial/journal.jsonl`, `trial/logs/`, `.venv-trial/`),
  never in a checkout. Default Hermes profile only.
- `__init__.register` installs hooks: `telemetry` always; `evidence` and `shadow`
  only with `HERMES_SAFEAGENTS_EVIDENCE=1` / `HERMES_SAFEAGENTS_SHADOW=1`; the gate only
  when `~/.hermes/hermes-safeagents/gate/config.json` sets a mode other than `off`
  (environment variables never change it). Gate state and its owner CLI (`gate/cli.py`)
  live in that folder; gate records go to `trial/private-observation/gate-decisions.jsonl`.
- **Gate bridge rule.** Every Hermes import the gate makes lives in `gate/bridge.py`, each
  wrapped with a fail-closed default; the rest of `gate/` is plain data in, decision out.
  `gate/drift.py` verifies the exact Hermes modules and symbols `gate/bridge.py` relies on;
  if an approval-critical contract breaks, prompting turns off (fail-closed to block), while
  `scripts/check.py --suite hermes` proves end-to-end dispatch inside the installed Hermes.
- The pane talks to `dashboard/plugin_api.py`, which loads `pane/service.py`.
- `tests/` mirrors the package folders; `tests/ui/` covers `plugin.js`. Suites import
  fixtures across folders with absolute imports (`from hooks.test_shadow import Base`).
  `tests/hermes/` runs only under `--suite hermes` (Hermes's own Python, found from the
  `hermes` launcher or `HERMES_SAFEAGENTS_HERMES_PYTHON`) and is skipped elsewhere.

## Conventions & Patterns

- **`.gitignore` is an exact allowlist** (`gate/*.py` and `gate/recognize/*.py` are globs,
  so new gate modules are tracked). A new module, doc, script or workflow stays
  untracked until it is added there. Check `git status --ignored` after adding files.
- **Trusted modules load each other by file path**: `Path(__file__).with_name('x.py')`
  within a folder, `Path(__file__).resolve().parents[1] / 'shared' / 'x.py'` across folders
  (`pane/service.py` has `PLUGIN_ROOT` and `_sibling(name, folder)`). The installed folder
  name has a hyphen, so it is not importable, and modules must never import from
  `sys.path`, the state root or an evaluation checkout. Relative imports are used only
  when a module is loaded as part of the package (`if __package__:`), with the by-path
  load as fallback. `judge/` scripts run standalone and import their `judge/` siblings
  directly.
- **Hooks must never block Hermes.** `pre_tool_call` is fail-closed in Hermes: callbacks
  return `None`, never raise, and only enqueue; I/O happens on the writer thread.
- **Privacy.** Records are owner-only (dir 0700, files 0600, symlinks refused).
  Redact before queueing. Never paste raw captures, journals or evidence rows into chat,
  issues, commits or docs.
- **Changes go through OpenSpec** (`openspec/`) for anything user-visible or
  behavioural, then get a CHANGELOG entry under `[Unreleased]` naming the change.
  Review before each commit. Commit subjects read `Area: what changed`.
- **Agent review.** Before handing off work or committing it, have it reviewed by a
  subagent running Sonnet at medium effort, sized to the change: one reviewer for a
  normal change, none for a trivial one (a typo, a one-line doc fix). Give the reviewer
  the diff or the files and what they must hold to (the spec, SECURITY_GATE.md, these
  conventions); fix what it finds before committing.
- **Owner approval** is required for deploying, changing the gateway environment,
  restarting services, or switching anything toward enforcement.
- Keep `version` in step across `pyproject.toml`, `plugin.yaml` and
  `dashboard/manifest.json` (`tests/repo/test_metadata.py` enforces it).
