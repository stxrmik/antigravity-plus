"""Offline tests for the Antigravity CLI backend (`--via cli`) of delegate.py against tests/probe/fake_agy.py:
basic run/diff/result/list, safe flags (--mode accept-edits, never --dangerously-skip-permissions), brief fidelity
(quotes, newline, Cyrillic), --via auto fallback without a language server, missing agy binary, unknown model close
matches, ask/reply conversation resume, auto-resume on error (--retries 1 vs 0), --timeout / print_timeout, denied
actions, mid-line crash, huge 20k-delta stream, send follow-up after done, cancel running task, concurrent tasks
overlap note, non-git folder diff, legacy Desktop record detection, watch / watch --owner isolation, and a question
that went to the background while agy held its events back (read from agy's mailbox: watch ❓, wait exit 4)."""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time

PLUGIN, SP = sys.argv[1], sys.argv[2]
ROOT = os.path.dirname(PLUGIN)
SCRIPTS = os.path.join(ROOT, "claude-code", "skills", "antigravity", "scripts")
DELEGATE = os.path.join(SCRIPTS, "delegate.py")
FAKE_AGY = os.path.join(ROOT, "tests", "probe", "fake_agy.py")
HOME = os.path.expanduser("~")
TASKS = os.path.join(HOME, ".gemini", "antigravity-plus", "delegate")
LOG_FILE = os.path.join(SP, "fake_agy.jsonl")
STATE_DIR = os.path.join(SP, "fake_agy_state")

ok = True


def check(name, cond, got=""):
    global ok
    ok &= bool(cond)
    print(f"{'✅' if cond else '❌'} {name}" + ("" if cond else f" → {str(got)[-1500:]}"))


def make_git_repo(name: str) -> str:
    ws = os.path.realpath(os.path.join(SP, name))
    os.makedirs(ws, exist_ok=True)
    with open(os.path.join(ws, "src.py"), "w", encoding="utf-8") as f:
        f.write("x = 1\n")
    subprocess.run(["git", "init", "-q"], cwd=ws, check=True)
    subprocess.run(["git", "add", "-A"], cwd=ws, check=True)
    subprocess.run(["git", "commit", "-qm", "init"], cwd=ws, check=True)
    return ws


def base_env(**extra) -> dict:
    env = dict(os.environ)
    for var in ("ANTIGRAVITY_LS_ADDRESS", "ANTIGRAVITY_CSRF_TOKEN", "ANTIGRAVITY_CONVERSATION_ID",
                "CLAUDE_CODE_SESSION_ID", "AGP_DELEGATE_VIA", "AGP_DELEGATE_OWNER"):
        env.pop(var, None)
    env.update(
        AGP_AGY=FAKE_AGY,
        AGP_DELEGATE_NO_LAUNCH="1",
        AGP_DELEGATE_NO_SUPERVISOR="1",
        FAKE_AGY_LOG=LOG_FILE,
        FAKE_AGY_STATE=STATE_DIR,
    )
    env.update(extra)
    return env


def run_del(args, env=None, timeout=45, cwd=None):
    r = subprocess.run(
        [sys.executable, "-X", "utf8", DELEGATE] + list(args),
        env=env or base_env(),
        cwd=cwd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
    )
    return r.returncode, (r.stdout or "") + (r.stderr or ""), r.stdout or "", r.stderr or ""


def read_log():
    if not os.path.isfile(LOG_FILE):
        return []
    with open(LOG_FILE, encoding="utf-8") as f:
        return [json.loads(ln) for ln in f if ln.strip()]


def extract_id(text: str) -> str:
    m = re.search(r"\b([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})\b", text)
    return m.group(1) if m else ""


def load_record(tid: str) -> dict:
    with open(os.path.join(TASKS, tid + ".json"), encoding="utf-8") as f:
        return json.load(f)


# ── 1. Basic run --via cli --model fast, diff, result, list, flags ──
ws1 = make_git_repo("repo1")
rc, out, stdout, _ = run_del(["run", "--via", "cli", "--model", "fast", "--cwd", ws1, "Write hello.txt"])
tid1 = extract_id(out)
check("run --via cli --model fast exits 0", rc == 0, out)
check("report has ✅", "✅" in out, out)
check("report names Gemini 4 Hydrogen (Low)", "Gemini 4 Hydrogen (Low)" in out, out)
check("report lists command run", "python3 -m unittest" in out and "Commands it ran" in out, out)
check("report lists hello.txt in changed files", "A hello.txt" in out, out)
check("hello.txt was really written", os.path.isfile(os.path.join(ws1, "hello.txt")), ws1)

rc_d, out_d, _, _ = run_del(["diff", tid1, "--stat"])
check("diff <id> --stat shows A hello.txt", rc_d == 0 and "A hello.txt" in out_d, out_d)

rc_res, out_res, _, _ = run_del(["result", tid1])
check("result <id> exits 0 with report", rc_res == 0 and "✅" in out_res and "hello.txt" in out_res, out_res)

rc_ls, out_ls, _, _ = run_del(["list"])
check("list marks task as CLI", rc_ls == 0 and tid1[:8] in out_ls and "CLI" in out_ls, out_ls)

calls = read_log()
check("fake log has --mode accept-edits",
      bool(calls) and "--mode" in calls[-1]["argv"] and "accept-edits" in calls[-1]["argv"], calls)
check("fake log never has --dangerously-skip-permissions",
      all("--dangerously-skip-permissions" not in c["argv"] for c in calls), calls)

# ── 2. Brief with quotes, newline and Cyrillic arrives unchanged ──
ws2 = make_git_repo("repo2")
tricky_brief = 'Проверь "кавычки" и \'одинарные\'\nВторая строка с кириллицей: Привет!'
before_n = len(read_log())
rc, out, _, _ = run_del(["run", "--via", "cli", "--model", "fast", "--cwd", ws2, tricky_brief])
after_calls = read_log()[before_n:]
check("tricky brief exits 0", rc == 0, out)
check("brief with quotes, newline and Cyrillic arrives unchanged",
      bool(after_calls) and tricky_brief in after_calls[-1]["prompt"], after_calls)

# Windows: the CLI's auto-updater opens a console window (its update process gets a console of its own, however agy
# was started) — a turn's agy runs with it off, and `agy update` runs once a day without a window instead
user_set = os.environ.get("AGY_CLI_DISABLE_AUTO_UPDATE", "")
want = user_set or ("true" if os.name == "nt" else "")
calls = read_log()
check("a turn's agy runs with AGY_CLI_DISABLE_AUTO_UPDATE=true on Windows (a value the user set stays), as is elsewhere",
      bool(calls) and all(c.get("no_auto_update") == want for c in calls), [c.get("no_auto_update") for c in calls])
if os.name == "nt" and not user_set:
    upd_log = LOG_FILE + ".update"
    end = time.time() + 15
    while time.time() < end and not os.path.isfile(upd_log):
        time.sleep(0.2)
    time.sleep(0.5)
    with open(upd_log, encoding="utf-8") if os.path.isfile(upd_log) else open(os.devnull) as fh:
        updates = [json.loads(ln) for ln in fh if ln.strip()]
    check("… and `agy update` ran once for two turns (once a day), started by the turn runner",
          len(updates) == 1 and updates[0].get("argv") == ["update"], updates)

ws2s = make_git_repo("repo2s")
before_n = len(read_log())
rc, out, _, _ = run_del(["run", "--via", "cli", "--model", "fast", "--cwd", ws2s, tricky_brief],
                        env=base_env(AGP_AGY_STDIN="1"))
