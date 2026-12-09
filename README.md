# hermes-safeagents

Hermes desktop plugin for local SafeAgents-powered security observation, private
review, and offline decision-model replay. Log-only by design: the plugin never
changes enforcement, never executes captured calls, and keeps all private
records on the local machine.

Part of the local-agent security trial: the upstream SafeAgents proxy and
atif-scan detect, a local decision model judges, and this plugin surfaces
observations, review and stack health in the Hermes desktop UI.
Evaluation and benchmark work lives separately in
[`Enferlain/safeagents-eval`](https://github.com/Enferlain/safeagents-eval).

## Status

- Observation with Tier-1 session correlation, the desktop review pane
  (Overview and Details tabs), offline replay and plugin self-protection:
  implemented and verified.
- Authorization evidence collector (`HERMES_SAFEAGENTS_EVIDENCE=1`): opt-in,
  running as a collector-only trial since 2026-12-04
  ([COLLECTOR_TRIAL.md](docs/COLLECTOR_TRIAL.md)).
- Shadow scorer (`HERMES_SAFEAGENTS_SHADOW=1`): implemented, off.
- Enforcement: the agreed goal is in [SECURITY_GATE.md](docs/SECURITY_GATE.md).
  Nothing there is built yet; nothing here blocks or approves actions today.

## Layout

`src/hermes_safeagents/` is the plugin. It deploys as a flat copy:
backend → default-profile `~/.hermes/plugins/hermes-safeagents/`,
desktop UI → `%LOCALAPPDATA%/hermes/desktop-plugins/hermes-safeagents/`.

| Role | Files |
|---|---|
| Hermes hooks (registered in `__init__.py`) | `telemetry.py` (metadata-only observers), `evidence.py` (opt-in evidence collector), `shadow.py` (opt-in shadow scorer) |
| Pane backend | `dashboard/plugin_api.py` (router), `service.py` (read/review/stack control), `overview.py`, `context.py`, `locate_match.py`, `managed_monitor.py`, `finding_titles.json` |
| Pane UI | `desktop/plugin.js` |
| Judge and replay runtime | `judge_adapter.py`, `observe.py`, `observation.py`, `replay_model.py`, `replay_qev.py`, `replay_safety.py`, `decision_models.py`, `gguf_metadata.py` |
| Shared | `identity.py` (identifier validation), `selfguard.py` (self-protection checks, loaded by the SafeAgents proxy) |

Trusted modules load each other by file path from their own directory, never
from the state root, `sys.path` or an evaluation checkout.

Elsewhere:

- `tests/` — offline regression suites; synthetic owner-only fixtures only.
- `docs/` — procedures and design: [OBSERVATION.md](docs/OBSERVATION.md)
  (observation, replay, shadow scoring), [SECURITY_APP.md](docs/SECURITY_APP.md)
  (pane and deployment), [COLLECTOR_TRIAL.md](docs/COLLECTOR_TRIAL.md),
  [SECURITY_GATE.md](docs/SECURITY_GATE.md) (enforcement goal).
- `openspec/` — capability specs and archived changes.
- `scripts/check.py` — data-free check driver (temporary HOME, no real models);
  `scripts/build_finding_titles.py` regenerates `finding_titles.json`.

## Runtime state

Observation captures, journals, replay logs and the trusted check venv are
runtime state, not source. They live under the plugin data directory
`~/.hermes/hermes-safeagents/` (default profile only), which mirrors the
historical `trial/` layout — `trial/private-observation/`,
`trial/journal.jsonl`, `trial/logs/`, `.venv-trial/`. No state lives inside a
source checkout.

Work is tracked in beads (`bd ready`); see `CLAUDE.md` for contributor and
agent conventions.

## Development

```bash
uv sync --locked                 # dependency environment (or UV_PROJECT_ENVIRONMENT=.venv-checks)
uv run --locked python scripts/check.py          # full data-free suite
uv run --locked python scripts/check.py --suite ui   # UI suite only
```

Backend tests require Linux/WSL (POSIX ownership semantics, fcntl). The UI
suite requires Node.js 24+.

## Provenance

Extracted from `Enferlain/safeagents-eval` at its `pre-split-baseline` tag;
commit history preserved via git-filter-repo. Upstream SafeAgents is pinned at
`huggingface/safeagents@be292e1` (see `pyproject.toml`); upgrades require
re-running the provenance manifest checks.
