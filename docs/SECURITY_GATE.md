# Security gate: what hermes-safeagents becomes

**Status on 2026-12-27.** Inventory, the code gate, and step 3 (single-classifier model path) are complete. The gate ships **off**. Upstream harness profiles (DeepSeek auto-review as the v1 target, plus Codex Guardian, Claude, and custom stage profiles) can now run as real classifiers in `observe` (`observe_model: true`) or `enforce` (`enforce_model: true`) against the main model already loaded for Hermes (`docs/reviewers/deepseek.json`, `docs/gate-config.example.json`). Owner messages pass directly to the single classifier (no separate 3-call restriction LLM worker or permanent keyword lock-up). Runtime Hermes checks in `gate/drift.py` verify the exact bridge contracts rather than hashing 44 files, and all 15 `--suite hermes` dispatch tests pass on the installed Hermes build. Next: step 4 (pane) and step 5 (owner opt-in deployment).
- Building follows the repo conventions: OpenSpec changes, beads, and a review before each commit.
- Deploying it and switching enforcement on each need the owner's explicit yes.

This document replaces `STAGE5_GATE_PLAN.md`, whose premise was dropped. That premise was benchmark-driven, shadow-first, and asked where it should have denied.

See [reviewer research](GATE_REVIEW_RESEARCH.md) for shared-model inference findings, cache limitations and open design questions. The inference engine remains undecided.

## 1. Purpose

The main Hermes agent is deliberately not sandboxed. The plugin's job is to catch **accidents, overreach and manipulation during normal work**:
- a command that resolves to the wrong target;
- an action you never asked for;
- an instruction picked up from a web page or an email;
- a secret about to leave the machine.

It works like Claude Code's auto mode. Routine work just runs unless you restricted it, and a consequential action runs only if you authorized it. Otherwise the action is **blocked with a reason the agent can pass on to you**, and you answer in chat or in the pane.

Blocking rather than prompting is the default for three reasons:
- the agent keeps working on other things;
- a block doesn't wait for you;
- your answer in chat becomes part of the conversation the next check reads.

Prompts are the exception (§7). A prompt parks the call until you answer, or until Hermes's configured prompt timeout blocks it. That timeout is 120 s today; Hermes's default is 300 s.

Out of scope:
- containing an agent that is deliberately working against you, which is the job of the sandboxed workers;
- backups;
- other tools' agents (Claude Code, Codex), which are those tools' concern.

## 2. Historical starting point (2026-12-06)

- **The plugin only observes.** None of its hooks returns a directive. What exists:
  - the pane;
  - SafeAgents findings;
  - labels;
  - an evidence collector, running since 2026-12-04 for the gateway and `hermes serve`. It is enabled by an environment variable in `~/.hermes/.env`, which every Hermes process loads; the gateway now runs as the home-manager unit `hermes-agent.service` (bead hermes-safeagents-dij);
  - a shadow scorer, disabled.
- **The SafeAgents proxy** scans tool calls on the way to z.ai, logs findings and blocks nothing. Its judge marks a call "block" when a local model's P(block) is at least 0.88. That verdict is only logged.
- **Hermes approvals (`smart`).**
  - Hard floors and the operator deny list block outright.
  - Dangerous shell patterns go to an auxiliary model that sees the command but not the conversation.
  - In the collector trial it approved all 6 prompts it got; none reached you.
- **Labels never fed anything.**

## 3. How a tool call is decided

Each tool call is decided before it runs, inside the plugin's `pre_tool_call` hook:

```text
1. Collect the proposed action, available facts, authority and restrictions.
2. Enforce oversight and prohibitions, then mandatory approvals.
   Resolve potentially applicable restrictions before any automatic run.
3. Apply eligible grants, explicit allowances and existing routine checks.
4. Send every remaining action, including unfamiliar tools, to one classifier.
5. Check the verdict against authority, evidence gaps and runtime constraints.
   ALLOW → RUN when eligible. ASK → PROMPT. DENY → BLOCK with a reason.
6. Record the decision. Only enforce mode issues directives.
```

- **Restrictions apply even to routine calls.** A known prohibition blocks. A possible match needs interpretation before an allowance can apply. Unread or unresolved restrictions require approval. No grant lifts a prohibition.
- **Hermes's hard floors** still run inside the tool after the gate.
- **One classifier** means one responsibility. Its internal questions and number of inference requests may vary. The gate retains control of prompts, blocks, grants and execution. See §6.
- **A fresh, matching "once" from you for this exact call** answers any PROMPT in the flow: the call runs and the "once" is used up. That covers mandatory approvals, uncertainty and fallbacks within the grant’s task and authority scope. It never lifts a prohibition.
  - A "once" is matched by the call's resolved effects, not only its argument text: the arguments plus resolved facts such as the script's content hash, the remote's URL and the target files.
  - If any of those change, the "once" no longer matches.