after_calls = read_log()[before_n:]
check("AGP_AGY_STDIN=1: the brief goes on stdin (--input-format stream-json, no -p) and arrives unchanged",
      rc == 0 and bool(after_calls) and "--input-format" in after_calls[-1]["argv"]
      and "-p" not in after_calls[-1]["argv"] and tricky_brief in after_calls[-1]["prompt"], (out, after_calls))

# ── 3. --via auto without a language server picks the CLI ──
ws3 = make_git_repo("repo3")
before_n = len(read_log())
rc, out, _, _ = run_del(["run", "--via", "auto", "--model", "fast", "--cwd", ws3, "Auto pick test"])
after_calls = read_log()[before_n:]
check("--via auto without LS picks CLI",
      rc == 0 and "Antigravity CLI" in out and len(after_calls) == 1, out)

# ── 4. --via cli with AGP_AGY pointing to a missing file → exit 1, clear message ──
missing_agy = os.path.join(SP, "does-not-exist-agy")
rc, out, _, _ = run_del(["run", "--via", "cli", "--model", "fast", "--cwd", ws3, "Missing binary"],
                        env=base_env(AGP_AGY=missing_agy))
check("missing AGP_AGY exits 1 with clear message",
      rc == 1 and ("can't run agy" in out.lower() or "no such file" in out.lower() or "not found" in out.lower()), out)

# ── 5. Unknown model → exit 1 with close matches ──
rc, out, _, _ = run_del(["run", "--via", "cli", "--model", "gemini-4-hydrogn-low", "--cwd", ws3, "Bad model"])
check("unknown model exits 1 with close matches",
      rc == 1 and "closest" in out.lower() and "gemini-4-hydrogen-low" in out, out)

# ── 6. Question → wait exit 4 + question text, reply → new call with --conversation + answer, wait exit 0 ──
ws6 = make_git_repo("repo6")
before_n = len(read_log())
rc, out, _, _ = run_del(["run", "--via", "cli", "--model", "fast", "--no-wait", "--cwd", ws6, "SCENARIO_QUESTION"])
tid6 = extract_id(out)
check("question task started", rc == 0 and bool(tid6), out)

rc_w, out_w, _, _ = run_del(["wait", tid6, "--timeout", "15"])
check("question wait exits 4 with question text", rc_w == 4 and "Which name?" in out_w, f"rc={rc_w}\n{out_w}")

rec6 = load_record(tid6)
cid6 = rec6.get("cid") or ""
check("question task recorded conversation id", bool(cid6), rec6)

before_reply = len(read_log())
rc_rep, out_rep, _, _ = run_del(["reply", tid6, "Keep it"])
check("reply exits 0", rc_rep == 0, out_rep)

rc_w2, out_w2, _, _ = run_del(["wait", tid6, "--timeout", "15"])
reply_calls = read_log()[before_reply:]
check("reply spawned new fake call with --conversation <cid> and answer",
      bool(reply_calls)
      and "--conversation" in reply_calls[-1]["argv"]
      and cid6 in reply_calls[-1]["argv"]
      and "Keep it" in reply_calls[-1]["prompt"],
      reply_calls)
check("wait after reply exits 0", rc_w2 == 0 and "✅" in out_w2, f"rc={rc_w2}\n{out_w2}")

# ── 7. Error with --retries 1 → resumed once with --conversation, succeeds ──
ws7 = make_git_repo("repo7")
before_n = len(read_log())
rc, out, _, _ = run_del(["run", "--via", "cli", "--model", "fast", "--retries", "1", "--cwd", ws7, "SCENARIO_ERROR"])
tid7 = extract_id(out)
err_calls = read_log()[before_n:]
check("error with --retries 1 succeeds after resume", rc == 0 and "✅" in out, f"rc={rc}\n{out}")
check("error with --retries 1 made 2 calls, second with --conversation",
      len(err_calls) == 2 and "--conversation" in err_calls[1]["argv"], err_calls)

# ── 8. Error with --retries 0 → wait exit 2 with «stopped by an error» ──
ws8 = make_git_repo("repo8")
rc, out, _, _ = run_del(["run", "--via", "cli", "--model", "fast", "--retries", "0", "--no-wait",
                         "--cwd", ws8, "SCENARIO_ERROR"])
tid8 = extract_id(out)
rc_w, out_w, _, _ = run_del(["wait", tid8, "--timeout", "15"])
check("error with --retries 0 wait exits 2 with stopped by an error",
      rc_w == 2 and "stopped by an error" in out_w, f"rc={rc_w}\n{out_w}")

# ── 9. --timeout 5 with SCENARIO_SLOW → exit 2 and «time limit» ──
ws9 = make_git_repo("repo9")
rc, out, _, _ = run_del(["run", "--via", "cli", "--model", "fast", "--retries", "0", "--timeout", "5",
                         "--cwd", ws9, "SCENARIO_SLOW"], timeout=30)
tid9 = extract_id(out)
check("SCENARIO_SLOW with --timeout 5 exits 2 and mentions time limit",
      rc == 2 and "time limit" in out.lower(), f"rc={rc}\n{out}")
if rc == 3 and tid9:
    rc9w, out9w, _, _ = run_del(["wait", tid9, "--timeout", "15"])
    check("SCENARIO_SLOW subsequent wait exits 2 and mentions time limit",
          rc9w == 2 and "time limit" in out9w.lower(), f"rc={rc9w}\n{out9w}")

# ── 10. Denied → exit 2 and denied action listed ──
ws10 = make_git_repo("repo10")
rc, out, _, _ = run_del(["run", "--via", "cli", "--model", "fast", "--retries", "0", "--cwd", ws10, "SCENARIO_DENIED"])
check("SCENARIO_DENIED exits 2 and lists denied action",
      rc == 2 and ("guard says no" in out or "Bash" in out) and "Not allowed" in out, f"rc={rc}\n{out}")

# ── 11. Crash → exit 2, «ended without a result» and boom ──
ws11 = make_git_repo("repo11")
rc, out, _, _ = run_del(["run", "--via", "cli", "--model", "fast", "--retries", "0", "--cwd", ws11, "SCENARIO_CRASH"])
check("SCENARIO_CRASH exits 2 with ended without a result and boom",
      rc == 2 and "ended without a result" in out and "boom" in out, f"rc={rc}\n{out}")

# ── 12. Huge (20000 text_delta events) → finishes, report fine ──
ws12 = make_git_repo("repo12")
rc, out, _, _ = run_del(["run", "--via", "cli", "--model", "fast", "--retries", "0", "--cwd", ws12, "SCENARIO_HUGE"])
check("SCENARIO_HUGE finishes with exit 0 and clean report",
      rc == 0 and "✅" in out and "hello.txt" in out, f"rc={rc}\n{out}")

# ── 13. send <id> "more" after done → new turn with --conversation ──
cid1 = load_record(tid1).get("cid") or ""
before_send = len(read_log())
rc_s, out_s, _, _ = run_del(["send", tid1, "more"])
send_calls = read_log()[before_send:]
check("send after done exits 0 with new turn using --conversation",
      rc_s == 0
      and bool(send_calls)
      and "--conversation" in send_calls[-1]["argv"]
      and cid1 in send_calls[-1]["argv"]
      and "more" in send_calls[-1]["prompt"],
      f"rc={rc_s}\ncalls={send_calls}\n{out_s}")

# ── 14. cancel on a SCENARIO_SLEEP=30 task → stopped, record canceled ──
ws14 = make_git_repo("repo14")
rc, out, _, _ = run_del(["run", "--via", "cli", "--model", "fast", "--no-wait",
                         "--cwd", ws14, "SCENARIO_SLEEP=30"])
tid14 = extract_id(out)
pid_file = os.path.join(TASKS, tid14 + ".cli", "turn-0.pid")
deadline = time.time() + 10.0
while time.time() < deadline and not os.path.exists(pid_file):
    time.sleep(0.1)
