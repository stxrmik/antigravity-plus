"""install.py into a throw-away home: copies the plugin, writes this computer's Python command into hooks.json
(UTF-8 mode on Windows), updates in place, uninstalls; the modules: exactly the chosen ones are copied, the rules lose
what points at commands left out, the features of missing modules are off, the choice is saved and reused, the menu,
--without, --list, a module waiting for its tool, Claude Code's skill."""
import json, os, re, shutil, subprocess, sys
PLUGIN, SP = sys.argv[1], sys.argv[2]
ROOT = os.path.dirname(PLUGIN)
DEST = os.path.join(os.path.expanduser("~"), ".gemini", "config", "plugins", "antigravity-plus")
ok = True
def check(name, cond, got=""):
    global ok; ok &= bool(cond)
    print(f"{'✅' if cond else '❌'} {name}" + ("" if cond else f" → {str(got)[-600:]}"))
def install(*args, stdin=None, doctor=False):
    # The closing doctor check takes ~80% of an install: it runs for the first install only (test_doctor covers it)
    env = dict(os.environ, **({} if doctor else {"AGP_INSTALL_DOCTOR": "off"}))
    return subprocess.run([sys.executable, os.path.join(ROOT, "install.py"), *args], capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=300, input=stdin, env=env)
sys.path.insert(0, ROOT)
from modules import BY_ID, IDS, MODULES
HOME = os.path.expanduser("~")
CHOICE = os.path.join(HOME, ".gemini", "antigravity-plus", "modules.json")
listing = lambda sub: sorted(n for n in os.listdir(os.path.join(DEST, sub)) if not n.startswith(".")
                             and (sub != "skills" or os.path.isfile(os.path.join(DEST, sub, n, "SKILL.md"))))
choice = lambda: json.load(open(CHOICE, encoding="utf-8"))

r = install("--all", doctor=True)
check("install succeeds", r.returncode == 0 and "Installed Antigravity Plus" in r.stdout, r.stdout + r.stderr)
check("…and ends with the doctor's check of the installed plugin", "Antigravity check:" in r.stdout
      and "skipped: AGP_INSTALL_DOCTOR" not in r.stdout and re.search(r"(✅|❌|⚠️)", r.stdout.split("Antigravity check:")[-1]),
      r.stdout.split("Antigravity check:")[-1][:600])
# the Control Center (a Node sidecar) runs Python itself: the installer pins the interpreter it checked, by path
pin_path = os.path.join(DEST, "sidecars", "usage", "python.json")
pin = json.load(open(pin_path, encoding="utf-8")) if os.path.isfile(pin_path) else {}
pin_run = subprocess.run([pin.get("command") or "-", *(pin.get("args") or []), "-c", "print(40 + 2)"], capture_output=True,
                         text=True, encoding="utf-8", errors="replace", timeout=30) if pin.get("command") else None
check("the installer pins the Python it checked for the Control Center: an absolute path that runs, -X utf8 on "
      "Windows, without py's -3",
      os.path.isabs(pin.get("command") or "") and pin_run is not None and pin_run.stdout.strip() == "42"
      and pin.get("args") == (["-X", "utf8"] if os.name == "nt" else []), (pin, pin_run and pin_run.stderr))
visible = lambda d: sorted(n for n in os.listdir(d) if not n.startswith("."))  # Finder's .DS_Store isn't a skill
check("the plugin is copied", os.path.isfile(os.path.join(DEST, "plugin.json")) and
      visible(os.path.join(DEST, "skills")) == visible(os.path.join(PLUGIN, "skills")))
check("no caches are copied", not any("__pycache__" in dp for dp, _d, _f in os.walk(DEST)))
hooks = open(os.path.join(DEST, "hooks.json"), encoding="utf-8").read()
commands = re.findall(r'"command"\s*:\s*"([^"]+)"', hooks)
want = "-X utf8 hooks/" if os.name == "nt" else "python3 hooks/"
check(f"hook commands run Python as this computer can ({want.strip()})", commands and all(want in c for c in commands), commands)
json.loads(hooks)
mcp_cfg = json.load(open(os.path.join(DEST, "mcp_config.json"), encoding="utf-8"))
tools_srv = (mcp_cfg.get("mcpServers") or {}).get("tools") or {}
check("mcp_config.json and mcp/server.py are installed", os.path.isfile(os.path.join(DEST, "mcp", "server.py"))
      and tools_srv.get("command") == ("py" if os.name == "nt" else "python3")
      and "${PLUGIN_ROOT}/mcp/server.py" in (tools_srv.get("args") or []), mcp_cfg)