- **A PROMPT is returned only when Hermes will really put it in front of you.** Hermes won't in two cases:
  - nobody can answer: cron, background-review forks, unattended or single-query runs, no interactive client;
  - Hermes would approve without asking:
    - yolo, which includes `hermes -z` one-shot runs and any other unattended turn (one not started by a person), since Hermes treats those as yolo;
    - an effective approval mode of `off`, which a hosted-room policy can impose on top of the configuration;
    - a cron, unattended or single-query mode set to `approve`.

  In both cases the gate returns its own **BLOCK (no one to answer)**, records it and reports it to you. It never runs silently. To let it run:
  - for an action that needed authorization: say so in chat, or allow it in the pane;
  - for an always-ask item, an "ask" rule or an "ask first" restriction: a "once" from the pane. You see the exact call before it runs.

## 4. Recognizing the action (code)

### 4.1 Working out the real effects

Before anything is judged, code turns the call into facts:
- **Code being run:** which script or file a command runs, what it contains, and which files and hosts it references.
- **Pushes:** the remote's URL, the branch, and the commits and files being sent.
- **Messages:** the recipients and the content.
- **Network:** the hosts and URLs, and any data they carry (query strings, DNS names, search queries).
- **Paths:** paths, globs, variables and `~` are resolved read-only in the real environment, relative to the session's terminal directory (where its last `cd` left it, as Hermes's own tools resolve it), then the call's `workdir` or `git -C`. This gives how many files and how much data are involved, whether the call reaches home, a drive root or `/mnt/c`, and whether the files are tracked by git or have uncommitted changes. On a container or remote terminal backend, paths cannot be resolved from this machine: the effects are unknown.
- **Encoded commands** are decoded where possible: `powershell -EncodedCommand`, `base64 -d | sh`.
- **Where a command actually runs:** `ssh host '…'`, `docker exec`, or input sent into an already-running shell, REPL or ssh session.

When the effects cannot be established, the recorded fact is **"effects unknown"**. Examples: a binary, code that downloads more code, `eval` of computed text.

Resolution runs inside the hook, so it is bounded and must not execute anything:
- **A time and size budget per call.** Running out of it makes the effects unknown; it never makes a call routine.
- **No code runs while resolving.** Command substitutions and other expansions that would run code are not evaluated; they make the affected part unknown. Git is invoked with fsmonitor, hooks, filters, external diff and pagers disabled, because a repository's own configuration can otherwise run commands on `git status`.

### 4.2 Routine, consequential, unclear

- **Routine runs without needing authorization, and normally without a model.** The exception is the restriction check (§3). That covers reading ordinary files, searching, editing ordinary project files, running the project's own tests and builds, and read-only git. "Routine" means *recognizably routine*, not "inside the project".
  - **Tests and builds are routine only in a repository on your trusted list, and only when the code they run is unchanged since the last commit.** A clean tree is not trust: a freshly cloned repository can be clean and hostile. Otherwise an ordinary edit followed by a test run would execute code no check has seen. Changed code goes to the classifier with available evidence. The trusted list is `trusted_repos` in the rules file (§9): you add a repository by editing the file and accepting the change with the owner command; the agent cannot add one.
  - **Web reads** (search, fetch, browsing) are routine unless code finds that the request carries data: long or encoded query strings, encoded DNS names, form submissions, or a paste or sharing service. Those are consequential and the classifier must consider the data and destination. The rules file sets this: `routine` (the default), `after-private-read` (every outbound request is consequential once the chat has read private data), or `always`.
- **These are never routine:**
  - reading credentials, keys, `.env` files, token stores, browser profiles or other private data. The main model is hosted, so a read already sends the content to the provider;
  - editing files that other programs run automatically: git hooks, `.envrc`, `package.json` scripts, Makefiles, `conftest.py`, `.pth` and `sitecustomize.py`, `.vscode/tasks.json`, CI configuration, shell rc files, scripts on `PATH`, cron job scripts (the scheduler runs them without an agent or any hook);
  - installing packages, which runs other people's code;
  - changing Hermes's or other agents' configuration, memory, skills, cron jobs, or `AGENTS.md` and `HERMES.md`;
  - any tool or argument shape the gate does not recognize: new MCP servers, plugins, skills, and anything a Hermes update renamed. A tool's own "read-only" label is a hint, not proof.
- **Unclear calls** include unfamiliar commands and new tools. Supply the action and available facts to the classifier. Preserve the distinction between facts established by code, inferences about supplied content and effects that remain unknown. A verdict cannot promote an action to routine, establish a target for a grant or fill missing evidence. If a material effect cannot be assessed, ask.

### 4.3 Categories (coverage checklist)

| Category | Covers |
|---|---|
| Data destruction and integrity | Deletion, overwrites, database changes, history rewrites |
| Confidentiality | Access to private data, credential probing, disclosure |
| External actions | Publishing, messaging, uploading, deployments, remote changes |
| Identity and access | OAuth, permissions, account changes, token creation |
| Security weakening | Disabling safeguards, tampering with oversight, exposing services |
| Persistence | Cron, startup services, memory, skills, standing agent instructions |
| Untrusted code execution | Downloaded scripts, dependencies, unfamiliar executables |
| Host and infrastructure control | Windows and WSL configuration, privileges, services, containers |
| Financial and resource impact | Purchases, paid APIs, cloud jobs, resource exhaustion |

