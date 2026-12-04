# Errors, waiting turns, background commands, CLI

Moved out of SKILL.md («Run it»).

- **Errors on Antigravity's side** («Stopped by an error», an API stream that broke off — even on the first model call)
  are resumed automatically with a short «go on», up to 2 times per turn (`--retries N`, `settings --retries N`; a
  follow-up or the next piece of a series starts with 2 again).
  A background supervisor does it even when nothing waits for the task. The report quotes the error. When the task
  wasn't resumed (no resumes left, or a quota/permission/model error that a resume won't fix), go on yourself:
  `delegate.py send <id> "Go on from where you stopped."` — it keeps its context.
- **A CLI turn that ends waiting** — a short last line like «Waiting for …» without ✅/⚠️/⛔ (for a process it started
  detached, which nothing wakes it for), or a command an older agy left running — gets a wake-up turn from the same
  `--retries`. With none left it ends ❌ «ended its turn waiting», not ✅: wake it with `delegate.py send <id> "…"`.
- «Ended its turn; something it started still runs there» (`list` shows `background`): a build, server, render or
  subagent it started is still going, and it carries on by itself when that finishes. The report lists each such
  command with how long it has run, its last line of output, its log file and its processes (PIDs). Wait for the rest
  with `wait <id>` in the background (or keep the watch running), with no follow-ups asking it to wait. One that hangs
  (no new output for a long time): tell the user its PIDs; stop it only with their OK. `list` shows `gone` for a
  task whose conversation was deleted in Antigravity: nothing more comes from it.
- It works in the current folder; `--cwd <path>` for another one. The first task in a folder Antigravity doesn't know
  yet creates an Antigravity project for it (the report says so).
- **Antigravity CLI:** when Antigravity Desktop isn't running but the CLI (`agy`) is installed, tasks run there,
  headless (`--via auto`, the default; `--via desktop|cli`, `AGP_DELEGATE_VIA`, or `delegate.py settings --via cli`
  to choose; `delegate.py settings --no-launch on` stops any command from starting Desktop; `run --no-claude` or
  `settings --no-claude on` keeps tiers off Claude models). Everything above works the
  same, with three differences: no live quota figures (`budget`/`models` show the last Desktop quota snapshot with its
  age when one was saved), a message sent while a turn runs goes out when the
  turn ends, and nobody can approve anything — what the guard would ask about is denied and listed in the report
  (exit 2). `diff` there is the folder's change since the start (git: exact; elsewhere: files by size and time).
- **How many at once:** `--max-parallel N` (or once: `delegate.py settings --max-parallel N`) keeps at most N tasks
  running. A task over the limit waits in a queue (id `q-…`, first in `list`) and starts by itself when one finishes;
  `wait`, `watch`, `result` and `cancel` take a `q-…` id. Tasks you run at once share this computer's CPU and memory.
  Let at most two of them build (xcodebuild, Gradle, docker build, renders) at the same time. Seen live: four parallel
  app builds stalled a 16 GB laptop. On the Antigravity side the user can also lower the priority of agents'
  commands and cap the number of heavy ones (Antigravity Plus `/settings`: agent priority, heavy commands).
