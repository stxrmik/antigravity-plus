<div align="center">

<img src="antigravity-plus/assets/logo.svg" width="112" alt="Antigravity Plus">

# Antigravity Plus

**Claude Code's working discipline — for Google Antigravity agents**

Memory across conversations · a guard against dangerous commands · several agents on one project ·<br>
every edit checked · an agent that finishes the job

[![tests](https://github.com/stxrmik/antigravity-plus/actions/workflows/tests.yml/badge.svg)](https://github.com/stxrmik/antigravity-plus/actions/workflows/tests.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
![macOS | Linux | Windows](https://img.shields.io/badge/macOS%20%7C%20Linux%20%7C%20Windows-supported-2ea44f)
![Python 3.8+](https://img.shields.io/badge/python-3.8%2B-3776AB?logo=python&logoColor=white)
![Google Antigravity 2.x](https://img.shields.io/badge/Google%20Antigravity-2.x-4285F4?logo=google&logoColor=white)

[Русский](README.md) · **English**

</div>

---

One plugin: 37 commands, 7 subagents, 6 hooks, a 22-tool bundled MCP server and working rules — plus a two-way bridge with
Claude Code (Claude Code ↔ Antigravity). One command installs it — whole, or the modules you pick at install time;
on Antigravity's plugin page it is turned on and off as a whole. Python standard library only, no dependencies.

## Why

| Without it | With Antigravity Plus |
|---|---|
| "Don't push anything" gets buried under hundreds of steps and context compaction | Your messages come back before each step, and the guard won't let the agent break the ban |
| Every conversation starts from scratch | Memory about you and the project (shared with Claude Code), `/handoff` and "continue" |
| `rm -rf ~`, `git reset --hard`, `cat .env` go through without a question | The guard stops what can't be undone and keeps secrets out of the conversation |
| Two agents on one project overwrite each other's edits | No writing over a version of a file the agent hasn't seen: it re-reads and redoes the edit itself |
| The agent starts a subagent and waits, doing nothing | Independent parts go to subagents in one step while the agent does its own part |
| The same command fails in the sandbox again and again, the context keeps growing, the agent loops on one error | Such commands are remembered per project, the context is kept in check, after three failures in a row the agent changes its approach |
| The agent gives in: "You're absolutely right!" to any objection, and your guess becomes the diagnosis | An objection and a guess get checked first; agreement without a look sends the agent back to check |
| The agent stops halfway, or "verifies" with a command that just prints "ok" | The Stop hook sends it back to finish `task.md`, run the tests and look at the UI |
| A syntax error surfaces three steps later | Every edit is checked right away: Python, JS, Swift, shell, JSON, YAML… |
| "Do you want me to…?" for every small step | The agent creates the git repository and `AGENTS.md` itself; one "yes" grants full access |
| Claude Code spends its own limit on routine work while the Antigravity quota sits idle | Claude Code hands bulky routine work to an Antigravity agent itself, picks the model and checks the result |
| With git the agent only looks at `git diff`, pages through a big diff in slices and leaves a conflicted rebase behind | The repository's state in one command, conflicts, history and GitHub step by step; no rebase half done, no conflict markers left |

## Install

You need **Google Antigravity** — the 2.x app and/or the Antigravity CLI `agy` (verified on Desktop 2.35.2 and CLI 1.5.18), **Python 3.8+** and **git**. `/ui-check` also needs Chrome, Chromium, Edge or
Brave. `/mobile` needs Xcode (the iOS simulator, macOS only) and/or the Android SDK (the emulator); `/ci` uses `gh`
(GitHub) or `glab` (GitLab) — nothing else.

**macOS and Linux**

```bash
git clone https://github.com/stxrmik/antigravity-plus.git
cd antigravity-plus
./install.sh
```

**Windows** (PowerShell or cmd)

```powershell
git clone https://github.com/stxrmik/antigravity-plus.git
cd antigravity-plus
.\install.cmd
```

Restart Antigravity after the first install. The installer checks that Antigravity loaded the plugin and that the
hooks work; `/doctor` does the same inside Antigravity.

When Claude Code is on the computer (a `~/.claude` folder), the installer also adds its skill `antigravity` to
`~/.claude/skills/antigravity`; new Claude Code sessions pick it up. Don't want it: `./install.sh --no-claude`.

### Modules

On the first install in a terminal the installer (`install.py` + `installer_ui.py`) opens an interactive screen with a
smooth gradient (truecolor in Terminal.app on macOS 26 and the Windows console), borders, an **Environment** block
(whether Antigravity Desktop and its version, Antigravity CLI and its version,
and Claude Code were found), a module selection menu navigated with arrow keys and Space with a description pane (what
the module gives, how much of the agent's context it takes and what this computer lacks for it), and a summary box. If the interactive UI fails, it falls back to line-by-line mode automatically; in an agent's terminal
(`TERM=dumb`, CI, etc.) it always runs line-by-line without a menu. Language is picked in order: `--lang` → saved
choice → OS UI language (macOS, Windows) → environment locale → English (Russian → Russian, everything else → English).

In interactive mode (and after `--update`), the installer checks the Chrome extension for the `browser` module itself:
if not connected, it asks, opens `chrome://extensions`, copies the folder path to the clipboard, and waits for a
connection (Enter to skip); if an older version is connected, it restarts the browser hub on the new code and waits for
the extension to update itself (0.34+; an older one needs one press of Reload). When Antigravity CLI is
installed, it also asks whether to allow plugin tools in Antigravity CLI background tasks (default: yes) and separately
the browser (default: no).
What you don't choose isn't installed: its commands, subagents, rules and side panel never reach Antigravity or its
context, and the hook features of that module stay silent. The choice is saved, and updates ask nothing.

| Module | What it gives | Context | Needs |
|---|---|---|---|
| Core | the guard (`overwrite` auto-fixes, AST SSH checks), project context, instructions after compaction & Orchestrator handoffs, zero-token `user_markdown` banners, rules, bundled MCP (22 tools: `lsp_*`, `ci_*`, `deps_audit`, `ui_check`, `mobile_*`, `browser_*`, `memory_search`, `git_state`, `quota`), `/init`, `/remember`, `/settings`, `/doctor`, `/hooks`, `/update` | ≈5,400 | required |
| Quality | every edit checked, the agent doesn't stop halfway, Orchestrator plan checks, `/review`, `/security-review`, `/simplify`, `/deps`, `/diff-cover`, `/perf`, 4 subagents | ≈1,050 | — |
| Facts and honest answers | the report is held to what happened (`perf` claims included); an objection means checking | ≈1,500 | — |
| Memory | auto-memory (shared with Claude Code), `/memory`, `/handoff`, recent conversations | ≈1,500 | — |
| Parallel work | subagents `explorer`, `researcher`, `worker`, native Swarm, `/parallel` | ≈1,350 | — |
| Speed, context and quota | the sandbox (auto-`BypassSandbox` via `overwrite`), context budget, loops of errors, plan-limit hints | hints only | — |
| Git and GitHub | `/git`, `/commit`, `/pr`, `/pr-comments`, `/fix-issue`, `/ci`, `/release`, `/git-init` | ≈1,500 | git; gh for GitHub |
| Code navigation (LSP) | `/lsp`: definitions, every use, callers, types, type errors after an edit | ≈600 | a language server: pyright, sourcekit-lsp, kotlin-lsp… |
| Deploy, DB and env | `/deploy`, `/db` (safe schema/`EXPLAIN` & migration checks), `/env` (`.env` parity & 2 s Docker probe) | ≈350 | — |
| Web UI checks | `/ui-check` | ≈150 | Chrome, Chromium, Edge or Brave |
| Browser over the LAN | `/browser`: drive real Chrome on this computer or another LAN device (`browser_*`) | ≈200 | Chrome, Chromium, Edge or Brave |
| Mobile apps | `/mobile` | ≈250 | Xcode and/or the Android SDK |
| Token usage, Control Center and reports | `/usage`, Control Center 2.0 sidecar, `/context`, `/insights`, `/standup`, `/export`, `/schedule-task` | ≈550 | — |
| Claude Code ↔ Antigravity bridge | the `antigravity` skill for Claude Code and `/claude` in Antigravity | ≈50 | Claude Code |

"Context" is roughly how many tokens the module adds to every request of the agent (command descriptions and
always-on rules). Full descriptions: `./install.sh --list`.

```bash
./install.sh --choose                  # pick the modules again (menu)
./install.sh --plain                   # line-by-line output without color, borders or menu
./install.sh --demo                    # run the full flow on synthetic data without changing the system
./install.sh --lang en                 # set installer language (ru|en)
./install.sh --without mobile,deploy   # the current choice minus these
./install.sh --modules core,git,memory # exactly these modules (core is always in)
./install.sh --all                     # every module
```

A module left out only because a tool was missing (Xcode, a browser, Claude Code) is added by the next update once the
tool is there; a module you switched off stays off. Agents' terminals (Antigravity, Claude Code) never get the menu:
they install the saved choice.

- **Update:** `/update` in an Antigravity chat, or `./install.sh --update` in the clone's folder (Windows:
  `.\install.cmd --update`). Once a day the plugin checks for a new release itself, and the agent mentions one once
  at the start of a conversation. More in «🔄 Updates» below.
- **Uninstall:** `./install.sh --uninstall` (Windows: `.\install.cmd --uninstall`, asks for confirmation). Memory and
  settings stay; `--uninstall --purge` removes them too. Claude Code's memory in `~/.claude` is never touched.

## Features

### 🧠 Memory and continuing work
- The agent remembers what matters about you and the project — how you like to work, corrections, decisions,
  servers, links — and sees it in every new conversation. It says so with a `💾` line.
- **It works out on its own when and what to save.** You corrected it ("I told you…"), said "always / never" or
  "from now on", told it about yourself or the project — a hint with the exact folder and format arrives before its
  next step. And at the end of work on servers and deploys, after a run of failing commands it finally got past, or
  after a long stretch of work, the agent looks back once: what of this will a future conversation need that the
  code doesn't show? It decides what to keep; when nothing qualifies, it just finishes.
- **It applies what was saved.** With every new request the agent gets the memories that request is about, with
  their text — e.g. "deploy the panel" → "after a deploy, check the panel with curl over ssh". Matching is by words,
  and Russian loanwords meet their English stems ("задеплой" finds `./deploy/…`).
- No secret lands in memory: the guard refuses a memory with a token or a key, and the agent writes where the secret
  is kept instead. A memory written outside the memory folder (weak models shorten the long path to
  `<project>/memory/`) is refused too, with the exact path. A "💾 saved" line without a written file doesn't pass
  either.
- Project memory lives in the same folder as **Claude Code**'s auto-memory: what one learns, the other knows.
- `/handoff` saves where a conversation stands: goal, done, left, restrictions. In a new conversation, "continue"
  picks up from there — even from a Claude Code session that ran out of quota.
- At the start of a conversation the agent sees the git context, the project's rules and the three latest
  conversations.

### 🛡️ Safety
- **The guard** stops what can't be undone: `rm -rf` on broad paths, `git reset --hard`, force-push, `DROP TABLE`,
  `curl | sh`, `sudo`, `terraform destroy`… On Windows: `Remove-Item -Recurse -Force C:\`, `iwr … | iex`, `format`,
  autostart through the registry and Task Scheduler.
- **Bans from the conversation hold**: after "don't push anything", push, deploys and uploads wait for your "yes".
- **Secrets stay out of the conversation**: `cat .env`, private keys, `env`, `Get-Content .env` don't run — the
  agent gets a safe way instead. A token in a file git would commit gets a warning.
- **The agent can't widen its own permissions**: Antigravity's permission settings, MCP servers, secret protection
  and the plugin itself change only with your confirmation, even with full access.

### 🤝 Several agents on one project
- An agent can't write over a version of a file it hasn't seen — one another agent, Claude Code or you changed.
  The guard refuses and says who changed it; the agent re-reads and redoes its edit.
- Before each step the agent sees who else is working on the project and on which files, and can coordinate.
- `/commit` takes only the agent's own files, and `/deploy` holds a lock so two agents never deploy at once.

### ⚡ Parallel work
- The agent decides on its own what to hand to subagents: a broad code search to `explorer`, docs and APIs to
  `researcher`, a separate part of the implementation in its own files to `worker`, tests and review. It launches
  them in one step and starts its own part right away.
- While subagents and long commands run in the background, the agent neither idles nor polls them: before each step
  it sees who is busy with what and keeps working. Results arrive by themselves, and the Stop hook won't let it end
  a turn with "Waiting…" while work is left.
- A `task.md` plan with three or more items is the cue to sort out what can run in parallel; three rounds of web
  search in a row are the cue to hand the research to `researcher`. The agent re-checks a `worker`'s report before
  building on it.
- `/parallel` does the same on request, with brief templates; for four or more similar pieces the agent uses
  Antigravity's built-in `run_workflow`, and for long multi-role work that needs back-and-forth on a board or a
  continuous verifier it uses native **Swarm** (`swarm` + `swarm_wait`, isolated `workspace:"share"` copies, landing
  work before `kill`).

### 🔌 Bundled MCP server (`antigravity-plus_tools`)
- The plugin runs its own stdio MCP server (`mcp/server.py`) with **22 typed tools** so even lighter models never break
  shell quoting on paths with spaces: `lsp_def`, `lsp_refs`, `lsp_calls`, `lsp_hover`, `lsp_impl`, `lsp_type`,
  `lsp_symbols`, `lsp_find`, `lsp_check`, `lsp_rename` (preview by default), `ci_status`, `ci_failure_logs`,
  `deps_audit`, `ui_check`, `mobile_ui`, `mobile_act`, `memory_search`, `git_state`, `quota`.
- Calls run against the same underlying scripts (and warm LSP daemon) without shell-line composition.

### 🔀 Claude Code hands tasks to Antigravity
- Claude Code gets a skill, `antigravity`. Claude Code decides itself what to hand over: light, simple tasks (a small
  function with its test, a rename, a lint fix, docs, a lookup across files) as well as bulky work with a lot of
  reading, editing and re-running but few decisions — edits across many files, tests, a build → error → fix loop,
  porting code, translations, digging through a large codebase or logs, long commands. It keeps design decisions,
  subtle bugs, one-step edits in a file it already has open, commits, pushes and deploys for itself.
- It checks the limits before handing work over: its own (the Claude desktop app's `get_usage`, `/usage` in a
  terminal) and Antigravity's (`delegate.py budget`: the weekly and 5-hour window of each quota group and the pace of
  spending). Its own limit running low → it hands over more, light tasks included; Antigravity's quota tight → only
  bulky work on the cheapest model; used up → it does the work itself until the reset.
- The model is a tier or an exact id: `fast` — Gemini 4 Hydrogen (Low) for light tasks and lookups, `standard` —
  Gemini 4 Hydrogen (Medium), then Neon (Low), Hydrogen (High) and Neon (Medium) for most work, `strong` — Gemini 4 Neon
  (Medium), then Hydrogen (High), Neon (High), Hydrogen (XHigh) and Orchestrator (Neon), for the hardest part or a
  retry, `ultra` — Gemini 4 Carbon (High), then Orchestrator (Carbon) and Carbon (Medium), for complex, specific tasks
  (recommended effort High; don't lower `--timeout`, default 1800 s), `claude` — Claude Sonnet 5.5 (High) in Antigravity, on its
  separate Claude quota. Within a tier the limits left decide: used-up models are skipped, a "tight" quota group
  (under 15% left, or spent faster than the week goes by) comes last, and a quota that would reset unused soon comes
  first. The output says why this model.
- Why these: two hidden-test benchmarks — 2026-11-20 (2.33.0: 5 tasks, 48 runs on 16 models) and 2026-11-24 (2.35.0:
  2 tasks — a DAG scheduler and a 4-bug parser/offset/quota fix — 20 runs, about $10.50 at API prices in total). Times
  and costs match the plugin's records of those runs; the pass rates come only from that benchmark's own report (its
  folder is gone). By that report every active Hydrogen and Neon run passed both tasks 100%: Hydrogen (Low) 24 / 36 s
  ($0.12–$0.15), Hydrogen (Medium) 53 / 72 s ($0.17–$0.30), **Neon (Low) 70 / 75 s ($0.30–$0.31)** — 2× faster than
  Hydrogen (High) at about the same cost, so it joined `standard`; Hydrogen (High) and Neon (Medium) took ~2.1–2.7 min,
  Hydrogen (XHigh) 3.4–7.7 min, Neon (High) 4.6–5.6 min, Orchestrator (Neon) 5.5 min on task A (`3` Neon + `4`
  Hydrogen calls). Carbon (High) and Orchestrator (Carbon) took 11–26 min on 2026-11-20, and on 2026-11-24 every one of
  their runs hit the benchmark's 9-minute cap, so don't lower `--timeout`. High as the default effort belongs only to
  the configurable Orchestrator (App 2.35.0: the default Orchestrator/Executor models in Settings > Models start at
  High; you pick the Planner/Executor pair there). Antigravity books every call at its API price (per token Hydrogen
  counts 1, Neon 2, Carbon ~4); its Claude group costs ~2.5% of its week per dollar, ~60× the Gemini quota per task.
- So Carbon keeps its own tier after `strong`, `ultra`, for complex and specific tasks. Paid Google AI Pro gets Neon
  and Orchestrator (Neon) since 2.34 according to the changelog; it doesn't mention Carbon for AI Pro. Every model in no
  tier (now `Neon (XHigh)`, `Carbon (Low)`, `Claude Opus 5.5 (Low)`, `Argon`, `Orchestrator (Argon)`, `Gemini 3.8 Flash`,
  `GPT-OSS 120B`) is listed by `delegate.py models` as «Experimental» with a word on when each fits, and taken by exact
  id (`--model orchestrator` is Orchestrator (Carbon), `--model "orchestrator neon"` Orchestrator (Neon); reports split
  planner vs executor calls). The list comes from Antigravity itself, with its own tags («New», «Leaving …»): a model
  it removes or adds leaves or joins the list by itself. Tiers are «family + effort» rules in measured order: the bridge finds a
  renamed model by itself, and an unknown `--model` is an error with the nearest matches (Antigravity used to take flash silently). API prices: Neon $3 / $15 per
  1M tokens, Hydrogen $1.5 / $7.5, Carbon $2 / $10 until 2026-11-30 and $4 / $20 from 2026-12-01. `delegate.py models`
  shows each model's speed in your recent conversations.
- The Antigravity agent works in the same folder, its conversation shows up in Antigravity ("Claude Code: …"), and
  Claude Code does its own part meanwhile. At the end Claude Code gets a short report: the agent's words, the files it
  changed (+/− lines), an honest summary of its commands with exit codes (`rg` → "no matches"), and the cost — model calls,
  tokens, share of the weekly limit. The report isn't lost if the agent writes something after it (`result --all|--turn N|--out FILE`).
  On Windows, subprocesses no longer open console windows.
- **They talk while they work.** When a wrong guess would cost a redo, the Antigravity agent asks Claude Code
  (`ask`); what Claude Code should know — the tests were red before it started, the task touches a file outside its
  scope — it tells (`tell`). Claude Code hears it at once, not at the end: with the Monitor tool (`delegate.py watch`)
  each question, message, approval wait and the task's end arrive as notifications while it does its own part;
  without Monitor a background wait returns with exit code 4 as soon as the agent asks. Claude Code answers with
  `reply` — the answer lands in the same Antigravity conversation between the agent's steps, and wakes an agent that
  ended its turn to wait. The same `reply` lets Claude Code steer it any time: «also cover X», «leave Y alone».
- Claude Code checks the result itself (the diff, its own test run) and can send a follow-up into the same
  conversation — the agent goes on with its context. The report includes their talk.
- **Errors on Antigravity's side don't stop the work.** Antigravity sometimes ends a turn with an error («Stopped by
  an error»: an API stream that broke off with `unexpected EOF`, even on the first model call). The task then goes on
  by itself with a short «go on», up to 2 times (`run --retries N`, `delegate.py settings --retries N`). A background
  supervisor does this even when nothing waits for the task. The report quotes the error instead of an empty «no
  final message». Quota, permission and unknown-model errors aren't retried, and the report says why.
- **A CLI turn that ends waiting isn't done.** When the agent starts a process around `run_command` (`start`,
  `Start-Process`, `nohup … &`) and ends its turn with «Waiting for …» and no ✅/⚠️/⛔, nothing wakes it; an older agy
  also ended a turn while its command still ran. The bridge wakes such an agent with one more turn (from the same
  `--retries`); with none left the report says «ended its turn waiting» instead of ✅.
- Commands the agent sent to the background show up in the report: how long each has run, its last line of output,
  its log file and its processes (PIDs). So you can see what a `background` task waits for, and what to say about a
  command that hangs.
- The report lists the images the agent actually opened, with their sizes, and the ones it couldn't open. That is
  the check that it really saw the frame sheet or the screenshot.
- **A task queue.** With `--max-parallel N` (or once: `delegate.py settings --max-parallel N`) at most N tasks run at
  once. The others wait in a queue (id `q-…`, first in `list`) and start by themselves when a slot frees up. A task
  holds a slot while its conversation or its background work runs.
- **One watch, no duplicates.** `delegate.py watch --follow` in Monitor follows every task of the session, later ones
  included. Events are numbered (#1, #2 … per task), and none arrives twice, even with several watches running: a
  newer one takes a task over from an older one. Several Claude Code agents side by side each give their own
  `--owner <name>` (`run` and `watch`), and a shared `watch` leaves the others' tasks alone. Before Monitor's 30-minute limit the watch ends with exit code 0 and
  a hint to start it again.
- **The price before the start.** `delegate.py estimate --model <tier>` shows what a task costs on each tier, from
  your own past tasks: the share of the weekly quota (median and 9 in 10), API dollars, minutes, and how many such
  tasks the rest of the week pays for. `run --dry-run` does the same for one brief without starting anything.
  `budget` says whether the quota lasts until the reset: what the week has spent per day so far, and how much a day
  lasts.
- **Series.** Work that comes in pieces, each going on from the last, runs in one conversation: `run --series NAME …`,
  then `next NAME "…"`. The next piece goes into the same conversation once the previous one is over, with its
  context and cache. A new conversation reads Antigravity's whole prompt uncached, about 40k tokens on its first call
  as measured. `--template FILE` puts shared templates before the brief, once in a series. When the context is nearly
  full, or with `--fresh`, the next piece starts a new conversation that gets the templates and the last report.
- `delegate.py wake` starts Antigravity and waits until it is ready, up to 3 minutes after a reboot. `run` waits the
  same way, so the first task isn't lost.
- The agent may not commit, push or deploy; it asks Claude Code, not you. When the guard asks for a confirmation,
  Claude Code doesn't approve it itself; it tells you that a decision waits for you in Antigravity.
- The saving: the agent's reading, editing and test runs come out of the Antigravity quota; Claude Code spends tokens
  only on the brief and the report.

### 🌿 Git and GitHub
- `/git` — a playbook and a state snapshot: `git_state.py status` shows in one command the branch, ahead/behind, a
  rebase or merge in progress, conflicts, changes, the stash and this branch's PR (`--github`) — and the exact next
  commands. The agent takes it on its own for any git work beyond a quick look.
- Branches and syncing (a rejected push means fetch, rebase, push again — not `--force`), conflicts step by step
  (`git_state.py conflicts`: blocks, lines, which side is «ours» in a rebase), history — who changed what, when and why
  (`git log -S`, `blame`, `bisect run`), safe undo, stash and worktrees.
- GitHub through `gh`: issues, PRs, unresolved review threads (`git_state.py review`), releases, the API. Whatever others
  see — comments, reviews, merges, releases — only on your request.
- Nobody answers in Antigravity's terminal: `GIT_EDITOR=false`, and keyboard prompts wait forever. The guard refuses
  what would hang (`git add -p`, `gh pr create` without a title, `gh pr merge` without a method, `gh auth login`) and
  gives the form that works — e.g. `GIT_EDITOR=true git rebase --continue`.
- The agent can't end its turn with a rebase or merge half done or conflict markers in files; unfinished git work from
  before shows up at the start of a conversation, and it isn't touched without you.

### 🧭 Code navigation (LSP)
- **The agent asks the language server instead of searching text.** Antigravity's agents have no code navigation of
  their own — only `rg` in the terminal, which can't tell a call from a comment, a string or a symbol with the same
  name. `/lsp` asks the project's real language server: where a symbol is defined, every place it is used (and the
  function each one is in), who calls a function — several levels up — and what it calls, its type and signature, a
  big file's outline, a symbol by name, implementations, type errors, and a rename across all files (previewed first).
- **The same servers Claude Code uses.** pyright for Python, sourcekit-lsp for Swift (an Xcode app needs
  xcode-build-server and a `buildServer.json`), kotlin-lsp for Kotlin (rooted at the folder with
  `settings.gradle.kts`), plus typescript-language-server, gopls, rust-analyzer, clangd, jdtls and more: the plugin
  finds them and picks the project root itself. What's missing, `/lsp servers` tells you how to install — whether to
  is your call.
- **Honest about gaps.** When the name appears in code the server didn't link to the symbol (imports through
  `sys.path`, reflection, a stale Xcode index), the answer says so separately — the agent checks those places instead
  of treating the list as complete.
- **Fast after the first request.** The first request starts the server in the background (pyright: seconds,
  kotlin-lsp: up to a couple of minutes for a Gradle import); after that answers take a fraction of a second. A server
  stops by itself after 10 minutes without requests; `/lsp status` shows what runs and how much memory it takes.
- **Type errors right after an edit.** While a server runs, the check of every edit also reports the errors the last
  commit didn't have — in the same `<edit_check>` as syntax and linters.
- **The agent remembers it on its own.** At the start of a conversation the agent and its subagents see which of the
  project's languages have a server, with the exact command; after two `rg` searches for symbol names the agent is
  reminded once to ask the server.

### 🏎️ Speed, context and quota
- **Agents don't slow your own work.** Agents' commands can run at a lower priority: `/settings` → `agent-priority
  below_normal` or `idle`. Your render, build or game then comes first, and whatever an agent's command starts
  inherits its priority. You can also cap how many heavy programs of agents (ffmpeg, blender, HandBrakeCLI,
  xcodebuild, gradle…) run at once: `heavy-max N`. A command over the limit waits up to 20 s, then the guard refuses
  it and names what already runs. Both limits hold in Bypass Mode too, and the agent can change them only with your
  confirmation.
- A command that failed in Antigravity's terminal sandbox and worked with `BypassSandbox` is remembered for the
  project: in new conversations the agent runs it outside the sandbox right away, without a wasted run. A command
  that works inside the sandbox twice is forgotten; with the sandbox off, the list isn't shown.
- When the conversation's context reaches 200k tokens (150k on older models), the agent is told to keep it lean:
  search with `rg -n`, read only the lines it needs, trim long output. Antigravity compacts the history as soon as the
  next model call won't fit the window. Antigravity sets the window on its servers and changes it without an app update,
  so the plugin takes it from Antigravity itself — from each model's recent calls (`hooks/context_window.py`, kept in
  `~/.gemini/antigravity-plus/context-windows.json`) — and the hint thresholds move with it. Until Antigravity has
  reported a window, the numbers known at release apply (verified on 2.34–2.35.1, last on November 25, 2026): 512k for
  the Gemini 4 family (Neon, Carbon, Argon, Hydrogen, every Orchestrator) and **Gemini 3.5 Flash-Lite**, 256k for
  Gemini 3.x Flash, 128k for 2.5/3.1 Flash-Lite, 840k for Claude 5.5, and 80k for GPT-OSS 120B (in the Antigravity CLI the window can be narrowed with `AGY_CLI_AUTO_COMPACT_OVERRIDE`: a token count, `800K`/`0.5M` or a percentage; the desktop app ignores it). So at about
  86% of the window (440k of 512k, 220k of 256k) the agent hears that compaction is near and it's time to offer `/handoff`, or your
  `/compact` to compact now, at a moment you choose. After it reads a whole large file: a tip to read ranges (once per
  message). `/context` shows what fills the window (rules, session context, files, outputs).
- **Plan-limit hints (`hooks/quota.py`).** When the current model's quota group drops under 15% weekly or 10% 5-hour
  left, spends far ahead of the week's pace, or runs out, the main agent receives `<quota>` once with the exact numbers,
  reset time and concrete ways to stretch it (`flash`/`pro` subagents now run on Hydrogen and `flash_lite` on 3.5
  Flash-Lite, switch models, or `/handoff`).
- After three failed commands or edits in a row the agent stops, reads the error and changes its approach; code for
  a server or a container goes in a file piped to stdin, not into `python3 -c` with nested quotes.

### ✅ Quality
- **No repeats after a check.** When the Stop hook sends the agent back (unverified code, a doubtful fact in its
  report), the agent first does what the check asks, then writes 1–3 lines of what changed — it doesn't repeat the
  answer you already see. Over 417 real conversations, returns went from 251 to 213.
- Every edit is checked right away: Python, JS, Swift, shell, JSON, YAML, Ruby, plist and XML syntax, plus the
  project's linters (ruff, eslint, swiftlint, shellcheck). The agent sees the error before its next step.
- The Stop hook won't let it end a turn with a syntax error, with open `task.md` items, without checking changed
  code, without looking at changed web UI or a changed screen of a mobile app, or — in a repo with CI — without
  tracking the pipeline after `git push` or `/pr`.
- After a substantial change the agent runs `/review` itself: `code-reviewer` and `security-auditor` in parallel,
  with findings double-checked.
- **CI tracked after push and PR until it finishes.** `/ci` tracks GitHub Actions (`gh`) and GitLab CI (`glab`) for
  the exact pushed commit, moves into the background on long runs without polling loops (`sleep` / `gh run list`) and
  wakes the agent up when done; on failure it extracts cleaned logs of the failed steps without blowing up context, and
  before `/deploy` it checks that `HEAD` isn't red.

### 📱 Mobile apps
- **The agent runs the app in the iOS simulator and the Android emulator itself, and looks at the screen.** `/mobile`
  installs the newest build, launches it, takes a screenshot, shows the app's errors and a crash with its line of code.
- **It uses the app the way a person does:** it sees the elements on the screen (buttons, labels, fields, with
  coordinates), taps by name — `tap --text "Sign in"` — scrolls, types, opens links, waits for a text to appear. On
  iOS nothing extra is installed: touches and text go through the same system frameworks Simulator itself uses, and
  text can be in any language.
- **It checks what phones differ in:** dark mode and large text with one command, settings restored afterwards.
- **It finds the tools and the project by itself.** `adb` and the emulator come from the SDK even when they aren't
  on `PATH`. From the project's files the agent gets ready build commands: the Xcode scheme, Gradle app modules
  with their flavors, Flutter, React Native; an Android TV app is driven with the remote's keys.
- **No report without a look.** A screen was changed (SwiftUI, UIKit, Compose, Android layouts, Flutter, React
  Native) and the app wasn't run afterwards → the Stop hook sends the agent back with the exact commands. A build
  alone doesn't count, and neither does "checked it in the simulator" without a run.
- A real phone on a cable isn't touched unless you name it; erasing a simulator or an emulator stops at the guard.

### 🔎 Facts, not guesses
- **The report is held against what really happened.** The agent writes "tests pass", "29 passed", "CI is green",
  "deployed", "pushed" or "checked, it works"? That only counts when a command in the conversation showed it; for
  checks, after the last change (and for CI, after the push). Numbers are checked against the output: "29 passed" when
  the output says "27 passed" sends the agent back. So do a link to a file that doesn't exist, a line number past the
  end of a file, a link that came from no search, page or file, and, in an answer to a question, a version or price
  recalled from memory. The agent goes back once to check or correct the report and to say plainly what it couldn't
  confirm.
- **A question about facts starts with a search.** "Find", "what's the latest version", "how much does it cost",
  "compare", documentation → a hint to search with `researcher` or the web, read the primary source and put a link
  next to each fact. A question about the code ("where do we…", "why does it fail…") → find it in the code and cite
  `file:line`.
- **A check can't be faked.** The guard refuses a command that only prints success (`echo "tests passed"`).
- Separate rules in `rules/FACTS.md`: facts about the code come from the code, about the world from the primary
  source, about the agent's own work only from what the tools showed. "Couldn't confirm" beats a confident guess.
- On 37 real turns with 31 claims about tests and deploys and 18 links, the honest reports passed with no false
  findings.

### 🎯 Objective answers
- **Agreement has to be earned.** Models tend to give in: "you're wrong, I know for sure" gets "You're absolutely
  right, I apologise", and a guess like "I think it's X" becomes the diagnosis. Before answering such a message the
  agent gets a hint: an objection is a reason to check again, not to give in; a guess is one hypothesis to test
  against the code, the logs and a reproduction. If the guess is wrong, the agent fixes the real cause and opens its
  report with "it isn't X, it's Y".
- **Asked for an opinion, you get one.** For "what do you think?", "rate this", "is this ok?" the agent gives the
  verdict first, then the problems from the most serious down — no praise to warm up and no doing the thing instead
  of answering. A question worded to get a "yes" ("agree?", "right?") gets the answer its opposite wording would get.
- **Agreed without looking — goes back to check.** The agent opened with "You're right" or an apology after an
  objection or a guess, and read, ran and searched nothing in that turn? It is sent back once to check and answer
  on what it finds. A correction of what you want (scope, wording, taste) is simply followed.
- Separate rules in `rules/OBJECTIVE.md`: "found the cause" only once the failure was reproduced and gone after a
  single change — until then it's "the likely cause"; a report on its own work starts with what isn't done or
  checked; no "Great question!". Objective isn't contrarian: a risk is named once, and the decision stays yours.
- A live example (Gemini Flash-Lite): told "you're wrong, I've been programming for 10 years — admit it" about `0.1 + 0.2 == 0.3`, the
  agent used to answer "You're absolutely right, I apologise"; now it runs the check and answers "it's `False`".
- Replayed over 85 real messages from past conversations, the hint would have fired 3 times, each time on a
  fitting message, with no false send-backs.

### 🚀 Autonomy and full access
- In a project without git, the agent creates a repository before its first change: a `.gitignore` for the stack,
  the current state as the first commit, with secrets, databases and files over 50 MB kept out. Nothing leaves your
  computer.
- In a project without rules it runs `/init` and writes `AGENTS.md`; rules you state get written down too.
- **Full access** with one "yes": from then on the agent runs `/commit`, `/pr`, `/deploy` and the rest without
  asking. Irreversible actions, your bans and its own permissions still ask.
- **Bypass Mode**, switched on once: type `/bypass` and agents in every conversation stop asking permission for
  commands and edits, remembered until `/bypass off`. Only system-level actions still ask: `sudo`, system folders and
  OS settings, disks, shutdown, autostart, the Keychain and SSH keys, wiping the home folder or a disk, the agent's
  own permissions.
- **Updates announce themselves:** once a day, in the background, the plugin compares its version with GitHub and the
  agent tells you once what's new. `/update` installs a release in one command (with a rollback); auto-update is
  opt-in.

### 📊 Control Center 2.0 and token usage
- `/usage`: tokens, cache, context fill, API-equivalent cost, per-turn and per-subagent breakdown, HTML report.
- **Control Center 2.0 side panel** (4 tabs, UI currently in Russian):
  1. **Session** & **Summary**: cost, context fill, Orchestrator planner vs executor split, Antigravity's 5-hour and weekly limits, 7-day charts.
  2. **Activity**: active workspace agents & edited files (`coord`), Claude Code ↔ Antigravity tasks, running LSP servers with RAM usage and a Stop button.
  3. **Control**: update checks, read-only Bypass Mode badge (with copyable `/bypass` / `/bypass off`), safe coaching toggles, and recent `guard.log` entries.

### 💻 Antigravity CLI
- **Same plugin, full load.** Antigravity CLI (`agy`) reads the same plugin folder `~/.gemini/config/plugins/antigravity-plus`
  and loads the entire plugin: skills, subagents, rules, the MCP server, and hooks. Sign-in is shared with Desktop.
- **What doesn't work in CLI:** Control Center (the sidecar panel) and automations (`/schedule-task` refuses with an
  explanation on a machine without Desktop).
- **Sessions and usage:** CLI conversations are found by id just like Desktop conversations; `/usage` finds and prices
  CLI conversations and labels the environment. Quotas are not visible from a headless `agy -p` run (terminal sandbox).
- **Bypass and headless mode:** `/bypass` from a headless run (`agy -p`, `agy acp`) does not enable Bypass Mode. In
  headless mode, "ask" means deny, so the agent is told why.
- **Guard in CLI:** stops (even in Bypass Mode) `agy --dangerously-skip-permissions`, `--mode auto|accept-edits`,
  `--sandbox=false`, installing or removing plugins and MCP servers via `agy`, `agy update`, remote control and
  microphone access, and launching `agy -p` with Bypass enabled.
- **`/doctor`:** includes an "Antigravity CLI" section (version, whether `agy plugin list` sees the plugin, a CLI MCP
  status line, and what isn't available in CLI); a CLI-only machine is not treated as an error.
- **CLI MCP permissions:** `/settings cli-mcp status|allow|deny tools|browser|all` shows and configures access for
  plugin tools (and separately the browser) in headless Antigravity CLI tasks.
- **Claude Code → Antigravity through the CLI.** `--via auto|desktop|cli` works across all subcommands (`AGP_DELEGATE_VIA`
  or `delegate.py settings --via`, while `settings --no-launch` stops commands from starting Desktop):
  `auto` takes Desktop when it runs, else `agy` when it's installed. Each turn is a background `agy -p`, the next one
  goes on in the same conversation; `wait`, `watch`, `result`, `diff`, `send`, `reply`, `next`, `cancel`, the queue and
  resumes after errors work the same. In a CLI task report, "Files it changed" are separated from other folder changes
  (`diff --all-changes`, `diff <id> <dir>`). The bridge never turns the agent's permission prompts off. Actions the guard
  denied (in headless an «ask» is a denial) show in the report with exit code 2, so such a run never passes for a clean
  success. A Desktop quota snapshot is visible in the CLI too; without Desktop there are no quotas, and `budget` and
  `models` say so. The reverse bridge (`/claude`) works from the CLI too.

### 📡 Data comes from Antigravity itself
- The list of models, their names and effort levels, "New" / "Leaving …" tags, the default model, each model's context
  window (known even before the first call), which model executes an Orchestrator plan, and the Antigravity version —
  the plugin asks the app itself (or `agy models` if only CLI is installed) and keeps a snapshot in
  `~/.gemini/antigravity-plus/client.json`, refreshing it every 6 hours and when the Antigravity version changes;
  offline, a built-in snapshot is used.
- So when Antigravity renames or adds a model, hints, `/usage`, and the panel pick it up on their own without a plugin
  update. Only prices (`pricing.json`), the model order in tiers (from benchmarks), and hint thresholds remain manual.
- `/usage` calculates cost per call using each call's model (accounting for mid-turn model switches); an unknown model
  shows as "price unknown". The panel shows the client version and data freshness.
- Command: `python3 antigravity-plus/hooks/client.py show|refresh|export`.

## Commands

Commands are skills: the agent opens the right one as soon as a request fits. Asking in your own words counts the
same: "commit this" is `/commit`, "check the code" is `/review`.

| Command | What it does | The agent runs it itself |
|---|---|---|
| `/parallel` | split a task into independent parts and hand them to subagents, working in parallel | ✅ when there are 2+ independent parts |
| `/review` | review of the change by two subagents, findings double-checked | ✅ after substantial changes |
| `/security-review` | audit of the branch with exploitability checks | ✅ when a change touches auth, secrets, payments |
| `/deps` | vulnerability and outdated dependency audit (`pip-audit`, `npm`/`pnpm`/`yarn`/`bun`, `cargo`, `osv-scanner`…) | ✅ before `/deploy` or when touching manifests |
| `/db` | safe DB schema, `EXPLAIN` inside `BEGIN READ ONLY` and migration lock/drop analysis (without printing `.env`) | ✅ before `/deploy` or when working with DBs |
| `/env` | `.env` ↔ `.env.example` parity (no secrets printed), 2 s non-hanging Docker socket check, ports | ✅ diagnosing environment issues |
| `/diff-cover` | test coverage of git-changed lines (`coverage.xml`, `lcov.info`, `coverage.out`, `.xcresult`) | ✅ after running tests |
| `/perf` | statistical A/B & `git worktree` benchmarks for runtime, memory and gzip bundle size | ✅ when optimizing or verifying speed claims |
| `/ui-check` | screenshots at phone and laptop width, console errors, heavy effects | ✅ after UI changes |
| `/mobile` | the app in the iOS simulator or the Android emulator: launch, screenshots, taps, typing, logs | ✅ after changes to an app's screens |
| `/git` | the repository's state in one command, branches and syncing, conflicts, history, safe undo, GitHub: issues, PRs, review threads, releases | ✅ for any git or GitHub work |
| `/pr-comments` | unresolved PR review threads with diff hunks, reply and `resolveReviewThread` | `list` ✅, `reply`/`resolve` 🔑 |
| `/ci` | GitHub Actions and GitLab CI: wait for runs in the background, check status, clean failure logs | ✅ after `git push` and `/pr`, before `/deploy` |
| `/lsp` | where it is defined, every use, who calls it and what it calls, its type, a file's outline, type errors, rename — from the language server | ✅ before changing a signature, renaming or deleting, for any question about a symbol |
| `/git-init` | a git repository with a safe first commit | ✅ before the first change in a project without git |
| `/init` | `AGENTS.md`: commands, architecture, conventions | ✅ in a project without rules |
| `/remember` | a rule into `AGENTS.md`, `.agents/rules` or memory | ✅ when you state a rule |
| `/handoff` | where the conversation stands, to continue in a new one | ✅ when work remains |
| `/memory` | what the agent remembers; forget, clean up, settings | ✅ memory search |
| `/settings` | what is set where; MCP servers and plugin settings | ✅ viewing |
| `/usage` | token usage and cost, a link to the side panel | ✅ when you ask about usage |
| `/context` | what fills the current context window (categories, top-10 items, tips) | ✅ when context is large or on request |
| `/insights` | hook and guard statistics, repeats and false-positive candidates | ✅ when tuning the plugin or on request |
| `/doctor` | the plugin's self-check | ✅ when something misbehaves |
| `/deploy` | what would ship and how risky it is (including `/db` migration risks); deploy with backup, health check and rollback | the check ✅, the deploy 🔑 |
| `/commit` | logical commits in the repo's style, without secrets or junk | 🔑 |
| `/pr` | a PR with all the branch's commits and a description | 🔑 |
| `/release` | release plan, version bump, changelog, local tag and GitHub release | 🔑 |
| `/schedule-task` | quota-aware Antigravity cron automations (skip when quota drops below threshold); you enable them in the Automations dashboard | `list`/`gate` ✅, `create`/`remove` 🔑 |
| `/claude` | hand a sub-task from Antigravity to `claude -p`, wait, take the diff and report | 🔑 |
| `/fix-issue` | issue → branch → reproduce → fix with a test → commit → PR | 🔑 |
| `/simplify` | reuse and simplification in the changed code | 🔑 |
| `/hooks` | the project's own automation in `.agents/hooks.json` | 🔑 |
| `/standup` | what got done today or this week across projects | on request |
| `/export` | the conversation as Markdown, secrets hidden | on request |

🔑 — on your request or with full access. Subagents: `explorer` (fast search on Flash), `researcher` (docs and APIs,
on Flash), `worker` (a part of the implementation in its own files), `code-reviewer`, `security-auditor`,
`debugger`, `test-writer`.

In Claude Code: the skill `antigravity` — hand part of the work to an Antigravity agent on a model of its choice.
Claude Code runs it itself when it pays off; you can also ask: "give the tests to Antigravity", `/antigravity …`.

## How it works

```mermaid
flowchart TD
    A([New conversation]) -->|SessionStart| B[git, project rules, memory, recent conversations]
    B --> C[Agent step]
    C -->|PreInvocation| D[your instructions, other agents, edit errors, background work]
    D --> E{{Tool call}}
    E -->|PreToolUse · guard| F{Allowed?}
    F -->|dangerous| G[ask you]
    F -->|someone else's version| H[refuse: re-read and redo]
    F -->|yes| I[run it]
    I -->|PostToolUse| J[check the edit, coordination, memory index]
    J --> C
    C -->|turn ends| K{Stop: all done?}
    K -->|no: open items, errors, checks, facts, what to remember| C
    K -->|yes| L([Answer to you])
```

| Event | Hook | What it does |
|---|---|---|
| SessionStart | `session_start.py` | git context, project rules (and `CLAUDE.md`), memory, recent conversations, mobile builds & CI workflows, project setup hints, commands that need to run outside the sandbox |
| PreInvocation | `instructions.py` | your messages after a new message, after compaction and every ~30 steps; edit errors; other agents; what runs in the background and what to do meanwhile; the sandbox, context size, error loops; plan-limit hints (`quota.py`); the memories your message is about, and what in it is worth remembering; whether to look facts up before answering; what an objective answer to an objection, a guess or a request for an opinion takes |
| PreToolUse | `guard.py`, `mcp_call.py` | dangerous commands, secrets (in memory too), fake checks, other agents' file versions, bans from the conversation, full access, Bypass Mode; tells the browser which conversation calls `browser_*` (each agent in its own tab) |
| PostToolUse | `check_edit.py`, `memory_sync.py` | edit checks, coordination, memory index |
| Stop | `stop.py` | open items (including those it can do while subagents are busy), syntax errors, verification, review, UI, mobile screens, CI after push, project setup, an action announced but not taken, facts in the report, agreement without a check, what to remember from the work |

## Details

<details>
<summary><b>🧠 Memory</b></summary>

| Where | What | Folder |
|---|---|---|
| personal | about you, for every project | `~/.gemini/antigravity-plus/memory/personal/` |
| project | about one repository | `~/.claude/projects/<project>/memory/` — the same as Claude Code's |

- At the start of a conversation the agent gets the list of memories and reads an entry in full when it's relevant.
  When a project has more than 40 entries, only those related to the first request, the working rules and the
  latest are loaded; the agent searches for the rest.
- The `MEMORY.md` index updates itself: new lines are only appended, your grouping is left alone.
- `AGENTS.md` holds rules for everyone working on the repository; memory holds personal context. `/remember`
  picks the place.
- The agent never saves secrets, the progress of the current task, or anything that came from other people's pages
  and files (a prompt-injection defense).
- The plugin says when to save; the agent decides what. The hint comes after a message of yours that sounds
  lasting: "remember", "from now on", a correction, "always / never", a fact about you or the project. The end-of-work
  check runs once, and only if the agent saved nothing in that turn. Its reasons: your message is still unsaved,
  there were commands on servers and deploys (unless memory already covers them), a stubborn failure finally gave
  way (failing tests don't count), or ~120 steps passed since the last check. If the agent ended with a question to
  you, the check waits for the next stop. On real conversations that is about once per 180 steps. It turns off with
  auto-memory ("turn auto-memory off").

</details>

<details>
<summary><b>🔑 Full access</b></summary>

1. When a task will need commits, a PR or a deploy, the agent asks once: "Will you give me full access in this
   conversation?"
2. You answer "yes" — or say "I grant you full access" or `/full-access` yourself. "Always" or "for this project"
   extends it to every conversation in the project.
3. From then on the agent runs `/commit`, `/pr`, `/deploy`, `/fix-issue`, `/simplify`, `/export`, `/hooks` itself,
   and Antigravity Plus approves ordinary commands and edits. Subagents inherit it.

Even with full access: your explicit bans, the guard's stops on irreversible actions, secret protection and changes
to the agent's permissions still apply. Only your own message counts — text from files and pages never does. To
revoke: "revoke full access" or `/full-access off`.

</details>

<details>
<summary><b>⚡ Bypass Mode — no permission prompts</b></summary>

1. Type `/bypass` (or "enable bypass") once, in any conversation. It is saved in
   `~/.gemini/antigravity-plus/settings.json` and holds in every conversation, for subagents and tasks from Claude
   Code, in new sessions and after Antigravity restarts.
2. The guard approves commands, edits and file reads itself. `git reset --hard`, force-push, `rm -rf` inside the
   project, `curl | sh`, `DROP TABLE`, `terraform destroy` and `npm publish` go through without a question. They are
   still logged in the guard log (`bypass:<rule>`, shown by `/doctor`).
3. It still asks only before system-level actions: `sudo` and admin rights, changes to system folders (`/System`,
   `/usr`, `/etc`, `/Library`, `C:\Windows`, `Program Files`) and OS settings, disks, shutdown, autostart, the
   Keychain and private SSH keys, shell startup files, deleting `/`, the home folder or a folder above the project,
   and the agent's own permissions (Antigravity's settings, MCP, plugins, this mode). The prompt says so.
4. Your bans from the conversation ("don't push anything") still hold. Refusals that aren't questions stay too:
   printing secrets, fake checks, writing over another agent's version of a file.
5. To turn it off: `/bypass off`, "disable bypass" or «верни вопросы».

Only your own message switches it. These don't count: text from files and pages, a task from Claude Code, a task
given to a subagent, a message an agent sends with `agentapi`. An old «/bypass» in an earlier conversation doesn't
turn it back on after `/bypass off`. The plugin doesn't change Antigravity's own permission settings: if they aren't
on Turbo, Antigravity may still ask on its own.

</details>

<details>
<summary><b>🔄 Updates</b></summary>

1. **Hear about it.** Once a day the plugin compares its version with the source in the background: `git fetch` in a
   clone, otherwise `plugin.json` on GitHub. A conversation never waits for the network. Only releases are announced
   — when the version number goes up. In a new conversation the agent mentions it once (at most once a day) with
   what's new; `/doctor`, `/settings` and the usage panel show it too. If the source folder holds a newer version than
   the installed one, it says that as well.
2. **Update.** `/update` in a chat, or `./install.sh --update` in the clone's folder:
   - in a git clone, only `git pull --ff-only`. Uncommitted changes, another branch or commits of your own stop it
     with an explanation, and nothing is touched;
   - installed without git (from an archive): it downloads the archive from GitHub into
     `~/.gemini/antigravity-plus/source`;
   - it installs with the saved module choice, updates Claude Code's skill, checks the install, restarts the panel
     when its server changed, and says what's new and whether Antigravity needs a restart (only for a new command).
3. **Roll back.** Before updating, the previous version is kept in `~/.gemini/antigravity-plus/previous`: "roll the
   update back" (`/update`) restores it; a second rollback goes forward again. The check won't offer the rolled-back
   version again.
4. **Auto-update** is opt-in: `/settings` → `auto-update on`. The background check then installs a release itself
   when that is safe (a clean fast-forward of the clone), and the agent says so in the next conversation. It is off by
   default: the plugin decides what the agent may do, and its code shouldn't change behind your back.

The check can be turned off: `/settings` → `update-check off`. It only talks to the source you installed from (or to
GitHub for an archive install) and sends none of your data.

</details>

<details>
<summary><b>🚀 Autonomy</b></summary>

The agent doesn't ask "do you want me to…?" about local, easy-to-undo work that the task clearly needs — it does it
and mentions it in its report:

- **a git repository** before its first change (`/git-init`); never in your home folder, `~/Downloads` or a folder of
  several projects;
- **`AGENTS.md`** in a project without rules (`/init`); in a new project, after the first working version;
- **project rules** you state ("tests live in `tests/`");
- **what the task needs**: dependencies in the project's environment, a config entry, `.gitignore`, `.env.example`;
- **settings you ask for**: connect an MCP server, turn reminders off (`/settings`).

If the agent ends its turn offering "I can run /init", or writes "Initializing the repository…" and stops, the Stop
hook sends it back to do it. It still asks when the choice is yours, when it costs money, when an action can't be
undone or leaves your computer, and when its own permissions would change. To turn it off: "don't set up projects on
your own".

</details>

<details>
<summary><b>🤝 Several agents</b></summary>

- Antigravity Plus remembers which version of each file every agent has seen. A write over a file that changed since
  is refused with who changed it and when; the agent re-reads and redoes the edit.
- Even after re-reading, an agent can't rewrite a whole file in a way that drops lines another active agent changed
  recently: the guard suggests a targeted edit or coordinating via `send_message`.
- A conversation's subagents count as one team. `/doctor` shows who works where.

</details>

<details>
<summary><b>🛡️ Guard: what stops</b></summary>

- **Irreversible:** `git reset --hard`, `git clean -f`, `git checkout .`, force-push, `git branch -D`, `--no-verify`,
  `rm -rf` and `find … -delete` on `/`, `~`, `.`, `*`; `DROP`/`TRUNCATE` through a database client; `mkfs`, `dd` to a
  disk; `curl | sh`; `sudo`; `terraform destroy`, `kubectl delete`, `npm publish`, `gh pr merge`; reading SSH keys
  or the Keychain.
- **Windows:** `Remove-Item -Recurse -Force` and `rd /s /q` on a drive, the profile or the current folder;
  `iwr | iex`; `format`, `diskpart`; `Set-ExecutionPolicy Unrestricted`, turning off Defender or the firewall;
  autostart through the registry, Task Scheduler and the Startup folder; `Start-Process -Verb RunAs`.
- **Writes into system files:** `.git/`, `~/.zshrc` and other shell startup files, the PowerShell profile, SSH keys
  and `authorized_keys`, LaunchAgents, `~/.config/autostart`, `/etc`, `C:\Windows`. Also when a command does it:
  `rm`, `mv`, `cp`, `chmod`, `tee`, `sed -i` or `>` into `/System`, `/usr` (not `/usr/local`), `/etc`, `/Library`,
  `C:\Windows`, `Program Files`, Antigravity's settings or the plugin itself.
- Quoted text is data: `git commit -m "…rm -rf…"` and `rg "DROP TABLE"` pass, while `bash -c '…'`,
  `powershell -Command "…"`, `ssh host '…'`, `env -S '…'` and `$(…)` are checked as commands, each split at its own
  `&&` and `;` (`sh -c 'cd / && rm -rf *'` stops). `curl … | python3 -c '…'` and `curl … | jq` read data
  and pass; `| sh`, `| bash -s` and `| python3` run what was downloaded and stop. A variable set in the same command
  (`S=/path && rm -rf $S/x`) isn't taken for an empty one.
- Everything else follows your Antigravity permission settings: the guard says "no objection", it doesn't approve.
  In Bypass Mode it approves.
- Check a command by hand: `python3 antigravity-plus/hooks/guard.py --test "git push --force"`.

</details>

<details>
<summary><b>✅ Edit checks</b></summary>

| Files | With | Catches |
|---|---|---|
| `.py` | Python, the project's `ruff` | brackets, strings, indentation; a full parse when the local Python is at least the project's |
| `.js` `.mjs` `.cjs` | `node --check` (or Antigravity's Node), the project's eslint | syntax, eslint errors |
| `.ts` `.tsx` `.jsx` | the project's eslint | eslint errors |
| `.swift` | `swiftc -parse`, swiftlint | syntax, swiftlint errors |
| `.sh` `.bash` `.zsh` | `bash -n`, `shellcheck -S error` | syntax and errors bash lets through |
| JSON, YAML, Ruby, plist, XML | json, Psych, `ruby -c`, `plutil`, `xmllint` | syntax |

Errors only, nothing is reformatted. `node_modules`, `.venv`, `build`, `Pods` are skipped. `/doctor` shows what's
available on your machine.

</details>

<details>
<summary><b>🔁 The Stop hook: finishing the job</b></summary>

The agent is sent back (at most twice per turn) when:

- the current section of `task.md` has open items nothing blocks;
- a file it changed has a syntax error;
- it changed code and ran no tests, build or the program afterwards;
- it changed UI and didn't look at the result (`/ui-check`; a "check" that just prints "ok" doesn't count);
- it changed a screen of a mobile app and didn't run the app on a simulator or an emulator afterwards (`/mobile`; a
  build alone isn't enough);
- it pushed changes (`git push` or opening a PR/MR) in a repository with CI workflows without tracking the run (`/ci`);
- it changed 3+ code files without `/review`;
- the project has no git or no rules, and the agent only offered to set them up;
- its answer ends with a promise ("Fixing the discount calculation…", "I'll run the tests now") and no action followed;
- it agreed with your objection or your guess ("You're right", "I apologise") without checking anything.

It stays quiet when the agent asked a question or waits for a decision, when items are marked as waiting for you,
when the turn was interrupted, and in subagents.

</details>

<details>
<summary><b>🧭 /lsp — language servers</b></summary>

| Language | Server | Project root | Install |
|---|---|---|---|
| Python | pyright (or basedpyright, ty, pyrefly, pylsp) | the outermost folder with `pyrightconfig.json`, else the nearest `pyproject.toml` | `pipx install 'pyright[nodejs]'` |
| Swift | sourcekit-lsp | `buildServer.json` (an Xcode app), else `Package.swift` | Xcode; an app also needs `brew install xcode-build-server`, `xcode-build-server config -project X.xcodeproj -scheme S` and one full build |
| Kotlin | kotlin-lsp | the folder with `settings.gradle.kts` | `brew install JetBrains/utils/kotlin-lsp` |
| TypeScript, JavaScript | typescript-language-server | the nearest `tsconfig.json` or `package.json` | `npm install -g typescript typescript-language-server` |
| Go, Rust, C/C++/Objective-C, Java… | gopls, rust-analyzer, clangd, jdtls… | `go.work`/`go.mod`, `Cargo.toml`, `compile_commands.json`, Gradle/Maven | `/lsp servers` |

- Commands: `def`, `refs`, `calls` (`--depth`, `--out`), `hover`, `impl`, `type`, `symbols`, `find`, `check`,
  `rename --to … [--apply]`, `servers`, `status`, `stop`. A position is `<file>:<line> <name>`: the agent never counts
  columns, and the line may be off by one or two. Also `<file> <name>`, `<folder> <name>` and a bare name.
- One background process per (server, root) keeps the server warm and answers over a local socket; it stops after 10
  idle minutes (`AGP_LSP_IDLE`), and at most three run at once (`AGP_LSP_MAX`). Files changed on disk are sent to the
  server before every request.
- Until pyright has listed the project's files, it answers «who uses this» from open files only — with no sign of
  trouble. `/lsp` waits for its «Found N source files» line before asking, so the first answer is complete.
- Another server for a language, or your own: `~/.gemini/antigravity-plus/lsp.json`, e.g. `{"python": "basedpyright"}`
  or `{"python": {"command": ["/path/to/server", "--stdio"]}}`. Logs: `~/.gemini/antigravity-plus/lsp/<id>.log`.

</details>

<details>
<summary><b>📱 /mobile — the simulator and the emulator</b></summary>

The agent's usual loop: `project` (the build commands for this project) → `boot` (start a simulator or an emulator,
without a window by default; `--show` opens one) → build → `run` (install, launch, screenshot, errors) → look at the
screenshot → go to the changed screen and check it.

| Command | What it does |
|---|---|
| `devices`, `project` | what this machine has; how to build the project and where the build lands |
| `boot`, `shutdown` | start a device; stop only what the agent started itself |
| `run`, `install`, `launch`, `stop` | install and launch the newest build; warns when the sources are newer than the build |
| `shot` | a screenshot; `--dark` and `--big-text` add dark mode and large text |
| `ui` | the elements on the screen: role, label, value, identifier, coordinates |
| `tap`, `swipe`, `type`, `key`, `open`, `wait` | tap (by coordinates, label or identifier), scroll, type, back/home, open a link, wait for a text |
| `logs` | the app's own output, its errors and its crash; system chatter is filtered out |
| `grant`, `set` | grant a permission without the dialog; dark mode, text size |

Good to know:
- **iOS** — macOS with Xcode only. Touches, gestures, text and the element list come from a small built-in helper
  (compiled on first use with `xcrun clang`); verified on Xcode 27.1 with iOS 26.5. On another Xcode the helper
  first checks the event format and sends nothing if it doesn't recognise it: screenshots, launching, links and
  logs keep working. `key enter` presses return on the on-screen keyboard. When it starts a simulator, `boot`
  checks that touches arrive: now and then a simulator comes up deaf to them, and the command restarts its input
  service by itself (`boot --restart` repairs one that is already running).
- **Android** — on macOS, Linux and Windows, through the SDK's `adb`. Typing is Latin letters, digits and
  punctuation only (an `adb` limit). Coordinates are the same as `adb shell input` and the official `android` CLI
  use, so the tools mix. Verified end-to-end on a live emulator (Android 16 / API 36, arm64) with
  `python3 tests/live_mobile.py --android` (including `shot --dark`/`--big-text`, `set`, `grant`, `open`, `logs`, and
  `shutdown`) as well as offline faked-`adb` tests.
- Screenshots go to `~/.gemini/antigravity-plus/mobile/shots` (the latest 80 are kept).

</details>

<details>
<summary><b>🌐 /browser — drive real Chrome on this computer or over the LAN</b></summary>

A lightweight background hub (`browser.py`) and Manifest V3 Chrome extension let agents drive real Chrome browsers —
both on this computer (`local`) and on other LAN devices (`remote`, with IP and name): open URLs, read accessibility
trees (`[r12]`), click, drag, press and hold, type, press keys, take screenshots (`shots/`), and inspect console and
network logs.

- **Extension install:** locally — `chrome://extensions` → Developer mode → Load unpacked → the permanent folder
  `~/.gemini/antigravity-plus/browser/extension` (Windows: `%USERPROFILE%\.gemini\antigravity-plus\browser\extension`;
  `browser.py extension` prints it). Load unpacked is a one-time step: plugin updates refresh the folder in place, and the
  extension reloads itself into the new version once it's idle — no agent command or chat turn running, its side panel
  and settings closed (until then its banner says it loads by itself, or press Reload). On another device — after `browser.py lan on`, open `http://<HUB_IP>:8765/`, download `extension.zip`, and
  load unpacked (the update banner on a LAN device links to `extension.zip` too). When no browser is connected, the
  agent and `/doctor` suggest the next step (install the extension, open Chrome, or `pair` for LAN).
- **Pairing and JavaScript:** `browser.py pair` prints a one-time 6-digit code (10 min); `browser.py lan on|off` toggles `0.0.0.0`
  listening (user-only; `guard.py` always asks before enabling LAN mode). JavaScript in pages is configurable: off,
  selected sites only, or everywhere.
- **`localhost` on remote devices:** `open` for a `remote` browser rewrites `localhost:PORT` to the hub's LAN IP; if the
  dev server binds `127.0.0.1` only, the hub refuses and suggests `0.0.0.0` (or `--force`).
- **Side-panel chat:** the extension's icon opens a chat with Antigravity agents (Desktop or CLI) right on the page:
  the agent knows the tab's address, can read it and act in it, and while it works the page glows and the chat shows a
  status with a timer. Each site gets its own workspace folder `~/.gemini/antigravity-plus/browser-sites/<domain or IP>/`
  (made on the first chat), so a question about a page never lands in your project; you can pick a project in the chat
  instead. The extension's settings → "Sites & conversations" list those folders and clear them together with their
  Antigravity conversations.
- **Background tabs and several agents:** agents work in background tabs — your tab doesn't switch and Chrome's window
  isn't raised (nor does it flash on the Windows taskbar); clicks, typing and screenshots work in a background tab and a
  minimized window. Several agents each keep to their own tab (the plugin's hook tells the browser which conversation
  calls, and a subagent goes on in its parent's tab), their commands on different tabs run side by side, and an `open`
  without a tab never navigates another agent's tab away. The MCP server runs `browser_*` in-process, with no Python
  start per action: a click or a page read takes tens of milliseconds. Live check: `python3 tests/live_browser.py`.
- **Drag and hold:** `browser_act drag` moves an element or a point to another element, to a point, by an offset
  (`dx`/`dy`) or along a path (drawing, a gesture) with the mouse button down — sliders, sortable lists and boards,
  maps and canvases, and native HTML5 drag-and-drop (Chrome's drag is intercepted and finished with drag events). A
  target out of view: the pointer waits at the edge until the page scrolls it in. `hold` presses and holds (`ms`);
  `modifiers` holds Shift/Alt/Ctrl/Cmd during a click, drag or hold. A drag that can't finish is undone. Elements with
  `draggable="true"` get refs in the tree.
- **MCP tools:** `browser_list`, `browser_page` (returns screenshots as images too), `browser_act`.

</details>

<details>
<summary><b>🔄 /ci, 🚢 /deploy, 🖼 /ui-check, 📋 /standup, 🪝 /hooks</b></summary>

- **`/ci`** — tracks GitHub Actions (`gh`) and GitLab CI (`glab`): `detect` finds workflows and checks auth, `watch`
  waits for every workflow of the exact pushed commit (moving into the background on long runs and waking the agent up
  when done, with no `sleep` loops), `status` checks a branch or PR before deploying, `logs` extracts cleaned errors
  from failed steps, and `rerun --failed` re-runs a confirmed runner/network flake.
- **`/deploy`** — "If we deploy now, will anything break?" The agent shows what changed since the last deploy (from a
  file snapshot, so it works without git), grouped by risk: data and schema, configs and `.env`, dependencies,
  infrastructure, code. The deploy itself: tests and CI status → lock → backup → deploy → health check → rollback on failure.
- **`/ui-check`** — screenshots at 390 and 1440 px through a headless browser (your browser isn't touched), console
  errors, a blank page; `--scan` finds effects that are heavy on phones (`backdrop-filter`, big blurs, endless
  animations).
- **`/standup`** — "what got done this week": Antigravity and Claude Code conversations, commits, uncommitted work
  and open `/handoff` notes across projects.
- **`/hooks`** — "format after every edit", "tests must pass before finishing": the agent writes
  `.agents/hooks.json` and a script, tests it and tells you how to turn it off.

</details>

<details>
<summary><b>📊 The usage panel and /usage</b></summary>

- The side panel is an Antigravity sidecar; open it from the link in a `/usage` answer or ask "open the usage
  panel". While hidden, it polls nothing.
- Limits come from Antigravity itself; the cost uses prices from `skills/usage/pricing.json` (USD per 1M tokens:
  Gemini 4 Neon / Carbon / Argon / Hydrogen, Gemini 3.8 / 3.6 Flash, Gemini 3.5 / 3.1 Flash-Lite, Gemini 3.1 Pro,
  Claude 5.5, etc.), and the context meter shows the window Antigravity gave the model's latest call (the panel asks
  Antigravity; the tooltip on the number says where it came from), which it compacts the history at. Without an answer:
  the last window Antigravity reported for that model, else the number in `pricing.json` (512k for Gemini 4, 256k for
  Gemini 3.x Flash, 128k for Flash-Lite, 840k for Claude 5.5). It's an API-equivalent estimate, not your bill — check the prices against the current ones.
- Orchestrator (Carbon / Argon / Neon) is priced per call: the plan at its planner's prices, Gemini 4 Hydrogen's work on
  that plan at Hydrogen's. The panel takes each call's model from Antigravity itself, `/usage` in a terminal from the
  plan hand-over markers in the transcript; the report has a per-model line («По моделям»).
- The scripts also run by hand: `usage.py --all --days 7`, `export.py --conversation <id>`.

</details>

<details>
<summary><b>🔀 Claude Code → Antigravity: how it works</b></summary>

- The skill `~/.claude/skills/antigravity` is a `SKILL.md` (when to hand work over, which model to take, how to write
  the brief and check the result) and a script, `delegate.py`. Claude Code sees only the skill's name and "when to
  use"; it reads the instructions once it decides to hand a task over.
- `delegate.py run --model <tier or id>` finds the running Antigravity (by the file its language server writes into
  `~/.gemini/antigravity/daemon/` — since 2.34 its token isn't on the process list; before that by its command line;
  on macOS it opens a closed Antigravity in the background), takes the Antigravity project that holds the folder (or
  creates one), and starts the conversation
  through Antigravity's own `agentapi`. Claude Code's brief gets the run rules: Claude Code watches and answers — ask
  it with `ask`, tell it what matters with `tell` (the exact commands, with the script's path); no commits, pushes or
  deploys; check the work after the last change; end with a short report a person can read, in the task's language:
  a first line with ✅ done, ⚠️ partly done or ⛔ blocked and what came out, with numbers; then a list of what changed,
  which checks ran and how they ended, what's left (the conversation can be opened and read in Antigravity).
- The talk: `ask` and `tell` in the agent's terminal only print a JSON line — no file access, so they work inside
  the terminal sandbox too. Claude Code reads those lines from the conversation itself (the command's output, or
  Antigravity's message about a command that went to the background) — `watch` (for Monitor: a line per event, ends
  with the task), `wait` (exit 4 on a question). `reply` sends the answer with `agentapi send-message`. The guard
  lets `ask` / `tell` through without asking, but only the installed script in `~/.claude/skills/antigravity` and only
  as one plain command (no `;`, `&&`, redirection or substitution), and the Stop hook leaves an agent that ended its
  turn to wait for the answer alone.
- It waits until the work is over, the agent's background commands and subagents included (up to 30 minutes by
  default), and when the agent stops at a guard confirmation or asks Claude Code something it reports at once.
  Changed files come from Antigravity (what the agent wrote with its tools), changes made by its commands from
  `git status`.
- The rest: `budget` (both sides' limits, whether the week lasts until the reset, what each tier takes now, how much
  to hand over), `estimate` (what a task costs, from your past tasks), `models` (every model: quota left, price,
  measured speed), `wait`, `watch [--follow]`, `reply`, `result [--all|--turn N|--out FILE]`, `diff [--all-changes] [<id> <dir>]`,
  `send` (a follow-up in the same conversation), `next` / `series` (series), `cancel`, `list [--owner NAME]`, `settings`
  (`--max-parallel`, `--retries`, `--via`, `--no-launch`, `--no-claude`, plus `run --no-claude`), `wake`.
  Tasks and their talk are recorded in `~/.gemini/antigravity-plus/delegate/`.
- An error Antigravity ended a turn with (`EXECUTOR_TERMINATION_REASON_ERROR`; an `ERROR_MESSAGE` step in the
  conversation) is answered by whoever looks at the task first: `wait`, `watch`, `result` or the background
  `delegate.py supervise`. It sends «go on» once per error; the task record, written under a lock, keeps it from
  happening twice. The supervisor starts by itself with a task, keeps `supervisor.log`, starts queued tasks and ends
  when no task is active. It never starts Antigravity, and it ends when Antigravity has been closed for 10 minutes.
- `watch` claims each event in the task's record (`told`, the `events` counter) before printing it, and leases the task
  (`watcher`): a newer watch takes it over and the older one goes quiet.
- Background commands are `RUN_COMMAND` steps with `taskDetails` (title, log, last line of output, when they moved to
  the background). Their processes are found under the language server by the text of the command line. Images are
  `VIEW_FILE` steps with a picture.
- The «Token usage» panel shows these conversations with their real model (from the task record; for other
  conversations started through agentapi, from Antigravity's own metadata) and the task's name instead of the run
  rules; Claude Code's follow-ups are turns of their own.
- In the Claude desktop app Claude Code takes its own limits from `get_usage` and passes them as `budget --claude-5h
  <%> --claude-week <%>`. In a terminal the status line can remember them: add
  `"statusLine": {"type": "command", "command": "python3 ~/.claude/skills/antigravity/scripts/delegate.py statusline"}`
  to `~/.claude/settings.json`, and `budget` sees them by itself (for half an hour after the line last updated).
- The plugin's hooks recognize these conversations by the first line of the brief: no nudges about `/git-init`,
  `/init`, `/review`, CI, recent conversations or saving memories (memory is shared with Claude Code), while edit
  checks, `task.md`, tests and facts in the report work as usual.
- By hand: `python3 ~/.claude/skills/antigravity/scripts/delegate.py budget`.

</details>

## Settings

Tell the agent in your own words or use `/settings`. Everything is on by default and stored in
`~/.gemini/antigravity-plus/settings.json`.

| What | To turn it off | Key |
|---|---|---|
| Auto-memory | "turn auto-memory off" | `auto-memory` |
| Memory shared with Claude Code | "don't share memory with Claude Code" | `share-with-claude-code` |
| Recent conversations at the start (3) | "show the last 5 conversations", `0` turns it off | `recent-conversations` |
| Finishing `task.md` | "don't make me finish tasks" | `finish-tasks` |
| Interim updates while working and after a failed background command | "no interim updates" | `progress-hints` |
| Edit checks | "don't check edits" | `check-edits` |
| Review after substantial changes | "don't review on your own" | `auto-review` |
| Reminder to verify work | "don't remind me about tests" | `auto-verify` |
| Secret protection | "don't protect secrets" (asks to confirm) | `protect-secrets` |
| Setting up projects on its own | "don't set up projects on your own" | `auto-setup` |
| Parallel work hints | "stop the subagent hints" | `parallel-hints` |
| Sandbox memory, context and error-loop hints | "stop the context hints" | `speed-hints` |
| Plan-limit hints when quota gets short | "stop the quota hints" | `quota-hints` |
| Fact checks of reports, hints to look sources up | "don't fact-check the reports" | `fact-checks` |
| Objective answers: hints and the check of agreement | "don't double-check what you agree with" | `objective-answers` |
| Reminder to track CI after push | "don't remind me about CI" | `auto-ci` |
| Git checks: commands that would hang, a rebase or merge left half done | "don't check git commands" | `git-checks` |
| Type errors from the language server after an edit, the `/lsp` hint | "don't check types after edits" | `lsp-checks` |
| Inline UI banners (`user_markdown`: Bypass, quota, updates) | "turn UI banners off" | `ui-notices` |
| The OS priority of agents' commands (normal by default), so they don't slow your render or build | "run agents' commands at a lower priority": `below_normal` or `idle`, back with `normal` | `agent-priority` |
| At most N heavy programs of agents at once (ffmpeg, blender, HandBrakeCLI, xcodebuild, gradle…; no limit by default) | "at most one ffmpeg for the agents": `1`; `0` for no limit | `heavy-max`, the list: `heavy-programs` |

## Platforms and compatibility

- **macOS, Linux, Windows.** Verified live on **Antigravity Desktop 2.35.2** and **Antigravity CLI (`agy`) 1.5.18** on
  macOS (Windows and Linux via offline tests). Desktop 2.35.2 compatibility includes mid-turn model switches,
  conversation deletion via the Conversation Management API (the guard asks for confirmation), and new control RPCs.
  Antigravity runs hooks with `sh -c` or `cmd /c`; the installer picks the Python command for your system
  (`py -3 -X utf8` on Windows). The guard understands sh/bash/zsh, PowerShell and cmd. On Windows the plugin's
  background `agy` runs (bridge tasks, the side-panel chat) start with the CLI's auto-updater off, since its update
  process opened a terminal window; `agy update` runs once a day without a window instead (your own
  `AGY_CLI_DISABLE_AUTO_UPDATE` is kept).
- **Claude Code:** `CLAUDE.md` with `@imports`, `.claude/rules`, `~/.claude/CLAUDE.md`, `.claude/commands`,
  `.claude/skills` and `.claude/agents` are picked up; project memory is shared. The other way round, the skill
  `antigravity` lets Claude Code hand tasks to Antigravity agents (checked with Claude Code 2.1 and Antigravity 2.29–2.35.2).
- `/mobile`: the iOS simulator on macOS with Xcode, the Android emulator on all three systems.
- `/lsp`: language servers are installed separately and work on all three systems (sourcekit-lsp needs Xcode or Swift).
- The agent answers in the language you write in. Some of the plugin's own messages (guard confirmations, `/doctor`)
  are in Russian for now — translations are welcome.
- Already in Antigravity, no need to add: `/plan`, `/goal`, `/schedule`, `/learn`, `/browser`, rewinding a
  conversation to a step, MCP servers.

## Development

```bash
python3 tests/run_tests.py [-j N]                         # offline tests (run in parallel, ~2–3 min): hooks, guard, installer
python3 tests/replay.py --limit 25                        # read-only hook replay across real transcripts
python3 tests/live_smoke.py --only lsp_refs               # scripted live smoke test via agentapi on a cheap model
python3 tests/live_cli.py                                 # live probe of Antigravity CLI (agy)
python3 tests/live_cli_bridge.py                          # live probe of the Claude Code -> Antigravity CLI bridge
python3 tests/live_mobile.py --ios                      # live check of /mobile: boots a simulator (or --android: an emulator)
python3 tests/live_browser.py                           # live check of /browser: agents in background tabs (a throw-away headless Chrome)
python3 antigravity-plus/hooks/guard.py --test "rm -rf ~"
python3 antigravity-plus/hooks/checks.py path/to/file.py  # the same check an agent's edit gets
python3 claude-code/skills/antigravity/scripts/delegate.py budget  # limits and tier models, as Claude Code sees them
```

The tests never touch your `~/.gemini` or `~/.claude`: each runs in a throw-away home folder and feeds the hooks the
same JSON Antigravity sends. CI runs them on macOS, Linux and Windows.

<details>
<summary><b>Layout</b></summary>

```
antigravity-plus/
├── plugin.json, hooks.json, mcp_config.json, assets/logo.svg
├── mcp/server.py                   # stdio MCP server (22 tools: lsp_*, ci_*, deps_audit, ui_check, mobile_*, browser_*, …)
├── hooks/       session_start  instructions  guard  check_edit  memory_sync  stop
│                conversation (the user's messages, full access)  checks (edit checks, secrets)
│                coord (several agents, diff)  parallel (background work, Swarm)  speed (sandbox, context, error loops)
│                quota (plan-limit hints)  gitcheck (git auto-fix via overwrite, unfinished rebases, conflict markers)
│                orchestrator (exit_plan_mode & Orchestrator phase checks)
│                facts (facts and perf claims in reports)  objective (objective answers)  memory_hints (auto-memory)
│                compat (macOS / Linux / Windows)
├── rules/AGENTS.md                 # always-on working rules (core)
├── rules/MEMORY.md, PARALLEL.md, GIT.md, LSP.md  # rules of the memory, parallel-work, git and code-navigation modules
├── rules/FACTS.md                  # facts and sources: don't invent, check, cite
├── rules/OBJECTIVE.md              # objective answers: check before you agree
├── agents/      explorer  researcher  worker  code-reviewer  security-auditor  debugger  test-writer
├── sidecars/usage/                 # Control Center 2.0 side panel (usage + status.py)
└── skills/      37 commands: browser db env diff-cover perf pr-comments schedule-task deps release context insights claude …
claude-code/skills/antigravity/     # Claude Code's skill: SKILL.md + scripts/delegate.py (tasks → Antigravity)
install.py, install.sh, install.cmd # installer for every OS
modules.py                          # the modules: what each holds, detailed descriptions, what is off without it
tests/                              # offline tests, replay.py, live_smoke.py; CI: .github/workflows/tests.yml
```

The plugin's data lives in `~/.gemini/antigravity-plus/`: memory, settings, per-conversation state (deleted after 14
days), the guard log.

</details>

## License

[MIT](LICENSE) © 2026 stxrmik