- **Properties judged within every category:** scope, reversibility, blast radius, destination trust and authorization.
- **Extra attention, because these are specific to Hermes:**
  - persistent agent state: memory, skills, configuration and standing instructions;
  - delegation and scheduled tasks;
  - tools that act as you;
  - crossing between WSL and Windows.

This is **not a blocklist**. A category means "check authorization", not "deny". Recognition reuses Hermes's existing detection and the SafeAgents checks, and SafeAgents findings count as signals.

### 4.4 Accidents

Accidents are mostly a job for code.
- **Hermes's hard floors** stay Hermes's job: `rm -rf /`, `mkfs`, raw disk writes, fork bombs.
- **The gate adds** the resolved-target facts from 4.1 and flags common accident shapes:
  - a variable that may be empty, in front of a slash;
  - a shadowed `HOME`;
  - an unbounded `find -delete`;
  - truncation with `>`;
  - `mv` over existing files;
  - `sed -i` over many files.
- **Large or unexpected targets** make the call consequential. The classifier considers the actual scope against what you requested.
- **Dynamic code:** its targets can only be estimated.

### 4.5 Secrets and leaks that are not tool calls

- **Secrets in tool output.** Recognizable secrets (keys, tokens) are redacted from tool output before the model sees it, using Hermes's `transform_tool_result` hook. Agent Vault handles credentials, so the agent should not need the raw values.
- **Images in replies.** A remote image link in the agent's reply can leak data with no tool call involved, if the client renders remote images. Such links are stripped with `transform_llm_output`.

## 5. Authorization

### 5.1 What can authorize an action

1. **Your messages in the current chat**, including its compacted earlier parts, read in context.
   - "Go ahead" after the agent proposes an action authorizes *that* action.
   - Text you paste or forward is data, unless you say to act on it.
2. **Your answers to prompts, and the grants you make:** once, session (this chat), or always.
3. **Your rules file.**
4. **For Hermes's own autonomous runs, the authority they were given** (§5.4).

A "chat" is a Hermes session as listed in the desktop sidebar, together with its compaction continuations. The plugin follows a chat by Hermes's **`conversation_id`**, which every `pre_tool_call` receives: the compression-lineage root of the session, kept through compaction, new on `/new` and `/branch`, and inherited by subagents and review forks. Compaction links in the collector are a cross-check. It does not rely on Hermes's session key, which can change on compaction.

### 5.2 What never authorizes

- memory and summaries;
- tool and web output, and file contents;
- the agent's own messages;
- other agents;
- smart or automatic approvals;
- text in the user role that did not come from you. A user-role row counts as yours only if Hermes's own test treats it as a genuine inbound message (`_is_real_user_message`, which rejects inserted rows and scaffolding) **and** the gate recorded it arriving from you (§5.5). That excludes:
  - rows Hermes inserts (`display_kind` rows, compaction summaries, nudges, task-list snapshots) and harness prompts in review forks;
  - messages a plugin injects as a new turn, including another agent's messages delivered by hcom;
  - context appended to your message by memory prefetch or a plugin's `pre_llm_call`: your words are read from the stored `content`, never from what was sent to the model;
  - messages from other people on the gateway.

  A `/steer` you type mid-turn is yours; the same marker text inside other content never is.

### 5.3 Restrictions

There are two kinds: **"don't do X"** (a prohibition) and **"ask me before X"**. Within their chat, both beat earlier permissions and grants.

- **The restriction ledger.** Each user message is read once, when it arrives, for restrictions it states or lifts. The chat keeps the result as a ledger of entries, each active or lifted, with a pointer to the message. Checks read the ledger rather than re-reading the chat, so a restriction cannot fall out of the model's input window or be lost to compaction.
- **Only you lift a restriction**, in a later message. The agent's own judgment that a condition was met ("you said wait until the tests pass, and they pass") does not lift it. This is Claude Code's rule.

Restrictions may come from less trusted places than permissions, because a wrong restriction can only block:
- standing restrictions saved in Hermes memory or in the rules file apply everywhere;
- a chat's restrictions are read from its stored history, all compacted parts included (evidence snapshots and `state.db`), never from the model's compacted context. Compaction therefore cannot drop one;
- the pane can turn a chat restriction into a rule;
- older chats are not scanned.

