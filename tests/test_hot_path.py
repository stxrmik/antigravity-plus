"""The hooks' hot path: every model call starts instructions.py and every tool call guard.py as a new process, so what
they import is most of their time. These checks keep a call from loading what it doesn't use (facts, memory_hints,
objective, orchestrator, gitcheck, speed, ast, urllib.request, argparse…), keep the modules' regexes compiled on first
use (compat.lazy_re), run git only when a written file has a secret, and start guard through hooks/run.py (a script is
compiled on every run; a module comes from the bytecode cache)."""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys

PLUGIN, SP = sys.argv[1], sys.argv[2]
HOOKS = os.path.join(PLUGIN, "hooks")
sys.path.insert(0, HOOKS)
ok = True


def check(name: str, cond: bool, detail: object = "") -> None:
    global ok
    ok &= bool(cond)
    print(f"{'✅' if cond else '❌'} {name}" + (f" — {str(detail)[:600]}" if not cond and detail != "" else ""))


PROBE = os.path.join(SP, "load_probe.py")
with open(PROBE, "w", encoding="utf-8") as f:
    f.write(
        "import json, runpy, sys\n"
        "hook, out = sys.argv[1], sys.argv[2]\n"
        "sys.argv = [hook]\n"
        f"sys.path.insert(0, {HOOKS!r})\n"
        "try:\n"
        "    runpy.run_path(hook, run_name='__main__')\n"
        "except SystemExit:\n"
        "    pass\n"
        "json.dump(sorted(sys.modules), open(out, 'w'))\n")


