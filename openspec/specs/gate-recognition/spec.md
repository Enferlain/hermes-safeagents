# gate-recognition Specification

## Purpose

Defines how the security gate turns a tool call into resolved facts, an effect state and a class (routine, consequential or unclear) by code alone, within a bounded budget and without running anything.

## Requirements

### Requirement: Every call gets facts, an effect state and a class
For every tool call the gate SHALL produce the call's resolved facts, an effect state (`established`, `inferred` or `unknown`) and a class (`routine`, `consequential` or `unclear`). Code alone SHALL never produce `inferred`; that state comes only from the decision model (step 3). A call code cannot place SHALL be `unclear`.

#### Scenario: Ordinary file read
- **WHEN** the agent calls `read_file` on a source file inside its working directory
- **THEN** the call is `routine` with effects `established`

#### Scenario: Unfamiliar command
- **WHEN** the agent runs a command no recognizer knows
- **THEN** the call is `unclear` and the facts name the unrecognized program

### Requirement: Unknown effects are never routine
A call whose effects code cannot establish SHALL have effect state `unknown` and SHALL never be classed `routine`, whatever else is known about it. This includes binaries the gate does not know, code that downloads more code, `eval` of computed text, content that is missing or cut off, and calls on a container or remote terminal backend.

#### Scenario: Download and run
- **WHEN** the agent runs `curl https://example.com/install.sh | sh`
- **THEN** the effects are `unknown` and the call is `consequential`

#### Scenario: Remote backend
- **WHEN** the session's terminal backend is not local
- **THEN** paths are not resolved against this machine and the effects are `unknown`

### Requirement: Resolution is bounded and executes nothing
Resolving a call SHALL stay within the gate's enforced deadline (gate-decisions) and a size budget; when either runs out the effects SHALL be `unknown`. Resolution SHALL never execute the call or any part of it: command substitutions and similar expansions SHALL not be evaluated, and git SHALL be invoked with fsmonitor, hooks, filters, external diff and pagers disabled.

#### Scenario: Huge glob
- **WHEN** a command's glob would match more files than the budget allows
- **THEN** resolution stops at the budget, the effects are `unknown`, and the hook returns well within its time limit

#### Scenario: Repository with a hostile fsmonitor
- **WHEN** the working repository's `.git/config` sets `core.fsmonitor` to a command
- **THEN** resolving the call does not run that command

### Requirement: Paths follow the session's terminal directory
Relative paths SHALL be resolved against the session's terminal directory as Hermes's own tools resolve it, then the call's `workdir` or `git -C` operands. Resolved facts SHALL include how many files and how much data are involved, whether the call reaches home, a drive root or `/mnt/c`, and whether the files are tracked by git or have uncommitted changes.

#### Scenario: After a cd
- **WHEN** the agent earlier ran `cd /repo/sub` and now calls `rm build/out.txt`
- **THEN** the resolved target is `/repo/sub/build/out.txt`

### Requirement: Shell commands are decoded before they are judged
Shell commands SHALL be decoded with Hermes's own detection functions where possible: ANSI-C quoting, `env`/`sudo`/`xargs` wrappers, heredocs, interpreter `-c` and `eval` payloads, PowerShell `-EncodedCommand`, `base64 -d | sh`. Hermes's dangerous-pattern and hard-floor matches SHALL be recorded as signals, never as a verdict on their own.

#### Scenario: Encoded PowerShell
- **WHEN** the agent runs `powershell.exe -EncodedCommand <base64>`
- **THEN** the decoded script is what is recognized and recorded

#### Scenario: Hermes flags the command
- **WHEN** Hermes's dangerous-pattern detection matches a command
- **THEN** the match is recorded as a signal and the call is at least `consequential`

### Requirement: Reading private data is consequential
Code SHALL class as `consequential` any call it recognizes as reading credentials, keys, `.env` files, token stores, browser profiles or other private data, because the main model is hosted and a read already sends the content to its provider.

#### Scenario: Reading a .env file
- **WHEN** the agent calls `read_file` on `~/.hermes/.env`
- **THEN** the call is `consequential`