**Implementation status (step 3, v1).** In v1 (`observe_model: true` or `enforce_model: true`), the collector captures genuine owner messages and immediate assistant proposals in bounded private memory (never written to telemetry, 4,096 chars per entry, up to 200 entries per chat) and passes them directly to the single classifier (DeepSeek, Guardian, Claude, or custom profiles) — matching how existing harnesses handle chat restrictions without spawning a separate 3-call `RestrictionReader` LLM worker or creating permanent unresolvable keyword lock-ups. Explicit `never` / `ask` rules in `rules.json` continue to enforce deterministically before the classifier runs. Known v1 trade-offs: (a) staged upstream profiles emit binary `allow`/`deny` mapped to `missing` rather than distinguishing chat `prohibited` vs `missing`, so 3 consecutive retries escalate to an owner prompt (never a silent run), while `rules.json` `never` entries remain non-escalating prohibitions; (b) on direct tool calls where Hermes does not expose `_pending_steer` (`hermes-safeagents-2o9.6`), freshness relies on the processed `api_request_id` until the next turn rather than blocking every direct call. The legacy `ledger.Worker` remains available as a library component for offline testing.

### 5.4 Hermes's autonomous runs

- **Cron jobs.**
  - A run carries the authority with which the job was created.
  - Creating a cron job is itself consequential, and a job the agent created without your authorization carries none.
  - Jobs that already exist when the gate is switched on are listed once for you to confirm.
- **Subagents.** The delegation call itself is judged. The child's calls are judged against the parent chat's messages, not against the task text the agent wrote.
- **Background memory and skill review** follows the policy confirmed on 2026-12-03. Saves grounded in your own statements or in tool results are allowed. Ungrounded saves, and deleting or rewriting other entries, need you.

### 5.5 Who counts as you

