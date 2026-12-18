## 1. Shapes and simple programs

- [ ] 1.1 `echo`/`printf`: literal operands, own options only; tests for `echo '---'`, `echo -n x`, `printf -v v x`, redirect write
- [ ] 1.2 Inspection programs `ss`, `pgrep`, `getent`, `strings` (reads) and `journalctl` (private read) with explicit shapes; negative tests for unknown options and `journalctl -f`
- [ ] 1.3 `rg -r`/`--replace` as output-only; test that `-r` stays a file option for other programs

## 2. Wrappers and split programs

- [ ] 2.1 `uv run` unwrapping: option skipping, re-dispatch, `--directory`/`--project` → unknown paths, `--env-file` read, sync `package.install` unless `--no-sync`/`--frozen`/`--offline`; tests for `uv run python -c`, heredoc, entry point, `uv run pytest` unchanged
- [ ] 2.2 `sqlite3`: read-only detection, dot-command and `load_extension` scan, stdin/heredoc/`-init` → unknown, writable → write of the database; tests per case including a private database
- [ ] 2.3 `gh`: read and send sets, `gh api` method and fields, web-read setting for reads, credential subcommands unclear; tests
- [ ] 2.4 `awk`/`gawk`/`mawk`: program-text check, `-f` → unknown; tests including `system(`, pipe, `>`
- [ ] 2.5 `nix`: read subcommands with `--impure`/`--expr`/`--option` → unknown, `run`/`develop`/`shell`/`build` → `code.exec`; tests

## 3. Verification

- [ ] 3.1 Full data-free suite (`scripts/check.py`), lint
- [ ] 3.2 Re-run the recognizers over the recorded calls in safeagents-eval; report the class shift (aggregates only)
- [ ] 3.3 Subagent review (Sonnet, medium) against this spec and SECURITY_GATE.md floors; fix findings
- [ ] 3.4 CHANGELOG entry under [Unreleased]
