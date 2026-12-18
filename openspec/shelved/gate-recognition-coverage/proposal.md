# Shelved proposal

Set aside by the owner on 2026-12-15. Historical draft only. See [gate-model](../../changes/gate-model/design.md) for the active plan.

## Why

Run offline over the owner's recorded Hermes traffic (18,392 tool calls, 2026-08-17 to 2026-12-15), the gate's recognizers class 33% of calls `unclear`, and most of those are common programs whose effects code can establish but the recognizers do not know yet: `uv run` (424 unclear calls), `echo` with a `---` separator (552), `sqlite3` (226), `gh` (161), `rg -r` (137), `awk` (135), `nix` (69) and read-only inspection tools such as `ss`, `pgrep` and `journalctl`. Every `unclear` call reaches the decision model, and the recordings showed that a model asked to authorize a call whose effects are unknown treats the unknown as suspicion. Effects code can establish should be established by code (owner direction 2026-12-15: extend the deterministic recognizers first; resolve effects before judging authorization).

## What Changes

- `echo` and `printf` treat words that are not their own options as literal text, as bash does, so `echo '---'` is a recognized shape.
- `uv run` is unwrapped: the command it runs is recognized as if run directly. A command that is neither a known program nor an interpreter (a project entry point) stays unrecognized, as now.
- Read-only inspection programs get recognized shapes: `ss`, `pgrep`, `getent`, `strings`, `journalctl` (`journalctl` reads system logs, which are private).
- `rg -r` / `--replace` is recognized as an output-only option.
- `sqlite3` is a read of the database file with `-readonly` or a `mode=ro` URI and no dot-command that writes or runs something; otherwise it writes the database file. Dot-commands that run programs or load code (`.shell`, `.system`, `.load`) and `load_extension` make the effects `unknown`.
- `gh` subcommands are split into reads of GitHub (`view`, `list`, `status`, `diff`, `checks`, and `api` without a writing method or fields) and sends to GitHub (`create`, `comment`, `edit`, `merge`, `close`, `review`, `delete`, and `api` with a writing method or fields). Other subcommands stay `unclear`.
- `awk` is a read of its input files when its program text has no `system(`, pipe, output redirection or command `getline`, and is not read from a file; otherwise the effects are `unknown`.
- `nix` read subcommands (`eval`, `log`, `path-info`, `search`, `flake show`, `flake metadata`, `store ls`) are reads; `run`, `develop`, `shell` and `build` run code.
- Not in this change: shell loops and conditionals (`for`, `while`, `if`), and a rules-file table for the owner's own command-line tools. Both need their own decisions.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `gate-recognition`: adds requirements for the programs above; the existing floors (unknown is never routine, routine needs a recognized shape, private reads are consequential, nothing is executed) are unchanged and apply to every new recognizer.

## Impact

- Code: `src/hermes_safeagents/gate/recognize/terminal.py`, `recognize/shapes.py`; tests under `tests/gate/` with synthetic commands only.
- No change to decisions, authority, records or the bridge; no Hermes files involved, so GATE_INVENTORY is unaffected.
- Evaluation (outside this repo): the class shift is measured by re-running the recognizers over the recorded calls in `safeagents-eval`, aggregates only.