rc_c, out_c, _, _ = run_del(["cancel", tid14])
rec14 = load_record(tid14)
check("cancel stops running SCENARIO_SLEEP=30 task",
      rc_c == 0 and "Stopped Antigravity CLI task" in out_c, f"rc={rc_c}\n{out_c}")
check("canceled task record has state=canceled", rec14.get("state") == "canceled", rec14)

# ── 15. Two tasks in the same folder at once → each diff lists its own file + overlap note ──
ws15 = make_git_repo("repo15")
rc_a, out_a, _, _ = run_del(["run", "--via", "cli", "--model", "fast", "--no-wait",
                             "--cwd", ws15, "SCENARIO_SLEEP=2 SCENARIO_FILE=file_a.txt"])
tid_a = extract_id(out_a)
rc_b, out_b, _, _ = run_del(["run", "--via", "cli", "--model", "fast", "--no-wait",
                             "--cwd", ws15, "SCENARIO_SLEEP=2 SCENARIO_FILE=file_b.txt"])
tid_b = extract_id(out_b)
rc_wa, out_wa, _, _ = run_del(["wait", tid_a, "--timeout", "20"])
rc_wb, out_wb, _, _ = run_del(["wait", tid_b, "--timeout", "20"])
rc_da, out_da, _, _ = run_del(["diff", tid_a, "--stat"])
rc_db, out_db, _, _ = run_del(["diff", tid_b, "--stat"])
check("concurrent tasks both finish", rc_wa == 0 and rc_wb == 0, f"A={rc_wa} B={rc_wb}")
check("concurrent diff A lists file_a.txt and overlap note",
      "file_a.txt" in out_da and "other tasks in this folder changed meanwhile" in out_da, out_da)
check("concurrent diff B lists file_b.txt and overlap note",
      "file_b.txt" in out_db and "other tasks in this folder changed meanwhile" in out_db, out_db)

# ── 16. Non-git folder → diff lists new file with not-a-git-folder note ──
ws16 = os.path.realpath(os.path.join(SP, "nongit"))
os.makedirs(ws16, exist_ok=True)
with open(os.path.join(ws16, "existing.txt"), "w", encoding="utf-8") as f:
    f.write("before\n")
rc16, out16, _, _ = run_del(["run", "--via", "cli", "--model", "fast", "--cwd", ws16, "Non-git task"])
tid16 = extract_id(out16)
rc_d16, out_d16, _, _ = run_del(["diff", tid16, "--stat"])
check("non-git task finishes", rc16 == 0 and bool(tid16), out16)
check("non-git diff lists hello.txt with not-a-git-folder note",
      rc_d16 == 0 and "A hello.txt" in out_d16 and "not a git folder" in out_d16, out_d16)

# ── 17. Old-format record (no via) is treated as Desktop ──
sys.path.insert(0, SCRIPTS)
import delegate  # noqa: E402
check("legacy record without via is not CLI (delegate.agy_cli.is_cli({}) is False)",
      delegate.agy_cli.is_cli({}) is False and delegate.agy_cli.is_cli({"id": "old"}) is False,
      delegate.agy_cli.is_cli({}))

# ── 18. watch <id> prints one ✅ end line for a CLI task ──
ws18 = make_git_repo("repo18")
rc18, out18, _, _ = run_del(["run", "--via", "cli", "--model", "fast", "--no-wait",
                             "--cwd", ws18, "SCENARIO_SLEEP=1"])
tid18 = extract_id(out18)
rc_wt, out_wt, stdout_wt, _ = run_del(["watch", tid18, "--timeout", "15"])
ok_lines = [ln for ln in stdout_wt.splitlines() if "✅" in ln]
check("watch <id> prints one ✅ end line for a CLI task",
      rc_wt == 0 and len(ok_lines) == 1 and tid18[:8] in ok_lines[0], f"rc={rc_wt}\n{out_wt}")

# ── 19. watch --owner a doesn't take a task run with --owner b ──
ws19 = make_git_repo("repo19")
rc19, out19, _, _ = run_del(["run", "--via", "cli", "--model", "fast", "--no-wait",
                             "--owner", "b", "--cwd", ws19, "SCENARIO_SLEEP=2"], cwd=ws19)
tid19 = extract_id(out19)
rc_wa_own, out_wa_own, stdout_wa_own, _ = run_del(["watch", "--owner", "a", "--timeout", "5"], cwd=ws19)
check("watch --owner a does not take --owner b task",
      rc_wa_own == 0 and tid19[:8] not in stdout_wa_own and "No running Antigravity tasks" in stdout_wa_own,
      f"rc={rc_wa_own}\n{out_wa_own}")
rc_wb_own, out_wb_own, stdout_wb_own, _ = run_del(["watch", "--owner", "b", "--timeout", "15"], cwd=ws19)
check("watch --owner b takes its own task",
      rc_wb_own == 0 and "✅" in stdout_wb_own and tid19[:8] in stdout_wb_own,
      f"rc={rc_wb_own}\n{out_wb_own}")

# ── 20. An ask that went to the background while agy holds its events back still reaches watch and wait ──
# Seen live (CLI 1.5.22, Windows): the ask took 7 s and became a background task; agy put its result in the
# conversation's mailbox at once, but the turn's events after an earlier hung background command reached the event file
# only when agy exited at its print timeout, 26 minutes on — watch delivered nothing and wait didn't stop for it.
ws20 = make_git_repo("repo20")
rc20, out20, _, _ = run_del(["run", "--via", "cli", "--model", "fast", "--no-wait", "--cwd", ws20,
                             "SCENARIO_BG_QUESTION SCENARIO_HOLD=20"])
tid20 = extract_id(out20)
exit20 = os.path.join(TASKS, tid20 + ".cli", "turn-0.exit")
rc_wt20, out_wt20, stdout_wt20, _ = run_del(["watch", tid20, "--follow", "--timeout", "6"],
                                            env=base_env(AGP_DELEGATE_WATCH_POLL="1"))
held20 = not os.path.exists(exit20)
asks20 = [ln for ln in stdout_wt20.splitlines() if ln.startswith("❓")]
check("watch --follow: a CLI question from agy's mailbox arrives as one numbered ❓ event",
      rc20 == 0 and len(asks20) == 1 and asks20[0].startswith(f"❓ #1 Antigravity task {tid20[:8]} asks you")
      and "Which name, in the background?" in stdout_wt20, f"rc={rc20}/{rc_wt20}\n{out20}\n{out_wt20}")
check("…while agy still held the turn's events back (the turn hadn't ended)", held20, out_wt20)
rc_wq20, out_wq20, _, _ = run_del(["wait", tid20, "--timeout", "5"])
check("wait exits 4 with the question while the turn still runs",
      rc_wq20 == 4 and "Which name, in the background?" in out_wq20 and not os.path.exists(exit20),
      f"rc={rc_wq20}\n{out_wq20}")
deadline = time.time() + 40
while time.time() < deadline and not os.path.exists(exit20):
    time.sleep(0.2)
rc_wa20, out_wa20, stdout_wa20, _ = run_del(["watch", tid20, "--timeout", "3"], env=base_env(AGP_DELEGATE_WATCH_POLL="1"))
asked20 = [m for m in load_record(tid20).get("chat") or [] if m.get("kind") == "question"]
check("the held events come at the end: the question is kept once and no watch tells it again",
      os.path.exists(exit20) and "❓" not in stdout_wa20 and [m["id"] for m in asked20] == ["bd123456"],
      f"{out_wa20}\n{asked20}")