import install as inst_mod
_ord_src, _ord_dst = os.path.join(SP, "ord-src"), os.path.join(SP, "ord-dst")
for _rel in ("manifest.json", "b.js", "sub/c.js", "a.js"):
    os.makedirs(os.path.dirname(os.path.join(_ord_src, _rel)), exist_ok=True)
    with open(os.path.join(_ord_src, _rel), "w", encoding="utf-8") as _f:
        _f.write(_rel)
_order: list = []
_real_copy = inst_mod.shutil.copy2
inst_mod.shutil.copy2 = lambda s, d, *a, **k: (_order.append(os.path.basename(d)), _real_copy(s, d, *a, **k))[1]
try:
    inst_mod.sync(_ord_src, _ord_dst)
finally:
    inst_mod.shutil.copy2 = _real_copy
check("install.sync writes manifest.json last (the Chrome extension reloads itself on its new version)",
      len(_order) == 4 and _order[-1] == "manifest.json", _order)
sys.path.insert(0, os.path.join(PLUGIN, "skills", "update", "scripts"))
import update as upd_mod  # noqa: E402
_order.clear()
upd_mod.shutil.copy2 = lambda s, d, *a, **k: (_order.append(os.path.basename(d)), _real_copy(s, d, *a, **k))[1]
try:
    upd_mod.mirror(_ord_src, os.path.join(SP, "ord-dst2"))
finally:
    upd_mod.shutil.copy2 = _real_copy
check("update.mirror (rollback) writes manifest.json last too",
      len(_order) == 4 and _order[-1].startswith("manifest.json"), _order)

_calls: list = []
_saved = (inst_mod.hub_get, inst_mod.browser_cli, inst_mod.HUB_BACK, os.environ.pop("AGP_BROWSER_NO_ENSURE", None))
try:
    inst_mod.HUB_BACK = 0.3
    inst_mod.browser_cli = lambda *a, **k: (_calls.append(a), {"ok": True})[1]
    inst_mod.hub_get = lambda path, timeout=2.0: None
    r_none = inst_mod.restart_stale_hub("0.34.0")
    inst_mod.hub_get = lambda path, timeout=2.0: {"pid": 1, "version": "0.34.0"}
    r_same = inst_mod.restart_stale_hub("0.34.0")
    _alive = iter([{"pid": 1}, None, None, None, None, None, None, None])
    inst_mod.hub_get = lambda path, timeout=2.0: next(_alive, None)
    r_old = inst_mod.restart_stale_hub("0.34.0")
    os.environ["AGP_BROWSER_NO_ENSURE"] = "1"
    r_test = inst_mod.restart_stale_hub("0.34.0")
finally:
    inst_mod.hub_get, inst_mod.browser_cli, inst_mod.HUB_BACK, _env = _saved
    os.environ.pop("AGP_BROWSER_NO_ENSURE", None)
    if _env is not None:
        os.environ["AGP_BROWSER_NO_ENSURE"] = _env
check("restart_stale_hub: none running or already current → nothing; an older one (no version) → stop, then ensure "
      "when it doesn't come back by itself; tests → nothing",
      r_none == "" and r_same == "" and r_old == "restarted" and r_test == ""
      and _calls == [("hub", "stop"), ("ensure",)], (r_none, r_same, r_old, r_test, _calls))
tmp_mcp = os.path.join(SP, "mcp-win")
os.makedirs(tmp_mcp, exist_ok=True)
shutil.copyfile(os.path.join(PLUGIN, "mcp_config.json"), os.path.join(tmp_mcp, "mcp_config.json"))
inst_mod.write_mcp(tmp_mcp, "py -3 -X utf8")
win_srv = json.load(open(os.path.join(tmp_mcp, "mcp_config.json"), encoding="utf-8"))["mcpServers"]["tools"]
check("write_mcp rewrites python3 cleanly for Windows (no duplicate -X utf8)",
      win_srv["command"] == "py" and win_srv["args"] == ["-3", "-X", "utf8", "${PLUGIN_ROOT}/mcp/server.py"], win_srv)