def loaded(hook: str, payload: dict) -> set:
    out = os.path.join(SP, "loaded.json")
    if os.path.exists(out):
        os.remove(out)
    subprocess.run([sys.executable, PROBE, os.path.join(HOOKS, hook), out], input=json.dumps(payload), cwd=HOOKS,
                   capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
    try:
        with open(out, encoding="utf-8") as f:
            return set(json.load(f))
    except (OSError, ValueError):
        return {"<the hook didn't run>"}


HEAVY = {"facts", "memory_hints", "objective", "orchestrator", "gitcheck", "speed", "ast", "urllib.request",
         "argparse", "difflib", "stop"}

got = loaded("instructions.py", {"conversationId": "hot-path-1", "hookEventName": "PreInvocation"})
check("a model call with no new user message loads none of memory_hints, facts, objective, urllib.request, argparse",
      not got & {"facts", "memory_hints", "objective", "urllib.request", "argparse", "ast", "difflib", "stop"},
      sorted(got & HEAVY))
got = loaded("guard.py", {"conversationId": "hot-path-1", "toolCall": {"name": "read_file", "args": {"Path": "/tmp/x.py"}}})
check("guard on read_file loads none of facts, orchestrator, gitcheck, speed, ast, urllib.request, argparse, difflib",
      not got & HEAVY, sorted(got & HEAVY))
got = loaded("guard.py", {"conversationId": "hot-path-1",
                          "toolCall": {"name": "edit_file", "args": {"Path": "/tmp/x.py", "Target": "a", "Replacement": "b"}}})
check("guard on edit_file: the same", not got & HEAVY, sorted(got & HEAVY))
got = loaded("guard.py", {"conversationId": "hot-path-1", "toolCall": {"name": "run_command", "args": {"CommandLine": "ls"}}})
check("guard on run_command loads what it checks with (facts, gitcheck, speed) but not orchestrator or urllib.request",
      {"facts", "gitcheck", "speed"} <= got and not got & {"orchestrator", "urllib.request", "argparse", "stop"},
      sorted(got & HEAVY))

import compat  # noqa: E402

lp = compat.lazy_re(r"\bfoo(\d+)", re.I)
built = compat.lazy_re(lp.pattern + r"\s*bar")
check("lazy_re: .pattern without compiling; other regexes can be built from it",
      lp._rx is None and built.pattern == r"\bfoo(\d+)\s*bar" and lp._rx is None)
m = lp.search("x FOO42 y")
check("lazy_re: search/match/sub/finditer/groups work like re.compile's, compiled once",
      m and m.group(1) == "42" and lp.sub("#", "foo1 foo2") == "# #" and lp.groups == 1
      and [x.group(0) for x in lp.finditer("foo1 FOO2")] == ["foo1", "FOO2"] and lp.match("foo7")
      and "search" in lp.__dict__ and lp.compiled() is lp._rx and built.search("foo3 bar"))
lm = compat.LazyModule("json")
missing = compat.LazyModule("no_such_module_agp")
check("LazyModule: imports on first use; a module that can't be imported is false",
      bool(lm) and lm.dumps([1]) == "[1]" and not missing and (missing.anything if missing else None) is None)

TOP = re.compile(r"^[A-Z_][A-Z0-9_]*\s*=\s*re\.compile\(", re.M)
eager = {}
for name in ("guard", "conversation", "facts", "orchestrator", "stop", "memory_hints", "objective"):
    with open(os.path.join(HOOKS, name + ".py"), encoding="utf-8") as f:
        n = len(TOP.findall(f.read()))
    if n:
        eager[name] = n
check("the hot modules define their top-level regexes with compat.lazy_re, not re.compile", not eager, eager)

import checks  # noqa: E402

ran = []
real_run = checks.run
checks.run = lambda cmd, **kw: (ran.append(cmd), (1, ""))[1]
try:
    plain = os.path.join(SP, "plain.py")
    with open(plain, "w", encoding="utf-8") as f:
        f.write("x = 1\n")
    none_found = checks.secret_problems(plain, SP)
    git_for_plain = list(ran)
    leaky = os.path.join(SP, "leaky.py")
    with open(leaky, "w", encoding="utf-8") as f:
        f.write('AWS = "AKIA' + "ABCDEFGHIJKLMNOP" + '"\n')
    checks.secret_problems(leaky, SP)
finally:
    checks.run = real_run
check("a written file without secrets runs no git; one with a secret asks git whether it is ignored",
      none_found == [] and git_for_plain == [] and any(c[:2] == ["git", "check-ignore"] for c in ran), (git_for_plain, ran))

with open(os.path.join(PLUGIN, "hooks.json"), encoding="utf-8") as f:
    cmds = [h.get("command") for ev in json.load(f).values() for blocks in ev.values()
            for b in blocks for h in (b.get("hooks") or [b])]
check("hooks.json starts guard through hooks/run.py (from the bytecode cache)",
      "python3 hooks/run.py guard" in cmds and "python3 hooks/guard.py" not in cmds, cmds)
pay = json.dumps({"toolCall": {"name": "run_command", "args": {"CommandLine": "rm -rf /"}}})
env = dict(os.environ, HOME=SP, USERPROFILE=SP)
via_run = subprocess.run([sys.executable, os.path.join(HOOKS, "run.py"), "guard"], input=pay, capture_output=True,
                         text=True, encoding="utf-8", errors="replace", env=env, timeout=60)
direct = subprocess.run([sys.executable, os.path.join(HOOKS, "guard.py")], input=pay, capture_output=True, text=True,
                        encoding="utf-8", errors="replace", env=env, timeout=60)
bad = subprocess.run([sys.executable, os.path.join(HOOKS, "run.py"), "os"], capture_output=True, text=True,
                     encoding="utf-8", errors="replace", timeout=60)
check("run.py guard answers exactly as guard.py; run.py starts only hooks",
      via_run.stdout == direct.stdout and '"force_ask"' in via_run.stdout and bad.returncode == 2
      and "unknown hook" in bad.stderr, (via_run.stdout[:200], direct.stdout[:200], bad.stderr[:200]))

# the installer rewrites every hook command for this computer's Python — the launcher's argument included (Windows
# CI caught «python3 hooks/run.py guard» left as it was)
import shutil  # noqa: E402
sys.path.insert(0, os.path.dirname(PLUGIN))
import install  # noqa: E402
dest = os.path.join(SP, "hooks-rewrite")
os.makedirs(dest, exist_ok=True)
shutil.copy(os.path.join(PLUGIN, "hooks.json"), dest)
install.write_hooks(dest, "py -3 -X utf8")
with open(os.path.join(dest, "hooks.json"), encoding="utf-8") as f:
    rewritten = [h.get("command") for ev in json.load(f).values() for blocks in ev.values()
                 for b in blocks for h in (b.get("hooks") or [b])]
check("install.write_hooks rewrites every hook command, `hooks/run.py guard` included",
      rewritten and all(c.startswith("py -3 -X utf8 hooks/") for c in rewritten)
      and "py -3 -X utf8 hooks/run.py guard" in rewritten, rewritten)

print("ALL OK" if ok else "FAILURES")
sys.exit(0 if ok else 1)