rc_we20, out_we20, _, _ = run_del(["wait", tid20, "--timeout", "5"])
check("after agy's print timeout the task still waits for the answer: wait exits 4",
      rc_we20 == 4 and "Which name, in the background?" in out_we20, f"rc={rc_we20}\n{out_we20}")

# the mailbox takes only the agent's own ask/tell of this turn in this conversation
box_task = {"id": "box-cli-0000", "cid": "0b0c0d0e-1111-4222-8333-444455556666", "turns": [{"n": 0, "at": time.time()}]}
box = os.path.join(HOME, ".gemini", "antigravity-cli", "brain", box_task["cid"], ".system_generated", "messages")
os.makedirs(box, exist_ok=True)


def mail(name, line, mid, conv=None, age=0.0):
    wire = json.dumps({"to_claude_code": "question", "id": mid, "text": f"From {name}?"})
    path = os.path.join(box, name + ".json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump({"sender": f"{box_task['cid']}/task-7", "content": f"Task id finished with result:\r\nCommand "
                   f"exited with code 0.\r\n\r\nCommand output:\r\n{wire}\r\n", "sourceMetadata": {"tool": {
                       "conversationId": conv or box_task["cid"], "stepIndex": 7, "toolCall": {
                           "name": "run_command", "argumentsJson": json.dumps({"CommandLine": line})}}}}, f)
    if age:
        os.utime(path, (time.time() - age, time.time() - age))


mail("ask", 'python3 "/x/delegate.py" ask "From ask?"', "a1a1a1a1")
mail("tests", "pytest -q", "b2b2b2b2")  # prints a wire-like line, but isn't the agent talking
mail("old", 'python3 "/x/delegate.py" ask "From old?"', "c3c3c3c3", age=3600)
mail("other", 'python3 "/x/delegate.py" ask "From other?"', "d4d4d4d4", conv="9f9f9f9f-0000-4000-8000-000000000000")
with open(os.path.join(box, "read.json"), "w", encoding="utf-8") as f:
    json.dump({"ask": True}, f)
got = delegate.agy_cli.mailbox(box_task, 0)
check("mailbox: only this turn's ask/tell of this conversation, at its step",
      [(m["id"], m["kind"], m["text"], m["step"]) for m in got] == [("a1a1a1a1", "question", "From ask?", 7)], got)

# the report of a turn: a repeated report once, a short note after the Stop check under the full report, a single
# report as before — Desktop's steps and the CLI's events alike
REPORT = "✅ Empty passwords are rejected now; all 14 tests pass.\n\n- `app/forms.py` — a check in `clean()`\n- `pytest -q` → 14 passed"
AGAIN = "✅ Empty passwords are rejected now; all 14 tests pass.\n\n- `app/forms.py` — a check in clean()\n- `pytest -q` → 14 passed."
NOTE = "Checked again: the 14 tests ran after the last edit."
HOOK_TEXT = "Antigravity Plus: before you finish, check the numbers in your report"
pstep = lambda text: {"type": "CORTEX_STEP_TYPE_PLANNER_RESPONSE", "plannerResponse": {"response": text}}
sysstep = {"type": "CORTEX_STEP_TYPE_SYSTEM_MESSAGE", "systemMessage": {"content": HOOK_TEXT}}
user = {"type": "CORTEX_STEP_TYPE_USER_INPUT"}
got = delegate.assemble_report(delegate.turn_messages([user, pstep("Looking at forms.py"), pstep(REPORT), sysstep,
                                                       pstep(AGAIN)], 0))
check("report: a near-repeat after the Stop check → only the later copy, no hook text", got == AGAIN, got)
got = delegate.assemble_report(delegate.turn_messages([user, pstep(REPORT), sysstep, pstep(NOTE)], 0))
check("report: a short note after the Stop check → the full report, the note below it",
      got.startswith(REPORT) and got.endswith(delegate.CLARIFIED + NOTE) and HOOK_TEXT not in got, got)
got = delegate.assemble_report(delegate.turn_messages([pstep("old turn's report"), user, pstep("Working…"),
                                                       pstep(REPORT)], 0))
check("report: a single report as before; what came before the last message to the agent stays out", got == REPORT, got)
got = delegate.assemble_report(delegate.turn_messages([user, pstep(REPORT), pstep(NOTE)], 0))
check("report: a short note after a ✅ report (even without a hook) goes under «Then it added:»",
      got.startswith(REPORT) and "Then it added:" in got and got.endswith(NOTE), got)
long_no_verdict = "Detailed analysis of the issue:\n- Finding 1\n- Finding 2\n- Finding 3\n- Finding 4"
got = delegate.assemble_report(delegate.turn_messages([user, pstep("Looking…"), pstep(long_no_verdict),
                                                       pstep("Checked.")], 0))
check("report: without ✅/⚠️/⛔, picks the last long message and puts trailing note under «Then it added:»",
      got.startswith(long_no_verdict) and "Then it added: Checked." in got, got)
got = delegate.assemble_report(delegate.turn_messages([user, pstep("Working…"), pstep("All set.")], 0))
check("report: when all messages are short without verdict, picks the last one", got == "All set.", got)
ev = lambda k, **b: json.dumps({"event": k, k: b})
fake_task = {"id": "rep-cli-0000", "turns": [{"n": 0, "at": 0}], "turn": 0}
os.makedirs(delegate.agy_cli.folder(fake_task), exist_ok=True)
with open(delegate.agy_cli.turn_path(fake_task, 0, "ndjson"), "w", encoding="utf-8") as f:
    f.write("\n".join([ev("init"), ev("step_update", step_index=0, state="DONE", step_type="user_input"),
                       ev("step_update", step_index=2, state="ACTIVE", step_type="agent_response", text_delta=REPORT[:20]),
                       ev("step_update", step_index=2, state="DONE", step_type="agent_response", text_delta=REPORT[20:]),
                       ev("step_update", step_index=3, state="DONE", step_type="system_message"),
                       ev("step_update", step_index=4, state="DONE", step_type="agent_response", text_delta=NOTE),
                       ev("result", status="SUCCESS", response=NOTE)]) + "\n")
open(delegate.agy_cli.turn_path(fake_task, 0, "exit"), "w").write('{"code": 0, "reason": ""}')
got = delegate.agy_cli.report_text(fake_task)
check("report (CLI events): the full report with the note after the Stop check, not the note alone",
      got.startswith(REPORT) and got.endswith(delegate.CLARIFIED + NOTE), got)

# ── 21. --via accepted by all subcommands, record wins on mismatch with a warning ──
rc_wc, out_wc, _, _ = run_del(["wait", "--via", "cli", tid1, "--timeout", "5"])
check("wait --via cli <cli-id> succeeds silently", rc_wc == 0 and "ignoring --via" not in out_wc, out_wc)
rc_wd, out_wd, _, _ = run_del(["wait", "--via", "desktop", tid1, "--timeout", "5"])
check("wait --via desktop <cli-id>: record wins with one-line warning",
      rc_wd == 0 and "ignoring --via desktop" in out_wd and "✅" in out_wd, out_wd)
rc_rc, out_rc, _, _ = run_del(["result", "--via", "desktop", tid1])
check("result --via desktop <cli-id>: record wins with warning",
      rc_rc == 0 and "ignoring --via desktop" in out_rc and "✅" in out_rc, out_rc)
rc_dc, out_dc, _, _ = run_del(["diff", "--via", "desktop", tid1, "--stat"])
check("diff --via desktop <cli-id>: record wins with warning",
      rc_dc == 0 and "ignoring --via desktop" in out_dc and "A hello.txt" in out_dc, out_dc)
rc_cc, out_cc, _, _ = run_del(["cancel", "--via", "desktop", tid1])
check("cancel --via desktop <cli-id>: record wins with warning",
      rc_cc == 0 and "ignoring --via desktop" in out_cc, out_cc)