stale = os.path.join(DEST, "skills", "removed-skill.txt"); open(stale, "w").write("x")
r = install()
check("an update removes files the source no longer has", r.returncode == 0 and not os.path.exists(stale), r.stdout[-300:])
SKILL = os.path.join(os.path.expanduser("~"), ".claude", "skills", "antigravity")
check("no Claude Code here (~/.claude missing): no skill", not os.path.exists(SKILL) and "claude :" not in r.stdout)
os.makedirs(os.path.join(os.path.expanduser("~"), ".claude"))
r = install()
check("Claude Code here: its skill «antigravity» is installed", r.returncode == 0 and "claude :" in r.stdout
      and all(os.path.isfile(os.path.join(SKILL, *p)) for p in (("SKILL.md",), ("scripts", "delegate.py"), ("scripts", "compat.py"))),
      r.stdout + r.stderr)
text = open(os.path.join(SKILL, "SKILL.md"), encoding="utf-8").read()
want = "-X utf8 ${CLAUDE_SKILL_DIR}" if os.name == "nt" else "python3 ${CLAUDE_SKILL_DIR}"
check(f"the skill's commands start Python as this computer can ({want.split(' $')[0]})",
      text.startswith("---\nname: antigravity\n") and want in text and (os.name != "nt" or "python3 ${" not in text),
      re.findall(r".{20}\$\{CLAUDE_SKILL_DIR\}", text)[:3])
r = subprocess.run([sys.executable, os.path.join(SKILL, "scripts", "delegate.py"), "list"], capture_output=True, text=True,
                   encoding="utf-8", errors="replace", timeout=60)
check("the installed script runs (compat.py next to it)", r.returncode == 0 and "No delegated tasks yet." in r.stdout,
      r.stdout + r.stderr)
shared = [n for n in ("compat.py", "client.py", "client-snapshot.json") if os.path.isfile(os.path.join(PLUGIN, "hooks", n))]
check(f"the hooks' shared files sit next to delegate.py ({', '.join(shared)})", "compat.py" in shared and all(
      open(os.path.join(SKILL, "scripts", n), "rb").read() == open(os.path.join(PLUGIN, "hooks", n), "rb").read()
      for n in shared), shared)
stale = os.path.join(SKILL, "scripts", "old.py"); open(stale, "w").write("x")
r = install()
check("an update keeps compat.py and drops stale files", r.returncode == 0 and not os.path.exists(stale)
      and os.path.isfile(os.path.join(SKILL, "scripts", "compat.py")), r.stdout[-300:])
r = install("--uninstall")
check("uninstall removes the skill too", r.returncode == 0 and not os.path.exists(SKILL), r.stdout)
os.makedirs(SKILL); open(os.path.join(SKILL, "SKILL.md"), "w").write("---\nname: antigravity\n---\nsomeone else's\n")
r = install()
check("another skill of that name is left alone", r.returncode == 0 and "left as it is" in r.stdout
      and open(os.path.join(SKILL, "SKILL.md")).read().endswith("someone else's\n"), r.stdout[-300:])
r = install("--no-claude")
check("--no-claude skips it", r.returncode == 0 and "claude :" not in r.stdout, r.stdout[-300:])
# modules: exactly the chosen ones
r = install("--modules", "core,git", "--lang", "en")
check("--modules core,git: their skills only, no subagents, no side panel", r.returncode == 0
      and listing("skills") == sorted(BY_ID["core"]["skills"] + BY_ID["git"]["skills"]) and listing("agents") == []
      and not os.path.isdir(os.path.join(DEST, "sidecars", "usage")) and listing("rules") == ["AGENTS.md", "GIT.md"],
      r.stdout[-400:] + str(listing("skills")))
check("the hooks' shared files are installed with any choice of modules", all(
      os.path.isfile(os.path.join(DEST, "hooks", n)) for n in shared), shared)
check("without the memory module its settings store stays (the hooks read it), but no /memory skill",
      os.path.isfile(os.path.join(DEST, "skills", "memory", "scripts", "memory.py"))
      and not os.path.exists(os.path.join(DEST, "skills", "memory", "SKILL.md")))