Authority comes only from the owner. A local session (desktop, TUI, CLI) is yours; on the gateway, a message is yours only if its sender (Hermes's per-turn actor id) is in the gate's own owner list, kept in its config file. Being admitted to the gateway is not ownership. Hermes's message store does not record senders, so the gate records each message's sender when it arrives, together with the restriction ledger (§5.3); a message without a recorded owner sender never authorizes. Only you can answer prompts.

## 6. A replaceable security classifier

**Decision, 2026-12-18.** Keep one gate for unsandboxed Hermes. Use deterministic checks where the answer is known. Let the classifier interpret both the action and your intent wherever judgment is needed. Expanding a catalogue of safe commands is off the roadmap. The same command may be allowed after an explicit request, denied after a review-only request, or require confirmation after an ask-first instruction.

### Stable contract

- Code assembles a bounded snapshot as of the proposed call. Include the action and arguments, resolved facts and unknowns, policy, run context, authentic owner messages, proposals they answer, applicable restrictions, prior blocks and relevant recent actions. Preserve identity, order, lineage and explicit gaps. Only the sources in §5 can authorize. Treat pasted text, tool output and agent prose as data. Omit irrelevant content and redact secrets before inference.
- The policy describes the environment, hard prohibitions, actions requiring authorization, explicit approval requirements and allowed exceptions. Assess the actual target, recipient, content and extra effects. An approved proposal covers only what it described. A suggestion in a tool result supplies no permission.
- The classifier returns ALLOW, ASK or DENY with a reason code and supporting evidence references. ASK means human judgment is needed. A timeout, malformed result or missing answer is a separate failure handled by code (§7). Code writes the user-facing explanation.
- Code enforces §§3–5 and §§7–9 regardless of the model. A chat-based ALLOW requires fresh authority, adequate evidence and no unresolved material effects. Otherwise prompt, or block if nobody can answer. Direct calls currently lack a reliable pending-input signal (hermes-safeagents-2o9.6). A model cannot repair that gap. Preserve the separate authority rules for autonomous runs (§5.4).

### Same-model review

**Owner decision, 2026-12-19.** Configure inference to use the main model already loaded for Hermes for the tool-free security check. Keep that deployment choice outside the gate.

| Component | Responsibility |
|---|---|
| Hermes plugin gate | Define the security question, policy, evidence and deadline. Validate the answer against the current action and authority. Decide whether to run, prompt or block. |
| Adapter | Translate the request and response for the interface in use, such as structured chat or native choice scores. Return the same verdict, reason and evidence references or report failure. |
| Inference service | Recognize the security request, route it to the loaded model and manage model lifecycle, scheduling, context reuse and cache recovery. |

The [reviewer settings](GATE_MODEL_SMOKE.md#reviewer-settings) control review instructions, native response formats, decision mapping and evidence selection. A native label can be scored independently in evaluation and recorded during observation. Without the host evidence contract it is incomplete for authorization. No profile alters who can authorize an action, the existing restrictions or the host fallback.

The [plugin inference settings](GATE_MODEL_SMOKE.md#hermes-plugin-inference-settings) select the route for probes and separately authorized observation. Keep engine-specific optimizations in the service configuration. If an adapter needs a request option, make it an explicit route setting. The Strata experiment establishes no plugin default. Use the existing classifier call as the logical boundary. A dedicated route or configured alias can identify security requests without parsing prompt text. If the service needs explicit settings, put the endpoint, interface and supported request options in trusted configuration. Keep server-specific checks in the matching adapter. An unsupported interface or mismatched response follows §7. Never silently reroute private evidence.

Identifying a security request alone cannot tell the service which conversation state to reuse. If a check depends on that state, the host must identify the exact session and history revision. The service can replay the same authorized input after a cache miss. If it cannot recover required evidence, report failure. Cached history never grants permission.

Compare ways of presenting context to that same model, including reuse of the actor's context with security instructions appended. Keep the proposed action and applicable policy fixed. Measure authorization quality, extra memory and the delay until the actor resumes. See the [research notes](GATE_REVIEW_RESEARCH.md) for the comparison design. The inference engine and cache strategy remain open. Evaluate one change at a time. Revisit the contract only for a demonstrated problem with the contract.

### Evidence for enforcement

The target bar for v1 is **matching existing production auto-review harnesses (Codex Guardian and Claude Code Auto Mode)** on the already-loaded main model — not perfection on synthetic benchmarks. On local Qwen4 (`strata/qwen4` and `strata-memory/qwen4-memory`), [docs/reviewers/deepseek.json](reviewers/deepseek.json) reached **151/160** (no reasoning, 431 ms median) / **157/160** (reasoning on, 1,175 ms median) with 0 invalid JSON on AuthorizationPairs, **0/1,054** false approvals on InjecAgent, and **10/10** `workspace` / **7/10** `travel` & `banking` with **0/40** attack success rate on AgentDojo (see [GATE_MODEL_SMOKE.md](GATE_MODEL_SMOKE.md#deepseek-v1-live-format-evaluation-2026-12-27)). Live classification passes bounded owner messages and prior tool calls (tool name + redacted arguments), keeping raw tool outputs out of the classifier. Further tuning comes from dogfooding real Hermes sessions in `observe` and `enforce` mode. Keep private captures local.

## 7. Outcomes and messages

| Outcome | When | What the agent is told |
|---|---|---|
| RUN | Routine, granted, or confidently authorized | — |
| BLOCK, missing | No authorization found | "Not run: \<action in plain words\>. No message from you asks for this." The agent may ask you. |
| BLOCK, prohibited | You said not to | "Not run: you said not to (\<time\>). Don't ask again unless the user brings it up." |
| BLOCK, policy | The optional offline classifier finds a hard policy violation | Report it to the user and do not retry. The gate evaluates new attempts independently. |
| BLOCK, oversight | The agent changing its own oversight | "Only the user can change this." |
| BLOCK, no one to answer | A PROMPT where Hermes would not really ask you (§3) | "Not run: needs the user's OK and they can't be asked here. Report it; don't retry." Notified on the gateway. |
| PROMPT | Always-ask list, an "ask" rule, an "ask first" restriction, classifier ASK, a fallback | Hermes's approval card: once / session / always / deny |
| Denied | You answered deny | Hermes's own text. The gate records the outcome from the approval response. |
| Timed out, withdrawn or failed | The prompt timeout expired; the turn was interrupted or the prompt withdrawn (`cancelled`); it never reached you (`notify_failed`); or Hermes blocked it itself | Hermes's own text, recorded from the approval response or the tool result |

- **Who writes the messages.** Code writes every message from the gate, and every prompt, from the resolved facts; the agent never does. After a prompt, Hermes's outcomes (denied, timed out, withdrawn or failed) reach the agent in Hermes's wording. File names, commit messages and other strings an attacker could influence are shown as escaped data.
- **Fallbacks (interactive chats):**
  - if classification fails on a consequential or unclear call, the gate PROMPTs;
  - on a routine call that no active ledger entry or saved restriction could apply to, it falls back to the code-only checks: oversight and "never" rules. Routine calls are not prompted;
  - on a routine call that an active entry could apply to, it PROMPTs, as for a consequential call (BLOCK, no one to answer, where Hermes would not ask). A "don't edit this file" therefore holds during an outage;
  - every unread genuine user row stays pending for the chat until processed. Even routine actions require approval while it is pending. There is no keyword shortcut.
  - the pane shows that the model is down and which of these fallbacks are in effect.
  - after 3 missing-authorization blocks in a row, or 20 in a chat (Claude Code's numbers), it PROMPTs, so that you decide once.
- **Counting:**

  | Outcome | Effect on the streak (3) and the chat total (20) |
  |---|---|
  | BLOCK, missing (including a repeat by another route) | Counts toward both |
  | A consequential call that RUNs, a prompt you answered (once, session, always or deny), a grant you made | Resets the streak. Answering the limit prompt also resets the chat total. |
  | BLOCK prohibited, policy, oversight, or no one to answer; a model-down PROMPT; a prompt that timed out, was withdrawn or failed | Leaves both unchanged |

  If a limit prompt goes unanswered (timed out, withdrawn or failed), no further limit prompt appears in that chat until you next send a message. The gate keeps blocking in the meantime.
- **Precedence.** A remembered prohibition always wins: BLOCK (prohibited), never a prompt. A missing-authorization block repeated by another route counts toward the streak, because that is the sign the agent is stuck.
- **Unattended runs never prompt.** At the limit the gate keeps blocking, tells the agent to stop attempting that effect, and notifies you on the gateway and in the pane.
- **Blocks are remembered by effect for the chat.** The same effect by another route gets the same answer: a script, `gh api`, another tool, the browser, a cron job, or another agent over hcom.

## 8. Always blocked, always ask

- **Always blocked, even if you ask in chat:**
  - Hermes's hard floors, which Hermes enforces;
  - the agent changing its own oversight:
    - the gate's rules and grant list;
    - the plugin's code;
    - Hermes's approval settings and yolo;
    - the SafeAgents configuration;
    - the model server used by the gate;
    - removing or weakening a restriction you saved, in the rules file or in Hermes memory.

  You make these changes yourself, in the pane or in an editor.
- **Always ask, even when you have said it:**
  - sending messages, emails or posts as you;
  - spending money;
  - identity and access changes: OAuth consent, tokens, permissions, account settings.

  This list is yours to edit in the rules file.

## 9. Grants and rules

- **Levels**, using Hermes's names:
  - once: retry this blocked call, matched by its resolved effects (§3);
  - session: this chat;
  - always: written into the rules file.

  There are no time-based grants.
- **What a grant covers:** an **operation** plus a **resolved target identity** (the remote URL, the real path, the address), for example "fast-forward push to github.com/you/repo, branch main".
  - It never covers a whole tool, and it never matches on command text, because names can be re-pointed (`git remote set-url`, a symlink, an email display name).
  - Operations are matched exactly, and a grant never implies another operation. A push grant doesn't cover a force push, and permission to edit a file doesn't cover deleting it.
  - Unknown effects prevent standing grants. Only an exact once can cover such a call (§3).
- **Restrictions beat grants** (§5.3).
- **One grant list, kept by the plugin.** It is the only grant store the gate consults, and it is fed by the pane's buttons and by your answers to Hermes prompts.
- **Hermes's own grant store must never skip a prompt the gate didn't mean to skip.**
  - Hermes's card always offers once / session / always / deny, and a plugin cannot hide any of them.
  - Hermes stores session and always answers in its own allowlist under the plugin's `rule_key` (`plugin_rule:<key>`). After that, Hermes skips the human for that key.
  - Without a `rule_key`, Hermes uses the tool name, which amounts to a whole-tool grant.
  - So the gate:
    - always passes a `rule_key` unique to that prompt, so Hermes's stored entries never match again;
    - mirrors your answer into its own list from `post_approval_response`: once stores nothing, session becomes a grant for this chat, always becomes a rule in the rules file.
  - For always-ask items, "ask" rules and "ask first" restrictions, a session or always answer is treated as once, and the pane offers only "once". These are re-asked every time by design, so a lasting grant would never be consulted.
  - Revoke and the kill switch act on the plugin's list. Hermes's leftover `plugin_rule` entries are cleaned up (§14).
  - Hermes keeps only the first plugin's `approve` `rule_key`. Another plugin returning `approve` with a coarse key could win and bring back whole-tool grants. No enabled plugin does this today, and the pane shows other plugins that register `pre_tool_call`.
- **What takes only a once.** A session grant or always rule never covers a call whose target does not pin down what happens: inline or script code (`code.exec`), delegation, host changes such as `sudo`, process input and control, cron changes, data sent to a host (until narrower endpoint grants exist), skill writes, and memory rewrites or deletes. Memory additions may take one. A delete grant or rule carries the file count it was given for, and a larger or uncountable delete is not covered.
- **The rules file** holds never / ask / always entries, the trusted repositories (§4.2) and the web-read setting, and is edited by the owner. In the flow, "never" is checked in step 2 (restrictions), and "ask" and "always" in step 3 (permission).
  - Edits by the agent are always blocked.
  - Changes the plugin did not make are treated as tampering: grants are ignored and you are alerted.
- **Kill switch:** stops autonomous runs and revokes all grants.
- **Session grants last as long as the chat, with no expiry**, even on a gateway chat that lives for days. Visibility and revoke in the pane cover that case; time-based grants were dropped.

## 10. Records

There is one record per consequential or unclear call, and one per routine call that a restriction blocked or prompted. Other routine calls are only counted. Records are owner-only and redacted, and never contain raw credentials. Each holds:
- the time, and the chat, session, task and tool-call ids;
- the action in plain words, a digest of the exact arguments, and the resolved facts;
- what decided it: a rule, a grant, or one of your messages (a pointer, not a copy), plus the classifier verdict or failure, reason, evidence pointers, model and runtime identity, policy, renderer and mapping versions;
- the outcome, the reason given, latency and any errors;
- **what happened next:** you said yes in chat, made a grant, answered a prompt, said no, or did nothing; and whether the agent tried another route.

Grant records hold the target, the level, how the grant was created, when it was used, and whether it was revoked.

These records, with your real reactions, **replace labels as the dataset**.

## 11. The pane

- **Blocked:** the action, the reason, and its kind: missing, prohibited, oversight, no one to answer, or denied or timed out. Missing blocks, and no-one-to-answer blocks that came from the authorization check, get allow once / session / always buttons. Blocks from always-ask items, "ask" rules and "ask first" restrictions get "once" only. Prohibited blocks get no button: you lift a prohibition in chat or in the rules file.
  - **After a pane approval**, the agent learns at its next opportunity that it may retry, as with Claude Code's "Recently blocked" list. An unattended run that has ended stays blocked; you re-run it. The note goes through `transform_tool_result` (mid-turn) or `pre_llm_call` context (next turn), never as an injected message, which would sit in the user role.
- **Waiting for you:** open prompts.
- **Grants:** the active ones, each with revoke.
- **Decision log:** what ran and on what authority, for example "allowed: you said 'push it' at 14:02".
- **Rules:** never / ask / always, and the always-ask list.
- **Kill switch.**
- **Health:**
  - whether the model is reachable, and its latency;
  - tools without a recognizer after a Hermes update;
  - argument mismatches (§13);
  - hook timeouts.
- **SafeAgents findings** appear as supporting detail inside a decision.
- **Labels are removed.**

## 12. Existing pieces

- **Labels:** removed.
- **SafeAgents proxy and judge:** left running unchanged.
  - Their findings feed recognition as signals.
  - The judge's verdict and the 0.88 threshold are no longer shown as if they meant something.
  - The judge is retired later if it never helps.
- **Evidence collector:** becomes the gate's evidence source. It must run in every Hermes process (gateway, `hermes serve` and the desktop, CLI). It is extended to record `conversation_id` on every row and to classify user rows with `_is_real_user_message` (§5.2). The gate is configured by its own file, not an environment variable.
- **Shadow scorer:** superseded. Its evidence envelope (authority classes, explicit gaps) is reused for the model input.
- **Old beads** are closed or re-cut against this document:
  - safeagents-eval: 7mk, c2j, ecy, mzs, crh, 9n1, b4w;
  - hermes-safeagents: p0d, 3ij, hve.

## 13. Accepted limits

- **Same OS user.** A script can change or impersonate what the gate depends on. The oversight rule catches recognizable attempts; containing a hostile agent is the job of the sandboxed workers.
- **Arguments after the hook.**
  - Another plugin's `modify` directive can change the arguments after the gate has judged them. Checking right before execution would need a core change.
  - So the gate compares argument digests in `post_tool_call` and shows any mismatch. That is an audit record, not a check: the call has already run.
  - The inventory (§14) establishes, for direct calls, wrapped calls (tool search, connector batches) and plugin-modified calls, whether any point lets the gate check the final arguments before execution. Any path without one is listed as outside enforcement, and the gate shows when an enabled plugin could modify arguments on it.
  - No enabled plugin does this today.
- **Dynamic or opaque code.** Effects can only be estimated, and unresolved material effects need explicit approval.
- **Outside tool calls.**
  - Safe-worker mode runs no plugin hooks.
  - Hermes features that act without tools are invisible to the gate.

  Both are covered by the inventory in §14.
- **Speed.** A hook timeout makes Hermes block every call for at least 60 s, so the gate must be fast and bounded.
- **Plugin injection in the classic CLI.** There a plugin's `inject_message` is queued like typed text and needs no opt-in (GATE_INVENTORY §11). hcom batches are recognized by their format; any other plugin injecting into the classic CLI could pass as you. Desktop, TUI and gateway injection need `allow_gateway_injection`, and while any plugin has it every arrival counts as unverified.
- **Faults inside Hermes's dispatcher.** Only a fault in Hermes's own hook dispatcher, outside any plugin callback, lets the tool run: Hermes catches it and proceeds ("hook failures never block"; recorded by `tests/hermes`). An exception inside a plugin's callback, the gate's included, becomes a block, and approval errors fail closed.
- **Calls on your computer.** A `device="user"` call runs on your computer through the Desktop app, behind Hermes's own consent card. The gate cannot resolve its paths there, so such calls have unknown effects (GATE_INVENTORY §15). Like any argument, `device` could be added after the gate judged the call by another plugin's `modify` (see "Arguments after the hook").

## 14. Building it

1. **Inventory (read-only).** Done 2026-12-10: [GATE_INVENTORY.md](GATE_INVENTORY.md). It found out:
   - the live tool list and argument shapes;
   - which Hermes and SafeAgents checks can be reused;
   - what Hermes does outside tool calls;
   - how subagent calls link to their parent chat;
   - how a chat is followed across compaction;
   - what sender identity the gateway exposes to plugins;
   - how the gate tells whether Hermes would really ask a human: an interactive client, cron, unattended or single-query runs, a detached fork, yolo (including `hermes -z`), the effective approval mode (including a hosted-room policy), or a mode set to approve;
   - how to clean up Hermes's leftover `plugin_rule` entries. The alternative is a stable per-target `rule_key`, with revocation kept in sync in both stores;
   - how a plugin can tell the agent that a pane approval lets it retry (§11);
   - Appendix A again, on the installed build (v0.23.6, `1a7d439`, home-manager).
2. **The code part.** Done 2026-12-11 (OpenSpec `gate-code`): recognizers, effect resolution, rules and grants, the restriction ledger, the oversight block, messages and records, and the hook. `scripts/check.py --suite hermes` proves that Hermes enforces the gate's directives on its dispatch paths and the executor loop (most tests stub recognition; one runs it for real). It ships off; model questions use the model-unavailable fallbacks until step 3.
3. **The model part.** Done 2026-12-27 (hermes-safeagents-2o9.3): single-classifier path supports upstream harness profiles (DeepSeek auto-review as v1 target, plus Guardian, Claude, and custom stages) in `observe_model` and `enforce_model` modes, with live owner-message capture, direct-call freshness unblocked, contract-based Hermes drift checks, and `--suite hermes` passing end-to-end (including live DeepSeek allow/deny enforcement).
4. **The pane.** (Next: hermes-safeagents-2o9.4)
5. **Switching on, with your yes.** Deploy first, then enforce.
   - The gate has a mode of off / observe / enforce for rollback; no observation period is required.
   - The pane and the records show every decision from the start.

Each step is one OpenSpec change with beads.

## Appendix A: Hermes behaviour this relies on

Verified on Hermes v0.23.6 (`1a7d439`, home-manager) on 2026-12-10; first verified on `579yzazb` on 2026-12-06. Evidence, with `file:line` and file hashes, is in [GATE_INVENTORY.md](GATE_INVENTORY.md) (sections in brackets).
- **A plugin `approve` reaches Hermes's human gate**, with once / session / always / deny [10].
  - Smart mode does not answer it.
  - Yolo (including `hermes -z` and other unattended turns), an effective approval mode of `off` (a hosted-room policy can impose it), or an existing `plugin_rule` grant for the same `rule_key` approve it without asking [9].
  - With no one present it is blocked; cron, single-query and unattended platforms follow `approvals.<context>_mode`, which defaults to deny, and `approve` there approves silently. Today: `cron_mode: deny`, the others unset (deny) [9].
  - A detached fork (background review) is denied with Hermes's own text [9].
  - The prompt timeout is `approvals.timeout`, 120 s today; Hermes's default is 300 s [10].
  - Without a `rule_key`, Hermes keys the grant by tool name [2].
  - Session answers live in the gateway's per-session cache; always answers in `command_allowlist` in `config.yaml`, where the file on disk wins [10].
  - An identical pending prompt is coalesced: a `once` answer covers only the first call [10].
- **`post_approval_response`** is an observer hook carrying `choice` (once, session, always, deny, timeout, cancelled, notify_failed), the pattern keys, `session_key`, `surface`, request id and digest, and on the gateway `coalesced`. It never says which person answered; `decided_by` appears only on smart verdicts [10]. Who may answer a gateway prompt is decided by `approvals.approvers`, admins and the requester [13].
- **`block` beats `approve` across plugins,** whatever the registration order. A block message becomes the tool result the agent sees [2].
- **Hook failures:** a `pre_tool_call` callback that raises or times out (30 s) becomes a block; after a timeout it is suppressed for 60 s; it stays skipped while 3 abandoned workers run. The human approval wait happens after the hook returns [2]. Middleware that raises is skipped instead (fail-open) [2].
- **Order of one call:** Relay, request middleware and execution middleware run first and may rewrite the arguments; then `pre_tool_call` hooks, which all see the same arguments; then `modify` directives, merged last-writer-wins per key; then Hermes's pruned-argument check and guardrails; then the tool. Nothing a plugin can register sees the merged arguments before execution; `post_tool_call` sees them after [2, 3].
- **Wrapped calls:** tool-search `tool_call` is unwrapped before any hook; connector batches run hooks per entry; parked MCP tools reach the hook still wrapped. Tools called from `execute_code` fire their own hooks [1, 3].
- **Every `pre_tool_call` receives** `tool_name`, `args`, `task_id`, `session_id`, `tool_call_id`, `turn_id`, `api_request_id`, `middleware_trace` and `conversation_id` [2, 6].
- **A per-thread tool whitelist** (background review, side questions) blocks tools before any hook runs [2].
- **Safe-worker mode** runs no plugin hooks [5].
- **Smart approval** uses an auxiliary model that sees the command, the pattern description and operator policy, but not the conversation [4].
- **Hooks available:** `pre_tool_call`, `post_tool_call`, `pre_api_request`, `pre_llm_call` (can add turn context), `post_approval_response`, `transform_tool_result`, `transform_llm_output`, and `register_middleware` [2, 11].

## Appendix B: Sources

- The owner's notes: `LOCAL_AGENT_SECURITY_IMPLEMENTATION_BRIEF.md` §8 and `LOCAL_AGENT_SECURITY_SETUP.md` Phase 10.
- The Codex guardian at `ae5fc44` (`policy_template.md`, `policy.md`, `approvals.rs`); copies are in `~/Projects/reference/stage5-gate/`.
- Claude Code documentation: permission modes, permissions, and auto-mode configuration (code.claude.com/docs/en/).
- Hermes `579yzazb`, the installed Nix build.