rc_lc, out_lc, _, _ = run_del(["list", "--via", "cli", "--limit", "50"])
check("list --via cli succeeds", rc_lc == 0 and tid1[:8] in out_lc, out_lc)
rc_wac, out_wac, _, _ = run_del(["watch", "--via", "cli", tid1, "--timeout", "3"])
check("watch --via cli <cli-id> succeeds", rc_wac == 0, out_wac)
rc_wkc, out_wkc, _, _ = run_del(["wake", "--via", "cli"])
check("wake --via cli says CLI needs no wake", rc_wkc == 0 and "needs no wake" in out_wkc, out_wkc)

# ── 22. settings --via and settings --no-launch ──
clean_env = base_env()
clean_env.pop("AGP_DELEGATE_NO_LAUNCH", None)
rc_s0, out_s0, _, _ = run_del(["settings"], env=clean_env)
check("settings without flags shows via and no-launch defaults",
      rc_s0 == 0 and "via auto:" in out_s0 and "no-launch off:" in out_s0, out_s0)
rc_s1, out_s1, _, _ = run_del(["settings", "--via", "desktop", "--no-launch", "on"], env=clean_env)
check("settings --via desktop --no-launch on saves and prints both",
      rc_s1 == 0 and "Saved." in out_s1 and "via desktop:" in out_s1 and "no-launch on:" in out_s1, out_s1)
# choose_via() reads saved settings after flag and AGP_DELEGATE_VIA
old_agy_env = os.environ.get("AGP_AGY")
old_via_env = os.environ.get("AGP_DELEGATE_VIA")
os.environ["AGP_AGY"] = FAKE_AGY
os.environ.pop("AGP_DELEGATE_VIA", None)
try:
    check("choose_via() uses saved settings --via desktop", delegate.choose_via() == "desktop", delegate.choose_via())
    os.environ["AGP_DELEGATE_VIA"] = "cli"
    check("AGP_DELEGATE_VIA overrides saved settings --via", delegate.choose_via() == "cli", delegate.choose_via())
    check("explicit --via arg overrides AGP_DELEGATE_VIA", delegate.choose_via("desktop") == "desktop")
finally:
    if old_agy_env is None:
        os.environ.pop("AGP_AGY", None)
    else:
        os.environ["AGP_AGY"] = old_agy_env
    if old_via_env is None:
        os.environ.pop("AGP_DELEGATE_VIA", None)
    else:
        os.environ["AGP_DELEGATE_VIA"] = old_via_env

rc_wk_off, out_wk_off, _, _ = run_del(["wake", "--timeout", "3"], env=clean_env)
check("wake with settings --no-launch on refuses without launching Desktop",
      rc_wk_off == 1 and "disabled by settings" in out_wk_off, out_wk_off)
rc_run_off, out_run_off, _, _ = run_del(["run", "--via", "desktop", "--cwd", ws1, "Should not launch"], env=clean_env)
check("run --via desktop with settings --no-launch on refuses without launching",
      rc_run_off == 1 and "disabled by settings" in out_run_off, out_run_off)
# old Desktop task record also refuses to launch Desktop when no-launch is on
old_desk_id = "11112222-3333-4444-5555-666677778888"
with open(os.path.join(TASKS, old_desk_id + ".json"), "w", encoding="utf-8") as f:
    json.dump({"id": old_desk_id, "via": "desktop", "state": "running", "cwd": ws1, "started": time.time(),
               "model": "fast", "label": "Gemini 4 Hydrogen (Low)", "title": "Old desktop"}, f)
rc_old_off, out_old_off, _, _ = run_del(["result", old_desk_id], env=clean_env)
check("old Desktop task with settings --no-launch on refuses without launching",
      rc_old_off == 1 and "disabled by settings" in out_old_off, out_old_off)
rc_s2, out_s2, _, _ = run_del(["settings", "--via", "auto", "--no-launch", "off"], env=clean_env)
check("settings --via auto --no-launch off restores defaults",
      rc_s2 == 0 and "via auto:" in out_s2 and "no-launch off:" in out_s2, out_s2)

# ── 23. enqueue() keeps owner at root; watch --owner and list --owner see queued tasks ──
q_alpha = delegate.enqueue({"brief": "Alpha queued job", "model": "fast", "cwd": ws1, "owner": "alpha",
                            "via": "cli", "max_parallel": 1, "claude_session": "sess-owner-q"})
q_beta = delegate.enqueue({"brief": "Beta queued job", "model": "fast", "cwd": ws1, "owner": "beta",
                           "via": "cli", "max_parallel": 1, "claude_session": "sess-owner-q"})
check("enqueue() stores owner at root of queued record",
      load_record(q_alpha["id"]).get("owner") == "alpha", load_record(q_alpha["id"]))
old_sess = os.environ.get("CLAUDE_CODE_SESSION_ID")
os.environ["CLAUDE_CODE_SESSION_ID"] = "sess-owner-q"
try:
    w_alpha = [t["id"] for t in delegate.watched([], "alpha")]
    check("watched(..., 'alpha') includes alpha's queued task and not beta's",
          q_alpha["id"] in w_alpha and q_beta["id"] not in w_alpha, w_alpha)
finally:
    if old_sess is None:
        os.environ.pop("CLAUDE_CODE_SESSION_ID", None)
    else:
        os.environ["CLAUDE_CODE_SESSION_ID"] = old_sess

rc_la, out_la, _, _ = run_del(["list", "--owner", "alpha"])
check("list --owner alpha shows alpha's queued task only",
      rc_la == 0 and q_alpha["id"] in out_la and q_beta["id"] not in out_la and tid1[:8] not in out_la, out_la)
rc_ln, out_ln, _, _ = run_del(["list", "--owner", "nobody"])
check("list --owner nobody says no tasks for that owner",
      rc_ln == 0 and "No delegated tasks for owner nobody" in out_ln, out_ln)

# ── 24. Piece 2: report assembly (CLI), --all, --turn N, --out FILE, line-boundary truncation ──
mt_id = "24242424-aaaa-4bbb-8ccc-242424242424"
long_body = "\n\n".join(f"Section {i}:\n" + "\n".join(f"item {i}.{j} value" for j in range(1, 6)) for i in range(1, 45))
turn2_report = "✅ Turn 2 finished cleanly.\n\n" + long_body
mt_task = {"id": mt_id, "via": "cli", "state": "done", "cwd": ws1, "started": time.time() - 30,
           "model": "fast", "label": "Gemini 4 Hydrogen (Low)", "title": "Multi-turn report test",
           "turn": delegate.agy_cli.BASE, "turns": [{"n": 0, "at": time.time() - 30, "kind": "brief"},
                                                    {"n": 1, "at": time.time() - 10, "kind": "follow-up"}]}
os.makedirs(delegate.agy_cli.folder(mt_task), exist_ok=True)
with open(os.path.join(TASKS, mt_id + ".json"), "w", encoding="utf-8") as f:
    json.dump(mt_task, f)
with open(delegate.agy_cli.turn_path(mt_task, 0, "ndjson"), "w", encoding="utf-8") as f:
    f.write("\n".join([ev("init"), ev("step_update", step_index=0, state="DONE", step_type="user_input"),
                       ev("step_update", step_index=1, state="DONE", step_type="agent_response",
                          text_delta="✅ Turn 1 done."),
                       ev("result", status="SUCCESS", response="✅ Turn 1 done.")]) + "\n")