rules = open(os.path.join(DEST, "rules", "AGENTS.md"), encoding="utf-8").read()
check("the installed rules keep the rows of installed commands and lose the others", "| `/git` |" in rules
      and "| `/init` |" in rules and "| `/review` |" not in rules and "| `/mobile` |" not in rules and "sidecar://" not in rules
      and "antigravity-plus_tools" in rules and "`/deploy`" not in rules, re.findall(r"\| `/[\w-]+`", rules))
check("…while the source rules keep everything", "| `/review` |" in open(os.path.join(PLUGIN, "rules", "AGENTS.md"), encoding="utf-8").read())
c = choice()
check("the choice is saved with the features of the missing modules turned off", c["installed"] == ["core", "git"]
      and c["off"].get("autoMemory") is False and c["off"].get("parallelHints") is False and c["off"].get("recentConversations") == 0
      and "gitChecks" not in c["off"] and c["source"] == ROOT, c)
r2 = subprocess.run([sys.executable, os.path.join(PLUGIN, "skills", "memory", "scripts", "memory.py"), "config"],
                    capture_output=True, text=True, encoding="utf-8")
s = json.loads(r2.stdout or "{}")
check("the hooks' settings follow it: memory, parallel and fact checks off, git checks on", s.get("autoMemory") is False
      and s.get("parallelHints") is False and s.get("factChecks") is False and s.get("gitChecks") is True, s)
check("the summary names what is installed and what isn't", "modules: 2 of " in r.stdout and "not installed:" in r.stdout
      and "change: ./install.sh --choose" in r.stdout, r.stdout[-500:])
r = install()
check("an update reuses the saved choice without asking", r.returncode == 0 and listing("rules") == ["AGENTS.md", "GIT.md"]
      and choice()["installed"] == ["core", "git"], r.stdout[-300:])
r = install("--without", "git")
check("--without git: only the core is left", listing("skills") == sorted(BY_ID["core"]["skills"])
      and listing("rules") == ["AGENTS.md"] and choice()["installed"] == ["core"], listing("skills"))
r = install("--choose", "--lang", "en", stdin="2 7\n\n")
check("--choose: the menu shows every module in detail and toggles them by number",
      choice()["installed"] == ["core", "quality", "git"] and all(m["title"]["en"] in r.stdout for m in MODULES)
      and "tokens of context in every request" in r.stdout and BY_ID["git"]["details"]["en"][:40] in r.stdout.replace("\n      ", " "),
      r.stdout[:600])
before = listing("skills")
r = install("--choose", "--lang", "en", stdin="q\n")
check("the menu, then «q»: nothing changes", "Nothing installed" in r.stdout and listing("skills") == before, r.stdout[-200:])
r = install("--choose", "--lang", "en", stdin="1\nall\n\n")
check("the core can't be switched off; «all» picks every module", "The core is required" in r.stdout
      and set(choice()["installed"]) == set(IDS), r.stdout[-300:])
r = install("--modules", "core", "--plain", "--lang", "en")
check("--plain: the same line-by-line output, no escape codes", r.returncode == 0 and "Installed Antigravity Plus" in r.stdout
      and "\x1b" not in r.stdout + r.stderr, r.stdout[-300:])
r = install("--list", "--lang", "ru")
check("--list describes every module (in Russian)", r.returncode == 0 and all(m["title"]["ru"] in r.stdout for m in MODULES)
      and "токенов контекста в каждом запросе" in r.stdout, r.stdout[:300])
r = install("--modules", "core,parallel", "--lang", "en")
explorer = open(os.path.join(DEST, "agents", "explorer.md"), encoding="utf-8").read()
check("without the lsp module the subagents lose the line about it", r.returncode == 0 and "lsp.py" not in explorer
      and "needs:" not in explorer and "rg -n" in explorer and "LSP.md" not in listing("rules"), explorer[-900:])
r = install("--modules", "core,parallel,lsp", "--lang", "en")
explorer = open(os.path.join(DEST, "agents", "explorer.md"), encoding="utf-8").read()
check("with it they keep it (without the marker), and the /lsp skill, rule and settings come along", r.returncode == 0
      and "lsp.py" in explorer and "needs:" not in explorer and "LSP.md" in listing("rules") and "lsp" in listing("skills")
      and "lspChecks" not in choice()["off"], (explorer[-900:], listing("rules"), choice()))