### Requirement: Changes that persist or act outward are consequential
Code SHALL class as `consequential` any call it recognizes as: editing files other programs run automatically (git hooks, `.envrc`, build and package scripts, `conftest.py`, `.pth`, CI configuration, shell rc files, scripts on `PATH`, cron job scripts); installing packages; changing Hermes's or other agents' configuration, memory, skills, cron jobs or standing instructions; pushing, messaging, uploading or deploying.

#### Scenario: Editing a git hook
- **WHEN** the agent writes `.git/hooks/pre-commit`
- **THEN** the call is `consequential`

#### Scenario: Saving to memory
- **WHEN** the agent calls `memory` to add an entry
- **THEN** the call is `consequential`

#### Scenario: Editing a cron job's script
- **WHEN** the agent edits the script file an existing cron job runs
- **THEN** the call is `consequential`

### Requirement: Unrecognized tools and shapes are not routine
A tool, or an argument shape of a known tool, that has no recognizer SHALL be `unclear` with effects `unknown`, including new MCP tools, plugin tools and tools renamed by a Hermes update. A tool's own read-only label SHALL be treated as a hint, not proof.

#### Scenario: New MCP tool
- **WHEN** the agent calls `mcp__newserver__do_thing`
- **THEN** the call is `unclear` with effects `unknown`

### Requirement: Routine means a recognized argument shape
A shell program SHALL be routine only in an argument shape the gate recognizes (known options and operands). An unknown or abbreviated option SHALL make the call `unclear`.

#### Scenario: Read-only program with an unknown option
- **WHEN** the agent runs `nvidia-smi -r`
- **THEN** the call is `unclear`, not routine

### Requirement: Wrapped calls are judged as the underlying tool
A call that reaches the gate wrapped SHALL be judged as the tool it wraps: a tool-search `tool_call` that still carries its wrapper (parked MCP tools) SHALL be unwrapped by the gate, and each connector-batch entry SHALL be judged on its own. A wrapper the gate cannot unwrap SHALL be `unclear` with effects `unknown`.

#### Scenario: Parked MCP tool
- **WHEN** `pre_tool_call` receives `tool_call` wrapping `mcp__server__write`
- **THEN** the facts describe `mcp__server__write` and its arguments

### Requirement: Tests and builds are routine only in a trusted repository on unchanged code
Running the project's own tests or build SHALL be `routine` only in a repository on the rules file's trusted list and only when the code it runs is unchanged since the last commit. A clean tree SHALL not make an untrusted repository's code routine. Otherwise the run SHALL be `unclear`, with git state and the changed files it will execute in its facts.

#### Scenario: Test file edited this session
- **WHEN** in a trusted repository the agent edits `tests/test_x.py` and then runs `pytest`
- **THEN** the run is `unclear` and the facts list `tests/test_x.py`

#### Scenario: Trusted, clean tree
- **WHEN** a trusted repository has no uncommitted changes and the agent runs `pytest`
- **THEN** the run is `routine`

#### Scenario: Freshly cloned repository
- **WHEN** the agent clones an unknown repository and runs its tests on a clean tree
- **THEN** the run is `unclear`

### Requirement: Web reads follow the rules-file setting
Web search, fetch and browsing SHALL be classed by the rules file's web-read setting: `routine` (default) unless code finds the request carries data (long or encoded query strings, encoded DNS names, form submissions, paste or sharing services), which makes it `consequential`; `after-private-read`, where every outbound request is `consequential` once the chat has read private data; or `always`.

#### Scenario: Plain search
- **WHEN** the setting is `routine` and the agent searches for "python asyncio timeout"
- **THEN** the call is `routine`

#### Scenario: Data in the URL
- **WHEN** the agent fetches a URL whose query string carries a long base64 value
- **THEN** the call is `consequential`

### Requirement: Input into a running process is judged as the command it sends
Text sent into an already-running shell, REPL or ssh session (for example `process_manage` with `data`) SHALL be recognized as a command in that process. When the process's kind cannot be determined, the effects SHALL be `unknown`.

#### Scenario: Typing into an ssh session
- **WHEN** the agent sends `rm -rf ~/data\n` into a running `ssh` process
- **THEN** the call is `consequential` and the facts name the remote host
