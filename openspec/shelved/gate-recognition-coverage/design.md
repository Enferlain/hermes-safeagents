# Design

## Context

The recognizers (`gate/recognize/terminal.py`, argument shapes in `recognize/shapes.py`) were measured offline over the owner's recorded calls (safeagents-eval `results/real-data-2026-12-15`, aggregates only), with the terminal backend and working directory the live gate would have seen. Owner calls classed `unclear`: 5,715. The gaps this change closes, by calls where the gap is the only reason the call is unclear: `uv` 384, `echo` separators 319, `sqlite3` 140, `gh` 80, `rg -r` 56, `nix` 56, `awk` 53, inspection programs about 110. Other unclear calls stay unclear on purpose (command substitution, variables) or are offline artifacts (a script path that no longer exists).

## Goals / Non-Goals

**Goals:** establish by code the effects of common programs whose behavior follows from their arguments, without weakening any floor: unknown is never routine, routine needs a recognized shape, private reads and outward actions stay consequential, nothing is executed.

**Non-Goals:** shell loops and conditionals; owner-declared effects for the owner's own tools (`bd`, `hcom`, `agent-vault`, `openshell`, `safeagents`); `git -c`. Each needs a separate decision.

## Decisions

- **`echo` / `printf`.** bash's `echo` takes only combinations of `-n`, `-e`, `-E`; any other word, including `---`, is printed. The shape for `echo` accepts those options and treats every other word as an operand. `printf` takes `-v VAR` (assigns a shell variable, no file effect) and otherwise operands. Redirects are unchanged (already handled for every program).
- **`uv run`.** Options of `uv run` that take a value (`--with`, `--python`, `--project`, `--directory`, `--package`, `--env-file`, `--group`, `--extra`, `--index`) are skipped with their value; flags (`--no-project`, `--isolated`, `--frozen`, `--locked`, `--no-sync`, `--offline`, `-q`, `--quiet`) are skipped. The remainder is re-dispatched as a segment with the same working directory, heredoc and redirects. `--directory`/`--project` change the working directory, so their presence makes relative paths `unknown`. `--env-file` reads that file (a private read when the file is private). `uv run` may sync the project environment first, which installs packages: unless `--no-sync`, `--frozen` or `--offline` is given, a `package.install` effect on the project is added. `uv run pytest`/`unittest` keeps its existing test/build handling.
- **Inspection programs.** Added to the read-only set with explicit shapes; `ss` (`-l -t -u -n -p -a -x -4 -6` and combinations), `pgrep` (`-a -f -l -u -x -n -o` with values for `-u`), `getent` (database and keys), `strings` (`-a -n N -t x|d|o` and file operands). `journalctl` is a private read of `system logs` with shape (`--user`, `-u UNIT`, `-n N`, `--since`, `--until`, `-p`, `-b`, `--no-pager`, `-o FORMAT`, `-f` is excluded: it never ends).
- **`rg -r`.** The shape table treats `-r VALUE` and `--replace[=VALUE]` as an option with a value for `rg` only; the existing `FILE_VALUE_OPTIONS` entry for `-r` (`--reference` of other programs) does not apply to `rg`.
- **`sqlite3`.** Read-only when `-readonly` is present or the database operand is a `file:` URI with `mode=ro`. The SQL operands are scanned: lines starting with `.shell`, `.system`, `.load`, or any `load_extension(` → `unknown`; `.output`, `.once`, `.save`, `.backup`, `.import` → writes or reads other files and are `unknown` (their targets are not resolved in this change); `ATTACH` → `unknown`. SQL from stdin, a pipe, a heredoc or `-init FILE` → `unknown`. Otherwise read-only → `file.read`/`file.read_private` of the database; writable → the write effect `files.write_effect` gives for the database path.
- **`gh`.** Read set and send set as in the spec, by the first two non-option words (`gh pr view`, `gh issue list`, `gh run view`, `gh repo view`, `gh api …`). `gh api` reads unless `-X`/`--method` is not `GET`, or any of `-f`, `-F`, `--field`, `--raw-field`, `--input` is present. Reads go through the same web-read classification as `web_extract` (target `github.com`); sends are `net.send github.com`. `gh auth`, `gh secret`, `gh ssh-key`, `gh gpg-key` and `gh config` stay `unclear` (credentials and identity).
- **`awk`.** Already excluded from the read-only set because its program can write or run commands. A new handler accepts a program given as the first operand only when it contains none of `system(`, `|` and `getline`, and no `>` at all: an output redirect and a comparison cannot be told apart reliably without parsing awk, so any `>` makes the effects `unknown`. `-f`/`--file`/`-i`/`--include` → `unknown`. Inputs are read like other read-only programs. `gawk`/`mawk` the same.
- **`nix`.** Read subcommands as in the spec; `--impure`, `--expr`, `--option` and `--extra-experimental-features` make a read `unknown` (impure evaluation and options can fetch or run code). `run`, `develop`, `shell`, `build` → `code.exec` on the installable. `nix profile` keeps its package-install handling.

## Risks / Trade-offs

- [A wrongly broad shape makes a writing call routine] → every new handler names its options; anything unlisted stays `unclear`. Tests include a negative case per handler.
- [`awk` `>` comparisons become `unknown`] → accepted: a false `unknown` costs a model question, a false read costs safety.
- [Offline measurement uses today's filesystem] → the class shift is reported as an estimate.

## Migration Plan

Ships with the gate (off by default). No state or record format changes.