open(delegate.agy_cli.turn_path(mt_task, 0, "exit"), "w", encoding="utf-8").write('{"code": 0, "reason": ""}')
with open(delegate.agy_cli.turn_path(mt_task, 1, "ndjson"), "w", encoding="utf-8") as f:
    f.write("\n".join([ev("init"), ev("step_update", step_index=0, state="DONE", step_type="user_input"),
                       ev("step_update", step_index=1, state="DONE", step_type="agent_response",
                          text_delta="Checking files…"),
                       ev("step_update", step_index=2, state="DONE", step_type="agent_response",
                          text_delta=turn2_report),
                       ev("step_update", step_index=3, state="DONE", step_type="agent_response",
                          text_delta="Short follow-up note."),
                       ev("result", status="SUCCESS", response="Short follow-up note.")]) + "\n")
open(delegate.agy_cli.turn_path(mt_task, 1, "exit"), "w", encoding="utf-8").write('{"code": 0, "reason": ""}')

rc_mt, out_mt, _, _ = run_del(["result", mt_id])
check("result shows total turns (Turn 2 of 2) and truncates on line boundary with remaining lines",
      rc_mt == 0 and "Turn 2 of 2" in out_mt and "✅ Turn 2 finished cleanly." in out_mt
      and re.search(r"… \d+ more lines? — delegate\.py result 24242424 --full", out_mt) is not None, out_mt)
# Verify truncation did not cut mid-line
cut_line = [ln for ln in out_mt.splitlines() if ln.startswith("… ") and "--full" in ln]
cut_idx = out_mt.splitlines().index(cut_line[0]) if cut_line else -1
prev_line = out_mt.splitlines()[cut_idx - 1] if cut_idx > 0 else ""
check("truncation cuts on a complete line (not mid-line)",
      bool(prev_line) and (prev_line.endswith("value") or prev_line.endswith(":")), prev_line)

rc_mt_full, out_mt_full, _, _ = run_del(["result", mt_id, "--full"])
check("result --full keeps full ✅ report AND appends trailing note under «Then it added:»",
      rc_mt_full == 0 and "Section 44:" in out_mt_full and "Then it added: Short follow-up note." in out_mt_full,
      out_mt_full[-500:])

rc_mt_all, out_mt_all, _, _ = run_del(["result", mt_id, "--all"])
check("result --all shows all agent messages of the turn in order",
      rc_mt_all == 0 and "Checking files…" in out_mt_all and "✅ Turn 2 finished cleanly." in out_mt_all
      and "Short follow-up note." in out_mt_all
      and out_mt_all.index("Checking files…") < out_mt_all.index("✅ Turn 2 finished cleanly.")
      < out_mt_all.index("Short follow-up note."), out_mt_all[:600])

rc_mt_t1, out_mt_t1, _, _ = run_del(["result", mt_id, "--turn", "1"])
check("result --turn 1 shows turn 1 report and Turn 1 of 2",
      rc_mt_t1 == 0 and "Turn 1 of 2" in out_mt_t1 and "✅ Turn 1 done." in out_mt_t1
      and "Turn 2 finished" not in out_mt_t1, out_mt_t1)

rc_mt_t9, out_mt_t9, _, _ = run_del(["result", mt_id, "--turn", "9"])
check("result --turn 9 out of range fails clearly",
      rc_mt_t9 == 1 and "turn 9 doesn't exist" in out_mt_t9 and "2 turns" in out_mt_t9, out_mt_t9)

out_file = os.path.join(SP, "reports", "mt_report.txt")
rc_mt_out, out_mt_out, _, _ = run_del(["result", mt_id, "--out", out_file])
saved_txt = open(out_file, encoding="utf-8").read() if os.path.isfile(out_file) else ""
check("result --out FILE writes full report to file and prints path + first lines",
      rc_mt_out == 0 and out_file in out_mt_out and "more lines in" in out_mt_out
      and len(out_mt_out) < 1200 and "Section 44:" in saved_txt
      and "Then it added: Short follow-up note." in saved_txt, f"stdout:\n{out_mt_out}\nsaved len={len(saved_txt)}")

# truncate_report unit check: prefers section boundary (\n\n) over mid-section line
sec_text = "Section 1\n" + "a" * 70 + "\n\nSection 2\n" + "b" * 20 + "\n" + "c" * 20
trunc = delegate.truncate_report(sec_text, "abcd1234", limit=100)
check("truncate_report prefers section boundary and counts remaining lines accurately",
      trunc.startswith("Section 1\n" + "a" * 70 + "\n… 3 more lines — delegate.py result abcd1234 --full"), trunc)

# ── 25. Piece 3: agent-touched files vs folder changes, --all-changes, directory diff, outside cwd ──
# 25a. Read-only CLI task with a concurrent unrelated edit in the folder
ws25a = make_git_repo("repo25a")
rc_ro, out_ro, _, _ = run_del(["run", "--via", "cli", "--model", "fast", "--no-wait",
                               "--cwd", ws25a, "SCENARIO_READONLY SCENARIO_SLEEP=1"])
tid_ro = extract_id(out_ro)
with open(os.path.join(ws25a, "parallel_edit.py"), "w", encoding="utf-8") as f:
    f.write("other_agent = True\n")
rc_ro_w, out_ro_w, _, _ = run_del(["wait", tid_ro, "--timeout", "20"])
check("read-only CLI task reports «It changed no files.» and lists folder edit separately",
      rc_ro_w == 0 and "It changed no files." in out_ro_w
      and "Also changed in the folder meanwhile, not by it: 1 file (parallel_edit.py)" in out_ro_w, out_ro_w)
rc_ro_d, out_ro_d, _, _ = run_del(["diff", tid_ro, "--stat"])
check("diff on read-only CLI task excludes unrelated file and hints --all-changes",
      rc_ro_d == 0 and "No file changes by this task's tools" in out_ro_d and "--all-changes" in out_ro_d, out_ro_d)
rc_ro_da, out_ro_da, _, _ = run_del(["diff", tid_ro, "--all-changes", "--stat"])
check("diff --all-changes includes the unrelated folder change",
      rc_ro_da == 0 and "A parallel_edit.py" in out_ro_da, out_ro_da)

# 25b. CLI task that writes sub/agent_file.py + file outside cwd, while stranger.txt also appears in folder
ws25b = make_git_repo("repo25b")
outside_file = os.path.realpath(os.path.join(SP, "outside_notes.txt"))
rc_25b, out_25b, _, _ = run_del(["run", "--via", "cli", "--model", "fast", "--no-wait", "--cwd", ws25b,
                                 f"SCENARIO_FILE=sub/agent_file.py SCENARIO_OUTSIDE={outside_file} SCENARIO_SLEEP=1"])
tid_25b = extract_id(out_25b)
with open(os.path.join(ws25b, "stranger.txt"), "w", encoding="utf-8") as f:
    f.write("not touched by agent\n")
rc_25b_w, out_25b_w, _, _ = run_del(["wait", tid_25b, "--timeout", "20"])
check("CLI report separates agent's file, outside-folder file, and unrelated folder change",
      rc_25b_w == 0 and "Files it changed (+added −removed lines):" in out_25b_w
      and "A sub/agent_file.py" in out_25b_w
      and f"Outside the folder: {outside_file}" in out_25b_w
      and "Also changed in the folder while it worked — by its commands or by other programs: 1 file (stranger.txt)" in out_25b_w, out_25b_w)
rc_d_own, out_d_own, _, _ = run_del(["diff", tid_25b, "--stat"])
check("diff by default shows only agent's file (not stranger.txt)",
      rc_d_own == 0 and "A sub/agent_file.py" in out_d_own and "stranger.txt" not in out_d_own, out_d_own)
rc_d_all, out_d_all, _, _ = run_del(["diff", tid_25b, "--all-changes", "--stat"])
check("diff --all-changes shows both agent's file and stranger.txt",
      rc_d_all == 0 and "A sub/agent_file.py" in out_d_all and "A stranger.txt" in out_d_all, out_d_all)