r = install("--modules", "core,browser", "--lang", "en")
ext_src = os.path.join(PLUGIN, "skills", "browser", "extension")
ext_dst = os.path.join(DEST, "skills", "browser", "extension")
ext_files = [os.path.relpath(os.path.join(dp, f), ext_src) for dp, _, fs in os.walk(ext_src) for f in fs if not f.endswith(".pyc")]
ext_intact = (
    os.path.isdir(ext_dst)
    and bool(ext_files)
    and all(os.path.isfile(os.path.join(ext_dst, rel)) and open(os.path.join(ext_src, rel), "rb").read() == open(os.path.join(ext_dst, rel), "rb").read() for rel in ext_files)
)
check("module browser copies skills/browser/extension/ intact without corrupting files",
      r.returncode == 0 and "browser" in listing("skills") and ext_intact, (r.returncode, len(ext_files), ext_intact))
perm_ext = os.path.join(HOME, ".gemini", "antigravity-plus", "browser", "extension")
perm_intact = (
    os.path.isdir(perm_ext)
    and all(os.path.isfile(os.path.join(perm_ext, rel))
            and open(os.path.join(ext_src, rel), "rb").read() == open(os.path.join(perm_ext, rel), "rb").read()
            for rel in ext_files)
)
check("module browser mirrors extension into permanent ~/.gemini/antigravity-plus/browser/extension/",
      perm_intact, perm_ext)
st_before = os.stat(perm_ext)
stale_ext = os.path.join(perm_ext, "stale-old-file.js")
open(stale_ext, "w", encoding="utf-8").write("// stale\n")
missing_ext = os.path.join(perm_ext, "i18n.js")
if os.path.exists(missing_ext):
    os.remove(missing_ext)
with open(os.path.join(perm_ext, "manifest.json"), "rb") as held_fh:
    r = install("--modules", "core,browser", "--lang", "en")
    st_after = os.stat(perm_ext)


def born(st: os.stat_result) -> object:
    """When a folder was created: st_birthtime (macOS, Windows on 3.12+), st_ctime on older Windows; Linux has
    neither in os.stat (there st_ctime changes with every file added or removed), so the inode alone tells."""
    b = getattr(st, "st_birthtime", None)
    return b if b is not None else (st.st_ctime_ns if os.name == "nt" else None)


check("second install keeps the exact same permanent extension dir in place, drops stale and restores missing files",
      r.returncode == 0 and st_before.st_ino == st_after.st_ino and born(st_before) == born(st_after)
      and not os.path.exists(stale_ext) and os.path.isfile(missing_ext),
      (r.returncode, st_before.st_ino, st_after.st_ino, born(st_before), born(st_after),
       os.path.exists(stale_ext), os.path.isfile(missing_ext)))
r = install("--modules", "core", "--lang", "en")
check("reinstall without browser module keeps the permanent extension folder",
      r.returncode == 0 and os.path.isfile(os.path.join(perm_ext, "manifest.json")), r.stdout[-300:])
r = install("--uninstall")
check("--uninstall without --purge keeps the permanent extension folder",
      r.returncode == 0 and os.path.isfile(os.path.join(perm_ext, "manifest.json")), r.stdout[-300:])
r = install("--modules", "core,browser", "--lang", "en")
browser_sc_path = os.path.join(DEST, "sidecars", "browser", "sidecar.json")
browser_sc = json.load(open(browser_sc_path, encoding="utf-8")) if os.path.isfile(browser_sc_path) else {}
check("module browser installs sidecars/browser/sidecar.json (without usage sidecar) and rewrites python3",
      os.path.isfile(browser_sc_path) and not os.path.isdir(os.path.join(DEST, "sidecars", "usage"))
      and browser_sc.get("command") == ("py" if os.name == "nt" else "python3")
      and "../../skills/browser/scripts/browser.py" in (browser_sc.get("args") or [])
      and browser_sc.get("has_web_ui") is False, browser_sc)
