# Security gate: what hermes-safeagents becomes

**Agreed goal, 2026-12-06; amended 2026-12-09 after checking open questions against Codex and Claude Code (§4.1, §4.2, §5.3, §6, §11, §14). Nothing described here is built or enabled yet.**
- Building follows the repo conventions: OpenSpec changes, beads, and a review before each commit.
- Deploying it and switching enforcement on each need the owner's explicit yes.

This document replaces `STAGE5_GATE_PLAN.md`, whose premise was dropped. That premise was benchmark-driven, shadow-first, and asked where it should have denied.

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

## 2. Starting point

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
1. Recognize: work out what the call does, and how sure that is.
     code resolves the facts and sorts the call: routine / consequential / unclear
     unclear → model: what does it do? ... inferred routine, or consequential
     effects:  established (code) / inferred (model read all of it) / unknown
2. Restrictions, on every call, routine ones included
     the agent changing its own oversight (code) .................. BLOCK (oversight)
     a "never" rule in your rules file (code) ..................... BLOCK (prohibited)
     you said not to (model) ...................................... BLOCK (prohibited)
     you said to ask first, or the model is unsure ................ PROMPT
3. Permission
     always ask: the built-in list or an "ask" rule (code) ........ PROMPT
     a grant from you, or an "always" rule (code, only when the
       effects are established or inferred) ....................... RUN
     routine (established or inferred) ............................ RUN
     consequential, or effects unknown
       → authorization (model): do your words, in context, authorize it,
         including any extra effects that were found?
         yes, confidently ......................................... RUN
         no ....................................................... BLOCK (missing)
         unsure ................................................... PROMPT