rc_d_dir1, out_d_dir1, _, _ = run_del(["diff", tid_25b, "sub", "--stat"])
rc_d_dir2, out_d_dir2, _, _ = run_del(["diff", tid_25b, "sub/", "--stat"])
rc_d_miss, out_d_miss, _, _ = run_del(["diff", tid_25b, "su", "--stat"])
check("diff <id> <dir> matches directory prefix with and without trailing '/' (and not partial name)",
      rc_d_dir1 == 0 and "A sub/agent_file.py" in out_d_dir1
      and rc_d_dir2 == 0 and "A sub/agent_file.py" in out_d_dir2
      and rc_d_miss == 0 and "No file changes" in out_d_miss, f"{out_d_dir1}\n---\n{out_d_dir2}\n---\n{out_d_miss}")

# 25c. Amendment to Piece 3: agent modifies a file via run_command (no write_file)
ws25c = make_git_repo("repo25c")
rc_25c, out_25c, _, _ = run_del(["run", "--via", "cli", "--model", "fast", "--cwd", ws25c, "SCENARIO_CMD_EDIT"])
check("CLI task editing a file via run_command says «by its commands or by other programs»",
      rc_25c == 0 and "It changed no files." in out_25c
      and "Also changed in the folder while it worked — by its commands or by other programs: 1 file (generated.txt)" in out_25c,
      out_25c)

# ── 26. Piece 4: --no-claude, Desktop quota snapshot in CLI, summed cost & time across turns ──
# 26a. --no-claude on run and settings
rc_nc_dry, out_nc_dry, _, _ = run_del(["run", "--via", "cli", "--model", "fast", "--no-claude", "--dry-run", "--cwd", ws1, "Check"])
check("run --no-claude --dry-run notes Claude excluded",
      rc_nc_dry == 0 and "Claude excluded (--no-claude)" in out_nc_dry, out_nc_dry)
rc_nc_exp, out_nc_exp, _, _ = run_del(["run", "--via", "cli", "--model", "claude", "--no-claude", "--dry-run", "--cwd", ws1, "Check"])
check("run --no-claude --model claude still works with a warning",
      rc_nc_exp == 0 and "⚠ --no-claude is on" in out_nc_exp, out_nc_exp)
rc_nc_id, out_nc_id, _, _ = run_del(["run", "--via", "cli", "--model", "claude-sonnet-5-5-low", "--no-claude", "--dry-run", "--cwd", ws1, "Check"])
check("run --no-claude --model claude-… still works with a warning",
      rc_nc_id == 0 and "⚠ --no-claude is on" in out_nc_id and "Claude Sonnet" in out_nc_id, out_nc_id)
# When Gemini quota is exhausted: without --no-claude falls back to Claude; with --no-claude fails clearly
ms_test = [
    {"id": "gemini-4-hydrogen-low", "label": "Gemini 4 Hydrogen (Low)", "left": 0.0, "reset": "", "enum": "", "tag": "", "note": ""},
    {"id": "claude-sonnet-5-5-low", "label": "Claude Sonnet 5.5 (Low)", "left": 0.8, "reset": "", "enum": "", "tag": "", "note": ""},
]
picked_fb, _, _ = delegate.pick("fast", ms_test, "", [], no_claude=False)
check("without --no-claude, exhausted Gemini falls back to Claude", picked_fb["id"] == "claude-sonnet-5-5-low", picked_fb)
nc_failed = ""
try:
    delegate.pick("fast", ms_test, "", [], no_claude=True)
except delegate.Failure as e:
    nc_failed = str(e)
check("with --no-claude, exhausted Gemini fails with explanation instead of falling back to Claude",
      "no non-Claude model" in nc_failed and "Claude models were skipped" in nc_failed, nc_failed)
rc_ncs1, out_ncs1, _, _ = run_del(["settings", "--no-claude", "on"])
check("settings --no-claude on saves and displays", rc_ncs1 == 0 and "no-claude on:" in out_ncs1, out_ncs1)
rc_ncs0, out_ncs0, _, _ = run_del(["settings", "--no-claude", "off"])
check("settings --no-claude off restores", rc_ncs0 == 0 and "no-claude off:" in out_ncs0, out_ncs0)

# 26b. Desktop quota snapshot in CLI mode: absent, fresh, stale
snap_path = delegate.QUOTA_SNAPSHOT
if os.path.exists(snap_path):
    os.remove(snap_path)
rc_b0, out_b0, _, _ = run_del(["budget", "--via", "cli"])
check("CLI budget without snapshot shows standard CLI_QUOTA message",
      rc_b0 == 0 and "shows its quotas only to its own status line" in out_b0, out_b0)
sample_groups = [{"name": "Gemini", "models": ["gemini 4 hydrogen", "gemini 4 neon"],
                  "buckets": {"weekly": {"left": 0.82, "reset": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() + 3 * 86400)), "disabled": False}}}]
with open(snap_path, "w", encoding="utf-8") as f:
    json.dump({"at": time.time() - 7200, "groups": sample_groups}, f)
rc_b1, out_b1, _, _ = run_del(["budget", "--via", "cli"])
rc_m1, out_m1, _, _ = run_del(["models", "--via", "cli"])
check("CLI budget/models with fresh Desktop snapshot shows quota and age (not stale)",
      rc_b1 == 0 and "Quota as of" in out_b1 and "from Antigravity Desktop" in out_b1
      and "— stale" not in out_b1 and "Antigravity «Gemini»" in out_b1
      and rc_m1 == 0 and "Quota as of" in out_m1 and "— stale" not in out_m1, f"{out_b1}\n---\n{out_m1}")
with open(snap_path, "w", encoding="utf-8") as f:
    json.dump({"at": time.time() - 30 * 3600, "groups": sample_groups}, f)
rc_b2, out_b2, _, _ = run_del(["budget", "--via", "cli"])
check("CLI budget with stale (>24h) Desktop snapshot marks it stale",
      rc_b2 == 0 and "Quota as of" in out_b2 and "— stale" in out_b2, out_b2)
os.remove(snap_path)

# 26c. Total cost & time summed across all turns in result (CLI)
sum_id = "26262626-aaaa-4bbb-8ccc-262626262626"
sum_task = {"id": sum_id, "via": "cli", "state": "done", "cwd": ws1, "started": time.time() - 60,
            "model": "gemini-4-hydrogen-low", "label": "Gemini 4 Hydrogen (Low)", "title": "Multi-turn cost sum",
            "turn": delegate.agy_cli.BASE, "turns": [{"n": 0, "at": time.time() - 60, "kind": "brief"},
                                                     {"n": 1, "at": time.time() - 30, "kind": "follow-up"}]}
os.makedirs(delegate.agy_cli.folder(sum_task), exist_ok=True)
with open(os.path.join(TASKS, sum_id + ".json"), "w", encoding="utf-8") as f:
    json.dump(sum_task, f)
u1 = {"input_tokens": 20000, "output_tokens": 1000, "cache_read_tokens": 5000}
u2 = {"input_tokens": 30000, "output_tokens": 2000, "cache_read_tokens": 15000}
with open(delegate.agy_cli.turn_path(sum_task, 0, "ndjson"), "w", encoding="utf-8") as f:
    f.write("\n".join([ev("init"), ev("step_update", step_index=1, state="DONE", step_type="agent_response",
                          text_delta="✅ Turn 1 done.", usage=u1),
                       ev("result", status="SUCCESS", response="✅ Turn 1 done.", duration_seconds=12.0, usage=u1)]) + "\n")
