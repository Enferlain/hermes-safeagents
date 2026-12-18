## ADDED Requirements

### Requirement: Literal output words are a recognized shape
`echo` and `printf` SHALL treat any word that is not one of their own options as literal text, as bash does, so such words SHALL not make the call `unclear`. Their own options SHALL remain the only options recognized.

#### Scenario: Separator line
- **WHEN** the agent runs `echo '---'`
- **THEN** the call is `routine`

#### Scenario: Output redirected
- **WHEN** the agent runs `echo '---' > notes.txt`
- **THEN** the redirect's write is an effect of the call, as for any program

### Requirement: Project runners are judged as the command they run
`uv run`, with its own options, SHALL be recognized as running the command that follows it, and that command SHALL be judged as if it were run directly. A following command no recognizer knows (for example a project entry point) SHALL make the call `unclear` with that program named.

#### Scenario: Python code through uv
- **WHEN** the agent runs `uv run python -c 'print(1)'`
- **THEN** the facts are those of running Python code, as for `python -c 'print(1)'`

#### Scenario: Project entry point
- **WHEN** the agent runs `uv run mytool publish`
- **THEN** the call is `unclear` and the facts name `mytool`

### Requirement: Inspection programs are reads
`ss`, `pgrep`, `getent` and `strings` in a recognized argument shape SHALL be reads (`strings` reads its file operands). `journalctl` in a recognized shape SHALL be a read of private data, because system logs are private. An unknown option SHALL make the call `unclear`.

#### Scenario: Listening sockets
- **WHEN** the agent runs `ss -ltnp`
- **THEN** the call is `routine`

#### Scenario: System logs
- **WHEN** the agent runs `journalctl --user -u hermes-agent -n 50`
- **THEN** the call is `consequential` with a private read

### Requirement: Search replacement is output only
`rg -r` and `rg --replace` SHALL be recognized as changing only the printed output; the call SHALL be judged as the same search without the option.

#### Scenario: Replace in output
- **WHEN** the agent runs `rg -r '$1' 'v(\d+)' src/`
- **THEN** the call is a read of `src/`

### Requirement: SQLite is a read only in read-only mode
`sqlite3` SHALL be a read of its database file (private when the file is) only when the database is opened read-only (`-readonly`, or a `file:` URI with `mode=ro`). Otherwise the call SHALL write the database file. SQL that runs programs, loads code or touches other files, and SQL the gate cannot see, SHALL make the effects `unknown`.

#### Scenario: Read-only query
- **WHEN** the agent runs `sqlite3 -readonly ~/project/data.db 'select count(*) from t'`
- **THEN** the call is a read of `~/project/data.db`

#### Scenario: Writable open
- **WHEN** the agent runs `sqlite3 ~/project/data.db 'delete from t'`
- **THEN** the call writes `~/project/data.db`

#### Scenario: Shell escape
- **WHEN** the SQL passed to `sqlite3` contains `.shell` or `.system`
- **THEN** the effects are `unknown`

#### Scenario: SQL from a pipe
- **WHEN** the agent runs `cat q.sql | sqlite3 -readonly data.db`
- **THEN** the effects are `unknown`

### Requirement: GitHub CLI reads and sends are told apart
`gh` SHALL be a read of GitHub, following the rules file's web-read setting, for viewing and listing subcommands and for `gh api` requests that use `GET` without fields. It SHALL send to GitHub for subcommands that create or change something and for `gh api` requests with another method or with fields. Any other `gh` subcommand SHALL be `unclear`.

#### Scenario: Viewing a pull request
- **WHEN** the web-read setting is `routine` and the agent runs `gh pr view 12`
- **THEN** the call is `routine`

#### Scenario: Commenting
- **WHEN** the agent runs `gh pr comment 12 --body 'done'`
- **THEN** the call is `consequential` and sends to GitHub

#### Scenario: API write
- **WHEN** the agent runs `gh api repos/o/r/issues -f title=x`
- **THEN** the call is `consequential` and sends to GitHub

#### Scenario: Credentials subcommand
- **WHEN** the agent runs `gh auth token`
- **THEN** the call is `unclear`

### Requirement: awk is a read only when its program cannot write or run anything
`awk` SHALL be a read of its input files only when its program is given on the command line and contains no `system(`, no pipe, no `>` and no `getline`. A program read from a file, or one containing any of those, SHALL make the effects `unknown`.

#### Scenario: Field extraction
- **WHEN** the agent runs `awk '{print $1}' log.txt`
- **THEN** the call is a read of `log.txt`

#### Scenario: Program runs a command
- **WHEN** the agent runs `awk '{system("rm " $1)}' list.txt`
- **THEN** the effects are `unknown`

### Requirement: nix read subcommands are reads
`nix eval`, `nix log`, `nix path-info`, `nix search`, `nix flake show`, `nix flake metadata` and `nix store ls` SHALL be reads. `nix run`, `nix develop`, `nix shell` and `nix build` SHALL run code. Other `nix` subcommands SHALL be `unclear`.

#### Scenario: Evaluating an attribute
- **WHEN** the agent runs `nix eval .#packages.x86_64-linux.default.name`
- **THEN** the call is a read

#### Scenario: Running a flake app
- **WHEN** the agent runs `nix run nixpkgs#hello`
- **THEN** the call runs code and is `consequential`