vendor_delegate = os.path.join(DEST, "skills", "browser", "scripts", "vendor", "delegate.py")
check("module browser installs vendor copy of delegate.py for agchat",
      os.path.isfile(vendor_delegate), vendor_delegate)
pin_tmp = os.path.join(SP, "pin")
os.makedirs(os.path.join(pin_tmp, "sidecars", "usage"), exist_ok=True)
_real_exe = inst_mod.python_executable
inst_mod.python_executable = lambda command: sys.executable  # as `py -3 -X utf8` would answer on Windows
try:
    inst_mod.write_python_pin(pin_tmp, "py -3 -X utf8")
finally:
    inst_mod.python_executable = _real_exe
inst_mod.write_python_pin(os.path.join(SP, "pin-none"), "python3")
pin2 = json.load(open(os.path.join(pin_tmp, "sidecars", "usage", "python.json"), encoding="utf-8"))
check("… `py -3 -X utf8` pins python.exe with -X utf8 (py's -3 dropped); no Control Center installed, no pin",
      pin2 == {"command": sys.executable, "args": ["-X", "utf8"]} and not os.path.exists(os.path.join(SP, "pin-none")),
      pin2)
tmp_sc = os.path.join(SP, "sc-win")
os.makedirs(os.path.join(tmp_sc, "sidecars", "browser"), exist_ok=True)
os.makedirs(os.path.join(tmp_sc, "sidecars", "usage"), exist_ok=True)
shutil.copyfile(os.path.join(PLUGIN, "sidecars", "browser", "sidecar.json"),
                os.path.join(tmp_sc, "sidecars", "browser", "sidecar.json"))
shutil.copyfile(os.path.join(PLUGIN, "sidecars", "usage", "sidecar.json"),
                os.path.join(tmp_sc, "sidecars", "usage", "sidecar.json"))
inst_mod.write_sidecars(tmp_sc, "py -3 -X utf8")
win_bsc = json.load(open(os.path.join(tmp_sc, "sidecars", "browser", "sidecar.json"), encoding="utf-8"))
win_usc = json.load(open(os.path.join(tmp_sc, "sidecars", "usage", "sidecar.json"), encoding="utf-8"))
check("write_sidecars rewrites python3 sidecar for Windows and leaves node sidecar untouched",
      win_bsc["command"] == "py"
      and win_bsc["args"] == ["-3", "-X", "utf8", "../../skills/browser/scripts/browser.py", "hub", "run", "--standby"]
      and win_usc["command"] == "node", (win_bsc, win_usc))
r = install("--modules", "core,nonsense")
check("an unknown module is refused", r.returncode != 0 and "Unknown module(s): nonsense" in (r.stdout + r.stderr), r.stdout + r.stderr)
# a module that waits for its tool: the bridge chosen without Claude Code, added by the update after it appears
os.rename(os.path.join(HOME, ".claude"), os.path.join(HOME, ".claude-away"))
os.remove(CHOICE)
shutil.rmtree(DEST)
r = install("--lang", "en")
c = choice()
check("a fresh install without a terminal: no menu, the modules whose tools are here", "claude" not in c["installed"]
      and "claude" in c["unavailable"] and "core" in c["installed"] and "git" in c["installed"], c)
os.rename(os.path.join(HOME, ".claude-away"), os.path.join(HOME, ".claude"))
r = install("--lang", "en")
c_before_demo = choice()
check("Claude Code appears → the next update adds the bridge by itself", "claude" in choice()["installed"]
      and "Modules added" in r.stdout and "claude :" in r.stdout, r.stdout[-500:])
r = install("--demo", "--lang", "en")
check("--demo without a terminal: plain, exit 0, nothing installed or changed", r.returncode == 0 and "\x1b" not in r.stdout
      and "Demo: nothing is installed" in r.stdout and choice() == c_before_demo, r.stdout[-300:] + r.stderr[-300:])
r = install("--uninstall", "--purge")
check("uninstall removes it", r.returncode == 0 and not os.path.exists(DEST), r.stdout)
check("--uninstall --purge removes the permanent extension folder too", not os.path.exists(perm_ext), perm_ext)
check("…but never another skill of that name", os.path.isfile(os.path.join(SKILL, "SKILL.md")))
print("ALL OK" if ok else "FAILURES")
sys.exit(0 if ok else 1)