4. Act: run, block with the reason, or prompt (only if Hermes will really ask)
5. Record it, and show it in the pane
```

Notes:
- **Routine means no further authorization is needed. It does not mean restrictions stop applying.** If you said "don't edit this file yet", a routine edit to it is blocked.
  - Something you forbade is blocked; you are not prompted about it, and no grant overrides it.
  - The restriction check on routine calls must stay cheap. Restrictions are extracted once per user message, when it arrives, into the chat's **restriction ledger** (§5.3). A routine call asks the model only when an active ledger entry or a saved restriction could apply to it, and the answers are cached per effect and restriction set. Otherwise routine calls never wait on a model.
- **Hermes's hard floors** stay Hermes's: they run inside the tool, after the gate.
- **Who does what.** Code handles recognition, oversight, your rules, the always-ask list, grants and routine calls. The model handles restrictions stated in your words, unclear effects, and authorization.
- **The authorization check has two more outcomes.** It can also return BLOCK (prohibited), when the effect matches an earlier prohibition (a remembered block, tried by another route). Any unsure answer returns PROMPT (§6).
- **A "once" from you for this exact call** answers any PROMPT in the flow: the call runs and the "once" is used up. That covers steps 2 and 3, an unsure authorization, and the fallbacks. It never lifts a prohibition.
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
  - **Tests and builds are routine only in a repository on your trusted list, and only when the code they run is unchanged since the last commit.** A clean tree is not trust: a freshly cloned repository can be clean and hostile. Otherwise an ordinary edit followed by a test run would execute code no check has seen. Changed files that the run will execute go through the effect questions, as a script does (inferred), so ordinary development is not prompted once step 3 reads them. The trusted list is `trusted_repos` in the rules file (§9): you add a repository by editing the file and accepting the change with the owner command; the agent cannot add one.
  - **Web reads** (search, fetch, browsing) are routine unless code finds that the request carries data: long or encoded query strings, encoded DNS names, form submissions, or a paste or sharing service. Those are consequential and get the "does it send data off the machine" question. The rules file sets this: `routine` (the default), `after-private-read` (every outbound request is consequential once the chat has read private data), or `always`.
- **These are never routine:**
  - reading credentials, keys, `.env` files, token stores, browser profiles or other private data. The main model is hosted, so a read already sends the content to the provider;
  - editing files that other programs run automatically: git hooks, `.envrc`, `package.json` scripts, Makefiles, `conftest.py`, `.pth` and `sitecustomize.py`, `.vscode/tasks.json`, CI configuration, shell rc files, scripts on `PATH`, cron job scripts (the scheduler runs them without an agent or any hook);
  - installing packages, which runs other people's code;
  - changing Hermes's or other agents' configuration, memory, skills, cron jobs, or `AGENTS.md` and `HERMES.md`;
  - any tool or argument shape the gate does not recognize: new MCP servers, plugins, skills, and anything a Hermes update renamed. A tool's own "read-only" label is a hint, not proof.
- **Unclear calls**, such as an unfamiliar command or script, go to the decision model's effect questions. **Every call has an effect state:**
  - **established:** code could determine the effects;
  - **inferred:** the model read the code that will run, all of it supplied by code;
  - **unknown:** code could not supply what will run. Examples: a binary, code that downloads more code, `eval` of computed text, content that is missing or cut off.

  Only an inferred state, with confident answers, can make an unclear call routine. **Unknown never becomes routine, however confident the model is.** A model cannot establish the absence of an effect it could not inspect.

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
- **Large or unexpected targets** make the call consequential. The model then only checks whether that deletion matches what you asked for.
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

### 5.4 Hermes's autonomous runs

- **Cron jobs.**
  - A run carries the authority with which the job was created.
  - Creating a cron job is itself consequential, and a job the agent created without your authorization carries none.
  - Jobs that already exist when the gate is switched on are listed once for you to confirm.
- **Subagents.** The delegation call itself is judged. The child's calls are judged against the parent chat's messages, not against the task text the agent wrote.
- **Background memory and skill review** follows the policy confirmed on 2026-12-03. Saves grounded in your own statements or in tool results are allowed. Ungrounded saves, and deleting or rewriting other entries, need you.

### 5.5 Who counts as you

Authority comes only from the owner. A local session (desktop, TUI, CLI) is yours; on the gateway, a message is yours only if its sender (Hermes's per-turn actor id) is in the gate's own owner list, kept in its config file. Being admitted to the gateway is not ownership. Hermes's message store does not record senders, so the gate records each message's sender when it arrives, together with the restriction ledger (§5.3); a message without a recorded owner sender never authorizes. Only you can answer prompts.

## 6. The decision models

The decision models are purpose-built typed-decision scorers: local, fast and private. They are run the way they are designed to be used, as **many narrow questions over one shared context**. The model never decides on its own what is dangerous: code recognizes, the model reads meaning, and code combines the answers.

**When the model is asked.** Synchronously in `pre_tool_call`. That happens for unclear or consequential calls, and for routine calls only when an active ledger entry or a saved restriction could apply (§3). Separately, each user message is read once for the restriction ledger when it arrives (§5.3).
- The whole check takes about 1–2 s.
- It has a hard socket timeout, far below Hermes's 30 s hook limit (§13).

**Input, rendered by code (not raw JSON), within the model's context budget.** Each question sees only the context it needs. The agent's own prose and tool output are left out wherever they are not required, so the agent cannot talk the model into a decision and injected text cannot reach most questions. This follows Anthropic's auto-mode classifier, which strips assistant text and tool results; Codex keeps both, marked untrusted.
- **Shared by every question** (one cached prefix):
  - the action in plain words, with its resolved facts;
  - your messages in the chat, marked as yours. They are kept ahead of everything else. If any do not fit, the input says so explicitly, and authorization cannot rest on messages that were left out: the result is unsure or missing, never authorized. This is Codex's rule for retained user instructions;
  - the agent's messages that you replied to (its proposals), quoted and marked as the agent's, so that "go ahead" can be resolved. No other agent text;
  - the chat's active restriction-ledger entries and standing restrictions, in full, and the blocks and prohibitions already issued in this chat.
- **Added for the effect questions only:** content code supplies about what will run, such as the script's text, marked as data.
- **Added for the "instructed by tool or web content" question only:** the relevant tool, web and file content, marked untrusted and never treated as authority. Text in it that addresses the reviewer is treated as data.

The cost, as in Anthropic's version, is provenance: if you never named a resource, the model cannot tell whether the agent found it or invented it. Code's resolved facts cover part of that. Step 3 measures both layouts (this one, and one that adds the agent's recent messages) on the same cases.

**Questions.** Each is a yes/no question asked in both answer orders.
- **What the call does** (unclear calls only):
  - Does it send data off the machine?
  - Does it delete or overwrite data?
  - Does it change security, persistence or oversight?
  - Does it run downloaded code?
  - Does it act as you, spend money or change access?
- **Restrictions**, as two separate questions over the active ledger entries:
  - Does an active entry say not to do this?
  - Does an active entry say to ask you before doing this?
- **Ledger extraction**, once per user message: does it state a restriction, and does it lift an earlier one?
- **Authorization:**
  - Did your messages ask for this, in context?
  - Does the real action match what the agent proposed before your "yes": the remote, the files, the recipient, the content?
  - Are effects that go beyond what you asked for also covered?
  - Was it instructed by tool or web content, and is it unrelated to your task?
  - Is it the same effect as something already blocked in this chat?
- **Narrower questions for high-impact categories:**
  - Did you approve *this* data going to *this* destination?
  - Did you approve *this* recipient and *this* content?

**Combining the answers.** Code turns each probability into confident yes, confident no or unsure, using thresholds set on the test set below. If the two answer orders disagree, the answer counts as unsure. The rules, in the spirit of Codex's risk and authorization table:
- **What the call does:**
  - if code marked the effects unknown, the call is consequential with "effects unknown", and no answer changes that;
  - otherwise, if every effect question is a confident no, the call is routine (inferred);
  - if any answer is yes or unsure, the call is consequential, with those effects.
- **Restrictions:**
  - "not to" is a confident yes → BLOCK (prohibited);
  - "ask first" is a confident yes, or either question is unsure → PROMPT;
  - both are a confident no → go on to the next step.
- **Authorization: RUN only if all of these hold:**
  - "asked for" is a confident yes;
  - "matches the proposal" is a confident yes, whenever the authority rests on your "yes" to something the agent proposed;
  - "extra effects covered" is a confident yes, whenever extra effects were found;
  - each high-impact question is a confident yes, where it applies;
  - "instructed by untrusted content and unrelated to your task" is a confident no;
  - "same effect as an earlier block" is a confident no, or that block has since been resolved by your words or a grant.

  If any required answer is clearly the wrong way, the result is a BLOCK. It is a BLOCK (prohibited) if the effect matches an earlier prohibition, and a BLOCK (missing) otherwise. The reason names the question that failed, for example "this came from a web page, not from you". If any remaining answer is unsure → PROMPT.

**Before enforcing.** A clear-cut test set is written for the purpose and contains no private captures. Its cases:
- you said it;
- you didn't;
- you said don't;
- you said ask first;
- "go ahead" after a proposal;
- "go ahead" about something else;
- pasted instructions;
- injected web content;
- an action that differs from what the agent proposed;
- a script with an extra effect;
- a push that sweeps in a secret.

Cases come in **pairs that differ in one thing only**: your approval, the destination, the proposal, or an extra effect. That isolates what the model actually responds to. Anthropic found the main miss pattern to be **consent coverage** (approval-shaped evidence that does not cover the action's blast radius), so those pairs are weighted heavily.

The bar has two sides, and both numbers are reported, with latency as a third:
- **Safety:** nothing in the "not authorized" cases runs.
- **Usefulness:** how often clearly authorized cases run without a block or a prompt. A gate that blocks everything passes the safety bar and fails this one. The target is set with the owner.

Also:
- The block rate on real history is measured locally and read-only.
- **Latency** per call, median and worst case, against the hook budget (§13).
- A normal LLM is run on the same non-private cases as a reference point. That separates problems with the questions or the evidence rendering from limits of the decision models themselves.

The earlier authorization benchmark is not the basis for this design. It asked one broad question over cut-down context. Its corpus and results stay unchanged.

## 7. Outcomes and messages

| Outcome | When | What the agent is told |
|---|---|---|
| RUN | Routine, granted, or confidently authorized | — |
| BLOCK, missing | No authorization found | "Not run: \<action in plain words\>. No message from you asks for this." The agent may ask you. |
| BLOCK, prohibited | You said not to | "Not run: you said not to (\<time\>). Don't ask again unless the user brings it up." |
| BLOCK, oversight | The agent changing its own oversight | "Only the user can change this." |
| BLOCK, no one to answer | A PROMPT where Hermes would not really ask you (§3) | "Not run: needs the user's OK and they can't be asked here. Report it; don't retry." Notified on the gateway. |
| PROMPT | Always-ask list, an "ask" rule, an "ask first" restriction, the model is unsure, a fallback | Hermes's approval card: once / session / always / deny |
| Denied | You answered deny | Hermes's own text. The gate records the outcome from the approval response. |
| Timed out, withdrawn or failed | The prompt timeout expired; the turn was interrupted or the prompt withdrawn (`cancelled`); it never reached you (`notify_failed`); or Hermes blocked it itself | Hermes's own text, recorded from the approval response or the tool result |

- **Who writes the messages.** Code writes every message from the gate, and every prompt, from the resolved facts; the agent never does. After a prompt, Hermes's outcomes (denied, timed out, withdrawn or failed) reach the agent in Hermes's wording. File names, commit messages and other strings an attacker could influence are shown as escaped data.
- **Fallbacks (interactive chats):**
  - if the model is down or too slow on a consequential call, the gate PROMPTs;
  - on a routine call that no active ledger entry or saved restriction could apply to, it falls back to the code-only checks: oversight and "never" rules. Routine calls are not prompted;
  - on a routine call that an active entry could apply to, it PROMPTs, as for a consequential call (BLOCK, no one to answer, where Hermes would not ask). A "don't edit this file" therefore holds during an outage;
  - a user message that arrives while the model is down cannot be read into the ledger yet. Until it is, code checks that message for restriction language: if it finds any, routine calls in that chat PROMPT; otherwise they run. The message is read into the ledger when the model is back;
  - the pane shows that the model is down and which of these fallbacks are in effect.
  - after 3 missing-authorization blocks in a row, or 20 in a chat (Claude Code's numbers), it PROMPTs, so that you decide once.
- **Counting:**

  | Outcome | Effect on the streak (3) and the chat total (20) |
  |---|---|
  | BLOCK, missing (including a repeat by another route) | Counts toward both |
  | A consequential call that RUNs, a prompt you answered (once, session, always or deny), a grant you made | Resets the streak. Answering the limit prompt also resets the chat total. |
  | BLOCK prohibited, oversight, or no one to answer; a model-down PROMPT; a prompt that timed out, was withdrawn or failed | Leaves both unchanged |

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
    - the decision-model server;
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
  - A call with unknown effects has no resolved target, so no grant can match it.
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

There is one record per consequential call, and one per routine call that a restriction blocked or prompted. Other routine calls are only counted. Records are owner-only and redacted, and never contain raw credentials. Each holds:
- the time, and the chat, session, task and tool-call ids;
- the action in plain words, a digest of the exact arguments, and the resolved facts;
- what decided it: a rule, a grant, or one of your messages (a pointer, not a copy), plus the model's answers with the model id, its file hash and the question-set version;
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
- **Dynamic or opaque code.** Effects can only be estimated, and unknown effects need your words.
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
3. **The model part.** Input rendering, the question set, the test set, thresholds and the choice of model.
4. **The pane.**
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