open(delegate.agy_cli.turn_path(sum_task, 0, "exit"), "w", encoding="utf-8").write('{"code": 0, "reason": ""}')
with open(delegate.agy_cli.turn_path(sum_task, 1, "ndjson"), "w", encoding="utf-8") as f:
    f.write("\n".join([ev("init"), ev("step_update", step_index=1, state="DONE", step_type="agent_response",
                          text_delta="✅ Turn 2 done.", usage=u2),
                       ev("result", status="SUCCESS", response="✅ Turn 2 done.", duration_seconds=25.0, usage=u2)]) + "\n")
open(delegate.agy_cli.turn_path(sum_task, 1, "exit"), "w", encoding="utf-8").write('{"code": 0, "reason": ""}')
rc_sum, out_sum, _, _ = run_del(["result", sum_id])
check("result sums calls, tokens, cost and time across all turns (12s+25s=37s, 2 calls)",
      rc_sum == 0 and "in 37 s" in out_sum and "2 model calls" in out_sum
      and "(total across 2 turns)" in out_sum, out_sum)

# ── 27. Piece 5: honest command outcomes (noisy exit-0, rg/grep exit-1) and brief rules ──
xcode_noisy = "Command output:\nFoo.swift:12: warning: unused var\nerror: transient warning exit code 0\n** BUILD SUCCEEDED **\n"
out_xc = delegate.outcome(xcode_noisy, 0, "xcodebuild build")
check("outcome(code=0) prefers ** BUILD SUCCEEDED ** over noisy error line",
      out_xc == "** BUILD SUCCEEDED **", out_xc)
gradle_noisy = "Command output:\nerror: noisy log line\nBUILD SUCCESSFUL in 4s\n"
out_gr = delegate.outcome(gradle_noisy, 0, "./gradlew test")
check("outcome(code=0) prefers BUILD SUCCESSFUL over noisy error line",
      out_gr == "BUILD SUCCESSFUL in 4s", out_gr)
pytest_noisy = "Command output:\nERROR: expected error in test_bad_input\n14 passed in 0.4s\n"
out_pt = delegate.outcome(pytest_noisy, 0, "pytest -q")
check("outcome(code=0) prefers N passed over noisy ERROR line",
      "14 passed" in out_pt and "ERROR:" not in out_pt, out_pt)
out_rg = delegate.outcome("Command exited with code 1.\n\nCommand output:\n", 1, 'rg -n "browser" src/')
fmt_rg = delegate.format_command({"line": 'rg -n "browser" src/', "code": 1, "out": out_rg})
check("rg exit 1 with empty output → «no matches» and neutral mark (not ✗)",
      out_rg == "no matches" and "· rg -n" in fmt_rg and "✗" not in fmt_rg and "no matches" in fmt_rg, fmt_rg)
out_rg_real = delegate.outcome("Created At: 2026-12-03T10:00:00Z\nCompleted At: 2026-12-03T10:00:01Z\nCommand exited with code 1.\n\nNo output from the command.\n", 1, 'rg -n "foo|bar" src/')
check("rg with quoted alternation | and Antigravity «No output from the command.» → «no matches»",
      out_rg_real == "no matches", out_rg_real)
out_gg = delegate.outcome("Command output:\n", 1, "git grep missing_sym")
check("git grep exit 1 with empty output → «no matches»", out_gg == "no matches", out_gg)
out_rg_err = delegate.outcome("Command output:\nrg: no such file\n", 1, "rg foo missing.py")
fmt_rg_err = delegate.format_command({"line": "rg foo missing.py", "code": 1, "out": out_rg_err})
check("rg exit 1 with error output stays ✗", "✗" in fmt_rg_err and "no such file" in fmt_rg_err, fmt_rg_err)

brief_text = delegate.compose("Do work", ws1, ws1)
check("brief rules mention set -o pipefail", "set -o pipefail" in brief_text, brief_text)
check("brief rules mention one final report message without follow-ups",
      "don't add follow-up lines after it" in brief_text, brief_text)
check("brief rules mention headless CLI denial is final",
      "In Antigravity CLI (headless), nobody can approve" in brief_text, brief_text)
check("brief rules: long commands go through run_command, never detached (nothing wakes the agent for those)",
      "never detached (start, Start-Process, nohup, &)" in brief_text, brief_text)

# ── A turn that ends waiting: woken once in the same conversation (--retries), else not reported as done ──
def wait_run(name: str, marker: str, retries: str = "1"):
    ws_w = make_git_repo(name)
    before = len(read_log())
    rc_w, out_w, _, _ = run_del(["run", "--via", "cli", "--model", "fast", "--retries", retries, "--cwd", ws_w, marker])
    return rc_w, out_w, read_log()[before:], extract_id(out_w)


rc_wd, out_wd, calls_wd, tid_wd = wait_run("repo_wait_detached", "SCENARIO_WAIT_DETACHED")
wake_prompt = calls_wd[1]["prompt"] if len(calls_wd) > 1 else ""
check("a turn that ends «Ожидаю завершения …» after Start-Process gets one wake-up turn in the same conversation",
      len(calls_wd) == 2 and "--conversation" in calls_wd[1]["argv"]
      and "nothing will wake you" in wake_prompt and "Start-Process build.bat -ArgumentList assets" in wake_prompt,
      calls_wd)
check("… and the task ends ✅ with the wake-up named in the report",
      rc_wd == 0 and "✅" in out_wd and "Woken automatically after it ended its turn waiting (1×)" in out_wd
      and "Ожидаю завершения build.bat assets" in out_wd, f"rc={rc_wd}\n{out_wd}")
rec_wd = load_record(tid_wd) if tid_wd else {}
check("the wake-up is a «wake» turn and shares the --retries budget",
      [t.get("kind") for t in rec_wd.get("turns") or []] == ["brief", "wake"]
      and [r.get("kind") for r in rec_wd.get("resumes") or []] == ["wake"], rec_wd.get("turns"))

rc_oc, out_oc, calls_oc, _ = wait_run("repo_open_cmd", "SCENARIO_OPEN_CMD")
check("an older agy's turn that ended with its command still running is woken, the command named",
      rc_oc == 0 and len(calls_oc) == 2 and "`sleep 600; make assets`" in (calls_oc[1]["prompt"] if len(calls_oc) > 1 else ""),
      f"rc={rc_oc}\n{out_oc}\n{calls_oc}")

rc_ok, out_ok, calls_ok, _ = wait_run("repo_open_cmd_ok", "SCENARIO_OPEN_CMD_OK")
check("a ✅ report wins over a step that looks unfinished: no wake-up",
      rc_ok == 0 and len(calls_ok) == 1 and "Assets are built" in out_ok and "Woken" not in out_ok,
      f"rc={rc_ok}\n{out_ok}")

rc_bw, out_bw, calls_bw, _ = wait_run("repo_bg_woken", "SCENARIO_BG_WOKEN")
check("agy 1.5.24 waits for the background command and wakes the agent itself: one turn, its later message is the report",
      rc_bw == 0 and len(calls_bw) == 1 and "The background command completed" in out_bw and "Woken" not in out_bw,
      f"rc={rc_bw}\n{out_bw}")

rc_w0, out_w0, calls_w0, _ = wait_run("repo_wait_no_retries", "SCENARIO_WAIT_DETACHED", retries="0")
check("with --retries 0 a turn that ended waiting isn't ✅: exit 2, what it waits for, and how to go on",
      rc_w0 == 2 and len(calls_w0) == 1 and "ended its turn waiting" in out_w0 and "Start-Process build.bat" in out_w0
      and "delegate.py send" in out_w0 and "✅ Antigravity CLI finished" not in out_w0, f"rc={rc_w0}\n{out_w0}")

sys.exit(0 if ok else 1)
