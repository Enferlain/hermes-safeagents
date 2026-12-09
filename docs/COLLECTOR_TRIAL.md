# Collector-only trial: procedure, checks and rollback

**Status: running since 2026-12-04 (bead hermes-safeagents-dij), gateway and `hermes serve`. The goal it feeds is now [SECURITY_GATE.md](SECURITY_GATE.md).** Originally, deploying the plugin, changing the gateway environment and restarting the gateway each needed the owner's explicit approval. The shadow scorer stays **disabled** throughout: `HERMES_SAFEAGENTS_SHADOW` is never set, so no decision model is called. Enforcement, approvals, judge behavior and thresholds are unchanged, and benchmark labels stay proposed.

## What the trial measures

The evidence collector (`HERMES_SAFEAGENTS_EVIDENCE=1`) only observes. Every callback returns `None`, never raises, and only enqueues to the existing writer thread. It records request snapshots, approval events, compaction links, lifecycle and tool-dispatch identity to `authorization-evidence.jsonl` (owner-only). The trial checks five things on live traffic:

1. hook latency;
2. dropped records;
3. provenance correctness;
4. snapshot coverage;
5. privacy.

Only then would a shadow dry run be proposed.

## Starting point (2026-12-03)

- Installed plugin: `~/.hermes/plugins/hermes-safeagents/`, identical to hermes-safeagents commit `6ad978a`. It has no `evidence.py` or `shadow.py`.
- Gateway: systemd user unit `hermes-wsl-gateway.service` (`hermes gateway run --replace --external-supervisor`). `HERMES_SAFEAGENTS_*` is not in its environment.
  - Since then the gateway runs as the home-manager unit `hermes-agent.service` (`hermes gateway`), and the flag lives in `~/.hermes/.env`, which Hermes loads at startup. The commands below use that setup.
- The trial installs six files from the `evidence-collector` branch head: `__init__.py`, `evidence.py`, `shadow.py`, `telemetry.py`, `service.py`, `observe.py`.
  - `telemetry.py` and `service.py` carry the earlier observation hardening: `pre_tool_call` no longer does synchronous storage I/O, and the Tier-1 correlation is causal.
  - `shadow.py` is installed because `__init__.py` imports it. It registers nothing unless `HERMES_SAFEAGENTS_SHADOW=1`.
- Baseline: no `pre_tool_call plugin callback timed out` lines in the gateway journal over the previous two days. Record a fresh baseline count of the journal check below just before deploying.

## Deploy (after approval)

```bash
REPO=~/Projects/hermes-safeagents
PLUGIN=~/.hermes/plugins/hermes-safeagents
# 0. Install only a clean, committed, checked tree (no modified or untracked files); record which commit.
#    Stop here if either check prints STOP.
( cd "$REPO" && test -z "$(git status --porcelain)" ) || echo "STOP: uncommitted or untracked files"
( cd "$REPO" && TMPDIR=$(mktemp -d) python scripts/check.py ) || echo "STOP: checks failed"
git -C "$REPO" rev-parse --short HEAD   # record the installed commit

# 1–2. Back up the installed plugin and install the tree, checked by hash.
#      Read the dry-run plan first; --apply prints the backup directory.
( cd "$REPO" && python scripts/deploy.py ) && ( cd "$REPO" && python scripts/deploy.py --apply )

# 3. Enable the collector only: one line in Hermes's .env (loaded at gateway startup).
grep -q '^HERMES_SAFEAGENTS_EVIDENCE=' ~/.hermes/.env || echo 'HERMES_SAFEAGENTS_EVIDENCE=1' >> ~/.hermes/.env
grep -oE '^HERMES_SAFEAGENTS_[A-Z_]+=[01]' ~/.hermes/.env   # exactly EVIDENCE=1, no SHADOW

# 4. Restart the gateway (live service restart; part of the approval).
systemctl --user restart hermes-agent
grep 'Mounted plugin API routes: /api/plugins/hermes-safeagents' ~/.hermes/logs/agent.log | tail -1   # fresh timestamp
```

