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
- Security gate ([SECURITY_GATE.md](docs/SECURITY_GATE.md)): step 2, the code part,
  is built in `gate/`; `--suite hermes` proves inside the installed Hermes that its block and approve directives hold on every dispatch path. It ships
  **off**: modes are off / observe / enforce in its own owner-only config, and switching it
  on needs the owner. The [step 3 classifier interface](src/hermes_safeagents/gate/classifier.py)
  uses request-specific owner evidence and an optional [restriction worker](src/hermes_safeagents/gate/ledger.py).
  The [local decision and LLM adapters](docs/GATE_MODEL_SMOKE.md) have passed synthetic smoke checks.
  [Reviewer profiles](docs/GATE_MODEL_SMOKE.md#reviewer-settings) keep prompts, response formats, stages and evidence separate from inference and enforcement.
  [Model observation](docs/GATE_MODEL_SMOKE.md#model-observation-in-hermes) requires separate owner consent.
  Both interfaces have registered-hook tests with synthetic loopback services. Enforcement still uses
  the code-only fallback when rules and allowances leave a call undecided.
  The [same-model context comparison](docs/GATE_MODEL_SMOKE.md#same-model-context-comparison-2026-12-19)
  found no configuration ready for enforcement. See the [implementation plan](openspec/changes/gate-model/tasks.md).

## Layout

`src/hermes_safeagents/` is the plugin, organized by role. `scripts/deploy.py`
installs it: backend → default-profile `~/.hermes/plugins/hermes-safeagents/`,
desktop UI → `%LOCALAPPDATA%/hermes/desktop-plugins/hermes-safeagents/`.

| Folder | Role | Files |
|---|---|---|
| `./` | Hermes entry point | `__init__.py` (registers the hooks), `plugin.yaml` |
| `hooks/` | Runs inside Hermes on every call | `telemetry.py` (metadata-only observers), `evidence.py` (opt-in evidence collector), `shadow.py` (opt-in shadow scorer) |
| `pane/` | Pane backend | `service.py` (read/review/stack control), `overview.py`, `context.py`, `locate_match.py`, `managed_monitor.py`, `finding_titles.json` |
| `judge/` | Judge adapter and offline replay (standalone scripts under `.venv-trial`) | `judge_adapter.py`, `observe.py`, `observation.py`, `replay_model.py`, `replay_qev.py`, `replay_safety.py`, `decision_models.py`, `gguf_metadata.py` |
| `gate/` | Security gate (off by default) | `facts.py`, `shell.py`, `paths.py`, `recognize/` (effects per tool family), `authority.py`, `ledger.py`, `classifier.py`, `reviewer.py`, `review_stages.py`, `review_evidence.py`, `inference.py`, `adapters.py`, `decide.py`, `state.py`, `cli.py` (owner command), `bridge.py` (every Hermes import), `deadline.py`, `drift.py`, `hermes_hashes.py`, `records.py`, `hook.py` |
| `shared/` | Used across folders | `identity.py` (identifier validation), `selfguard.py` (self-protection checks, also loaded by the SafeAgents proxy) |
| `dashboard/` | Hermes dashboard mount | `manifest.json`, `plugin_api.py` (router) |
| `desktop/` | Pane UI | `plugin.js` |

Trusted modules load each other by file path inside the installed plugin
folder, never from the state root, `sys.path` or an evaluation checkout.

Elsewhere:

- `tests/` — offline regression suites, in folders mirroring the package (`ui/` for
  `plugin.js`, `deploy/` for the installer); synthetic owner-only fixtures only.
- `docs/` — procedures and design: [OBSERVATION.md](docs/OBSERVATION.md)
  (observation, replay, shadow scoring), [SECURITY_APP.md](docs/SECURITY_APP.md)
  (pane and deployment), [COLLECTOR_TRIAL.md](docs/COLLECTOR_TRIAL.md),
  [SECURITY_GATE.md](docs/SECURITY_GATE.md) (enforcement goal).
- `openspec/` — capability specs and archived changes.
- `scripts/check.py` — data-free check driver (temporary HOME, no real models);
  `scripts/deploy.py` — installer (dry run unless `--apply`; backs up first);
  `scripts/build_finding_titles.py` regenerates `pane/finding_titles.json`.

## Runtime state

Observation captures, journals, replay logs and the trusted check venv are
runtime state, not source. They live under the plugin data directory
`~/.hermes/hermes-safeagents/` (default profile only), which mirrors the
historical `trial/` layout — `trial/private-observation/`,
`trial/journal.jsonl`, `trial/logs/`, `.venv-trial/`. The gate keeps its config,
rules, grants and signed digests in `gate/` (owner-only; `python gate/cli.py init`
creates it). No state lives inside a source checkout.

Work is tracked in beads (`bd ready`); see `CLAUDE.md` for contributor and
agent conventions.

## Development

```bash
uv sync --locked                 # dependency environment (or UV_PROJECT_ENVIRONMENT=.venv-checks)
uv run --locked python scripts/check.py          # full data-free suite
uv run --locked python scripts/check.py --suite ui   # UI suite only
uv run --locked python scripts/check.py --suite lint # ruff (syntax errors and pyflakes)
uv run --locked python scripts/check.py --suite hermes # the gate inside the installed Hermes (local only)
```

Backend tests require Linux/WSL (POSIX ownership semantics, fcntl). The UI
suite requires Node.js 24+.

## Provenance

Extracted from `Enferlain/safeagents-eval` at its `pre-split-baseline` tag;
commit history preserved via git-filter-repo. Upstream SafeAgents is pinned at
`huggingface/safeagents@be292e1` (see `pyproject.toml`); upgrades require
re-running the provenance manifest checks.