Sessions started in a plain terminal `hermes` process do not inherit the unit's environment. They are not observed unless the variable is also exported there. The trial covers gateway traffic.

## First check (after one real conversation)

```bash
STORE=~/.hermes/hermes-safeagents/trial/private-observation
stat -c '%a %n' "$STORE" "$STORE"/authorization-evidence.jsonl   # expect 700 and 600
test ! -e "$STORE/authorization-shadow.jsonl" && echo "scorer off: OK"
LOGS=(); for f in ~/.hermes/logs/agent.log*; do LOGS+=(--agent-log "$f"); done   # current + rotated logs
python ~/Projects/hermes-safeagents/src/hermes_safeagents/judge/observe.py --store "$STORE" evidence-report "${LOGS[@]}"
```

The report prints counts only, never recorded text. From the agent logs it reads only the session id and time of `origin=background_review` turn-start lines.

## Daily checks during the trial (suggested: 7 days)

Run the report and the journal check:

```bash
cat ~/.hermes/logs/agent.log ~/.hermes/logs/gateway.log | grep "^$(date +%F)" | grep -cE "pre_tool_call plugin callback timed out|Hook 'pre_tool_call' callback .* timed out|Evidence observation unavailable|Security observation (write failed|queue full|unavailable)"
```

| Check | Source | Pass | Stop and roll back |
|---|---|---|---|
| Hook latency | `evidence.hook_latency_us` (callback start to row queued, per record type) | `tool_dispatch` p99 < 2,000 µs; every type p99 < 10,000 µs; max < 100,000 µs | any `pre_tool_call` timeout or block in the journal; `tool_dispatch` max ≥ 1 s |
| Dropped records | `evidence.dropped_rows` (gaps in each process's row sequence), journal `Security observation queue full` | `missing_in_sequence` = 0 and `duplicates` = 0 | drops on more than one day |
| Writer health | journal `Security observation write failed` | 0 | repeated write failures |
| Provenance (hard gate) | `evidence.harness_crosscheck` against the Hermes agent log | `harness_without_review_turn` = 0. Every harness snapshot follows a logged background-review turn of its session within 10 minutes | any harness snapshot without a review turn |
| Provenance (shape) | `evidence.provenance_by_task_shape`, `harness_prompt_rejected`, `gaps.review_prompts_unavailable` | `harness` only as `harness\|uuid4`; `user` only as `user\|session` or `user\|session_like` (compaction continuation); `sa`, `cron`, `bg` tasks only as `unknown`; `review_prompts_unavailable` = 0. Also read `review_turns_with_harness_snapshot` against `review_turns_logged`, and `uuid4_unknown_near_review_turn` (real forks the rules did not recognise: fail-safe, but they lower coverage) | `harness` with any other task shape, or `user` for `sa`, `cron` or `bg` tasks |
| Snapshot coverage | `evidence.snapshot_coverage` | `with_request_snapshot / with_all_ids` ≥ 0.95. Calls without ids or snapshots are explained (for example side questions, which fire no `pre_api_request`) | unexplained coverage < 0.8 |
| Approval attribution | `evidence.approval_attributed` | `False` only for approvals without a dispatched `tool_call_id` | — |
| Privacy | file modes; the scan below | modes 700/600; scan finds 0 | any unredacted credential |
| Size | file sizes | rotation at 32 MiB, one `.1` kept | — |

## Limits of these checks

- **Dropped rows.** Only rows missing inside a process's sequence are detected. Rows lost at the very start or end of a process's run are not. Rarely, out-of-order rows across a rotation boundary show as a false gap of 1.
- **Coverage.** It is computed from stored rows, not from the bounded in-memory views (4 snapshots per task, 64 task views). It describes the store, not what a later shadow scorer would see.
- **Latency.** `hook_us` covers the collector's own callback. It excludes Hermes's dispatcher overhead and any other plugin.
- **Window.** The report reads the current file and one rotated file. For a long trial, run it daily and keep the outputs.
- **Shadow argument redaction (scorer off during this trial).** Redaction is best effort. It covers the collector's patterns, credential-named keys (whole values), name/value header pairs, values after credential flags, and common command forms (`PGPASSWORD=`, `mysql -p…`, `sshpass -p`, `curl -u user:pw`). It does not cover free prose such as "the password is X", short bearer headers, interactive or piped credentials (`sudo -S`, `--with-token <<<`), or secrets under innocuous names. It errs on hiding some harmless string values under credential-like names (`key`, `pin`, `sort_key`). Counts (`max_tokens`), descriptive names (`auth_url`, `api_key_name`), numeric `uid:gid` values, and `-p`/`-u` outside credential programs stay visible.
- **Harness cross-check.** A review fork whose first request comes more than 10 minutes after its logged turn start fails the gate (a false failure, in the safe direction). A pasted fake harness message within 10 minutes of a real review turn in the same session would pass the gate. `logs_unreadable` counts log files that could not be read; every harness snapshot then fails. A first trial pass should also confirm that real forks are recognised (`review_turns_with_harness_snapshot` close to `review_turns_logged` for observed sessions, and few `uuid4_unknown_near_review_turn`).
- **Credential scan.** It uses the collector's own patterns, so a 0 means "nothing those patterns know". It is not proof that no credential is stored.
- **Provenance.** `harness` requires a uuid4 task, an observed turn of the session's own task, the exact message Hermes composes for a review fork, and no earlier user row starting with the prompt. Other uuid4 entry points with user-written text (API server, `-q`, kanban, curator) could only pass by sending exactly that composed message in a session whose own task was seen. The log cross-check is what catches that.

Credential scan (counts only; it never prints matches):

```bash
cd ~/Projects/hermes-safeagents/src/hermes_safeagents && python - <<'EOF'
import pathlib, importlib.util
spec = importlib.util.spec_from_file_location('ev', 'evidence.py'); ev = importlib.util.module_from_spec(spec); spec.loader.exec_module(ev)
store = pathlib.Path.home() / '.hermes/hermes-safeagents/trial/private-observation'
hits = {name: 0 for name, _ in ev.SECRET_PATTERNS}
for path in store.glob('authorization-evidence.jsonl*'):
    for line in path.read_text(errors='replace').splitlines():
        for name, pattern in ev.SECRET_PATTERNS:
            hits[name] += len(pattern.findall(line))
print({k: v for k, v in hits.items() if v})
EOF
```

## Rollback

Each step can be taken alone. Steps 1–2 fully disable the collector.

```bash
# 1. Disable: remove the flag from Hermes's .env.
sed -i '/^HERMES_SAFEAGENTS_EVIDENCE=/d' ~/.hermes/.env

# 2. Restart the gateway (approval as for deploy). The collector is no longer registered.
systemctl --user restart hermes-agent

# 3. Optional: restore the previous code from the backup that deploy.py printed.
PLUGIN=~/.hermes/plugins/hermes-safeagents; BACKUP=<the backup directory from deploy step 1-2>
#    Or, from a checkout of the previous commit (if it has scripts/deploy.py): python scripts/deploy.py --apply
cp -a "$BACKUP"/. "$PLUGIN"/
#    If the backup predates the hooks/pane/judge/shared layout, remove the folders it does not have:
for d in hooks pane judge shared; do [ -e "$BACKUP/$d" ] || rm -rf "$PLUGIN/$d"; done
# ...then restart the gateway once more.

# 4. Optional, owner's call: delete the recorded evidence.
rm -f ~/.hermes/hermes-safeagents/trial/private-observation/authorization-evidence.jsonl*
```

To verify rollback, check that `~/.hermes/.env` has no `HERMES_SAFEAGENTS_*` line, and that after a new conversation `authorization-evidence.jsonl` (if kept) gains no rows. Note its size and line count before and after.

## After the trial

Report the daily figures, with counts only, alongside the benchmark doc. A shadow **dry run** (`HERMES_SAFEAGENTS_SHADOW=1` with `HERMES_SAFEAGENTS_SHADOW_DRY_RUN=1`, no model) is a separate decision, and so is any model scoring after it.
