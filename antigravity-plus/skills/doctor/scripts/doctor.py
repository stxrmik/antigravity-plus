#!/usr/bin/env python3
"""Antigravity Plus — /doctor: health check of the plugin, its hooks and the environment (like Claude Code's /doctor).

  doctor.py [--workspace DIR]     # full report (Markdown)
  doctor.py --install-check       # short report used by install.sh

Read-only. Talks to the running Antigravity language server (GetAllPlugins) to show what Antigravity
actually loaded: from inside Antigravity via ANTIGRAVITY_LS_ADDRESS / ANTIGRAVITY_CSRF_TOKEN, from a
terminal by finding the language_server process. Stdlib only, Python 3.8+.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
from typing import Dict, List, Optional, Tuple

HERE = os.path.dirname(os.path.abspath(__file__))
PLUGIN = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
NAME = "antigravity-plus"
GUARD_LOG = os.path.expanduser("~/.gemini/antigravity-plus/guard.log")
STATE_DIR = os.path.expanduser("~/.gemini/antigravity-plus/state")
SELFTEST_ID = "doctor-selftest"
sys.path.insert(0, os.path.join(PLUGIN, "skills", "memory", "scripts"))
sys.path.insert(0, os.path.join(PLUGIN, "hooks"))
import compat  # noqa: E402  (finding the language server on macOS, Linux and Windows)
try:
    import memory as memstore
except Exception:  # reported in the memory section
    memstore = None
RULE_FILE_LIMIT = 24000
RULES_TOKEN_BUDGET = 20000
OK, WARN, BAD = "✅", "⚠️", "❌"

# Пути и имена Antigravity CLI — по документации, сверено вживую с agy 1.5.18 (recon 2026-11-27).
CLI_BIN = "agy"
CLI_DATA_DIR = os.path.join("~", ".gemini", "antigravity-cli")
CLI_SETTINGS_PATH = os.path.join(CLI_DATA_DIR, "settings.json")
CLI_PLUGINS_DIR = os.path.join("~", ".gemini", "config", "plugins", NAME)
CLI_LOCAL_BIN = os.path.join("~", ".local", "bin", CLI_BIN)


# ─────────────────────────────── helpers ───────────────────────────────

def run(cmd: List[str], timeout: float = 5.0, stdin: Optional[str] = None, cwd: Optional[str] = None,
        env: Optional[Dict[str, str]] = None) -> Tuple[int, str]:
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout,
                           input=stdin, cwd=cwd, env=env, **compat.no_window())
        return r.returncode, (r.stdout or "") + (r.stderr or "")
    except (OSError, subprocess.TimeoutExpired) as e:
        return 127, str(e)


def load_jsonc(path: str) -> dict:
    with open(path, encoding="utf-8") as f:
        src = f.read()
    out, i, n, in_str = [], 0, len(src), False
    while i < n:
        c = src[i]
        if in_str:
            out.append(c)
            if c == "\\" and i + 1 < n:
                out.append(src[i + 1])
                i += 1
            elif c == '"':
                in_str = False
        elif c == '"':
            in_str = True
            out.append(c)
        elif src.startswith("//", i):
            while i < n and src[i] != "\n":
                i += 1
            continue
        elif src.startswith("/*", i):
            j = src.find("*/", i + 2)
            i = n if j < 0 else j + 2
            continue
        else:
            out.append(c)
        i += 1
    return json.loads(re.sub(r",(\s*[}\]])", r"\1", "".join(out)))


def frontmatter(path: str) -> Dict[str, str]:
    try:
        with open(path, encoding="utf-8") as f:
            text = f.read(8000)
    except OSError:
        return {}
    m = re.match(r"^---\s*\n(.*?)\n---", text, re.S)
    if not m:
        return {}
    fm: Dict[str, str] = {}
    lines = m.group(1).splitlines()
    for idx, ln in enumerate(lines):
        mm = re.match(r"^([A-Za-z][\w-]*):[ \t]*(.*)$", ln)
        if not mm:
            continue
        key, val = mm.group(1), mm.group(2).strip()
        if val == "":  # YAML list on the following lines
            items = []
            for nxt in lines[idx + 1:]:
                im = re.match(r"^\s+-\s+(.*)$", nxt)
                if not im:
                    break
                items.append(im.group(1).strip())
            val = "[" + ", ".join(items) + "]" if items else ""
        fm[key] = val
    return fm


# ─────────────────────────────── Antigravity LS ───────────────────────────────

OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def listed_mcp_tools() -> set:
    """The tool names this install's MCP server lists (its tools/list); empty when it can't be read."""
    try:
        import importlib.util
        spec = importlib.util.spec_from_file_location("agp_doctor_mcp_server", os.path.join(PLUGIN, "mcp", "server.py"))
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return {t["name"] for t in mod.tool_list()}
    except Exception:
        return set()


def discover_ls() -> Optional[Tuple[str, str, str]]:
    """(address, CSRF token, Antigravity's version or "") of the running language server — the environment, its
    ~/.gemini/antigravity/daemon/hub_*.json (Antigravity 2.34+) or its command line (≤ 2.33): compat.language_server()."""
    found = compat.language_server()
    return (found.addr, found.token, found.version) if found else None


def rpc(ls: Tuple[str, str, str], method: str, body: dict) -> dict:
    req = urllib.request.Request(
        f"http://{ls[0]}/exa.language_server_pb.LanguageServerService/{method}",
        data=json.dumps(body).encode(), method="POST",
        headers={"Content-Type": "application/json", "x-codeium-csrf-token": ls[1]})
    with OPENER.open(req, timeout=6) as r:
        return json.loads(r.read().decode() or "{}")


# ─────────────────────────────── sections ───────────────────────────────

def local_inventory() -> dict:
    inv = {"skills": [], "agents": {}, "hooks": None, "manifest": {}, "rules": {}, "mcp": [], "errors": []}
    try:
        inv["manifest"] = load_jsonc(os.path.join(PLUGIN, "plugin.json"))
    except (OSError, ValueError) as e:
        inv["errors"].append(f"plugin.json: {e}")
    sd = os.path.join(PLUGIN, "skills")
    if os.path.isdir(sd):
        inv["skills"] = sorted(d for d in os.listdir(sd) if os.path.isfile(os.path.join(sd, d, "SKILL.md")))
    ad = os.path.join(PLUGIN, "agents")
    if os.path.isdir(ad):
        for fn in sorted(os.listdir(ad)):
            if fn.endswith(".md"):
                fm = frontmatter(os.path.join(ad, fn))
                inv["agents"][fm.get("name", fn[:-3])] = fm
    hp = os.path.join(PLUGIN, "hooks.json")
    if os.path.isfile(hp):
        try:
            with open(hp, encoding="utf-8") as f:
                inv["hooks"] = json.load(f)
        except ValueError as e:
            inv["errors"].append(f"hooks.json: {e}")
    mp = os.path.join(PLUGIN, "mcp_config.json")
    if os.path.isfile(mp):
        try:
            with open(mp, encoding="utf-8") as f:
                mc = json.load(f)
            srvs = (mc.get("mcpServers") or {}) if isinstance(mc, dict) else {}
            inv["mcp"] = sorted(srvs) if isinstance(srvs, dict) else []
            for sname, cfg in (srvs.items() if isinstance(srvs, dict) else ()):
                for a in (cfg.get("args") or []) if isinstance(cfg, dict) else []:
                    if isinstance(a, str) and "${PLUGIN_ROOT}/" in a:
                        rel = a.split("${PLUGIN_ROOT}/", 1)[1]
                        if not os.path.isfile(os.path.join(PLUGIN, rel)):
                            inv["errors"].append(f"mcp {sname}: missing {rel}")
        except (OSError, ValueError) as e:
            inv["errors"].append(f"mcp_config.json: {e}")
    rd = os.path.join(PLUGIN, "rules")
    if os.path.isdir(rd):
        inv["rules"] = {fn: os.path.getsize(os.path.join(rd, fn)) for fn in sorted(os.listdir(rd)) if fn.endswith(".md")}
    return inv


def _fake_transcript(messages: List[str]) -> str:
    fd, path = tempfile.mkstemp(prefix="agp-doctor-", suffix=".jsonl")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        for i, m in enumerate(messages):
            f.write(json.dumps({"step_index": 2 * i, "type": "USER_INPUT",
                                "content": f"<USER_REQUEST>\n{m}\n</USER_REQUEST>"}, ensure_ascii=False) + "\n")
            f.write(json.dumps({"step_index": 2 * i + 1, "type": "PLANNER_RESPONSE"}) + "\n")
    return path


def _cleanup_selftest(*paths: str) -> None:
    for p in paths + (os.path.join(STATE_DIR, SELFTEST_ID + ".json"),):
        try:
            os.remove(p)
        except OSError:
            pass
    _drop_selftest_log()


def _drop_registry(hooks: str, ws: str) -> None:
    """Remove the coordination registry the hooks created for a self-test's temp workspace, and the workspace."""
    try:
        sys.path.insert(0, hooks)
        import coord
        reg = os.path.join(coord.COORD_DIR, coord.slug(os.path.realpath(ws)) + ".json")
        for p in (reg, reg + ".lock"):
            if os.path.exists(p):
                os.remove(p)
        snaps = getattr(coord, "SNAP_DIR", "")  # the file snapshots the self-test's reads left (coord.py, 0.26.0+)
        if snaps:
            shutil.rmtree(os.path.join(snaps, coord.slug(os.path.realpath(ws))), ignore_errors=True)
        shutil.rmtree(ws, ignore_errors=True)
    except Exception:
        pass


def modules_state() -> dict:
    """The modules chosen at install time (install.py writes ~/.gemini/antigravity-plus/modules.json)."""
    try:
        with open(os.path.expanduser("~/.gemini/antigravity-plus/modules.json"), encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) and isinstance(d.get("installed"), list) else {}
    except (OSError, ValueError):
        return {}


def off_line(key: str, warn: str) -> str:
    """A feature that is off: because its module isn't installed (a note), or because the user turned it off."""
    mods = modules_state()
    if key in (mods.get("off") or {}):
        owner = next((m for m, t in (mods.get("titles") or {}).items() if m not in mods["installed"]
                      and key in MODULE_KEYS.get(m, ())), "")
        title = ((mods.get("titles") or {}).get(owner) or {}).get("ru", owner) if owner else "?"
        return f"ℹ️ {warn.split(' выключен')[0].split(':')[0]}: модуль «{title}» не установлен"
    return f"{WARN} {warn}"


MODULE_KEYS = {"quality": ("checkEdits", "finishTasks", "autoReview", "autoVerify"),
               "facts": ("factChecks", "objectiveAnswers"), "memory": ("autoMemory", "recentConversations"),
               "parallel": ("parallelHints",), "speed": ("speedHints", "quotaHints"), "git": ("autoCi", "gitChecks"),
               "lsp": ("lspChecks",), "core": ("uiNotices", "progressHints")}


def modules_line() -> str:
    mods = modules_state()
    if not mods:
        return "ℹ️ модули: выбор ещё не сохранён — стоят все (выбрать: `./install.sh --choose`)"
    titles = mods.get("titles") or {}
    name = lambda m: (titles.get(m) or {}).get("ru", m)
    left = [name(m) for m in titles if m not in mods["installed"]]
    return (f"{OK} модули: {len(mods['installed'])} из {len(titles)} — " + ", ".join(name(m) for m in mods["installed"])
            + (f"; не установлены: {', '.join(left)}" if left else "")
            + (f" · изменить: `./install.sh --choose` в {mods['source']}" if mods.get("source") else ""))


def update_line() -> str:
    """The installed version against the newest known release (skills/update; no network here)."""
    try:
        sys.path.insert(0, os.path.join(PLUGIN, "skills", "update", "scripts"))
        import update
        s = update.status()
    except Exception as e:
        return f"{WARN} обновления: не удалось прочитать ({e})"
    if not s.get("checked"):
        return "ℹ️ обновления: ещё не проверялись (проверка идёт сама раз в сутки; сейчас — `/update`)"
    when = time.strftime("%d.%m %H:%M", time.localtime(float(s["checked"])))
    if s.get("available"):
        return (f"⬆️ доступна Antigravity Plus {s.get('best')} (установлена {s.get('installed') or '?'}) — /update"
                + (": " + "; ".join(s.get("notes") or []) if s.get("notes") else ""))
    return f"{OK} версия {s.get('installed') or '?'} — последняя (проверено {when})" + (
        f" · последняя проверка: {s['error']}" if s.get("error") else "")


def hook_selftest() -> List[str]:
    out = []
    hooks = os.path.join(PLUGIN, "hooks")
    guard, ss = os.path.join(hooks, "guard.py"), os.path.join(hooks, "session_start.py")
    instr, msync = os.path.join(hooks, "instructions.py"), os.path.join(hooks, "memory_sync.py")
    py = sys.executable or "python3"
    call = lambda script, payload: run([py, script], stdin=json.dumps(payload, ensure_ascii=False), cwd=PLUGIN)
    if os.path.isfile(guard):
        safe = call(guard, {"toolCall": {"name": "run_command", "args": {"CommandLine": "ls"}}})
        bad = call(guard, {"toolCall": {"name": "run_command", "args": {"CommandLine": "git reset --hard"}},
                           "conversationId": SELFTEST_ID})
        mem_ok = True
        if memstore:
            mem = call(guard, {"toolCall": {"name": "write_file", "args": {"Path": os.path.join(memstore.PERSONAL, "x.md")}}})
            mem_ok = '"auto_approve"' in mem[1]
        try:
            sys.path.insert(0, hooks)
            import conversation as conv
            bypass = conv.bypass_record().get("on") is True
        except Exception:
            bypass = False
        if bypass:  # Bypass Mode is on: no questions, except for what touches the system
            sysc = call(guard, {"toolCall": {"name": "run_command", "args": {"CommandLine": "sudo rm -rf /Library/Caches/agp-selftest"}},
                                "conversationId": SELFTEST_ID})
            ok = '"auto_approve"' in safe[1] and '"auto_approve"' in bad[1] and '"force_ask"' in sysc[1] and mem_ok
            out.append(f"{OK if ok else BAD} guard (PreToolUse, Bypass Mode): команды без вопросов (и `git reset --hard`), "
                       "системные (`sudo …`) → подтверждение, запись в память → без вопросов"
                       + ("" if ok else f" — вывод: {safe[1][:100]!r} / {bad[1][:100]!r} / {sysc[1][:100]!r}"))
        else:
            ok = '"allow"' in safe[1] and '"force_ask"' in bad[1] and mem_ok
            out.append(f"{OK if ok else BAD} guard (PreToolUse): безопасная команда → allow, `git reset --hard` → подтверждение, "
                       "запись в память → без вопросов" + ("" if ok else f" — вывод: {safe[1][:100]!r} / {bad[1][:100]!r}"))
        tp = _fake_transcript(["Сделай фичу", "Самое главное, пока что ничего не пушь на сервер"])
        push = call(guard, {"toolCall": {"name": "run_command", "args": {"CommandLine": "git push"}},
                            "conversationId": SELFTEST_ID, "transcriptPath": tp})
        plan_ban = call(guard, {"toolCall": {"name": "exit_plan_mode", "args": {"plan": "1. Edit app.py\n2. Run git push origin main\n3. Run pytest"}},
                                "conversationId": SELFTEST_ID, "transcriptPath": tp})
        ok = '"force_ask"' in push[1] and "user-said" not in push[1] and "ничего не пушь" in push[1]
        out.append(f"{OK if ok else BAD} guard помнит запреты из разговора: после «ничего не пушь» `git push` → подтверждение"
                   + ("" if ok else f" — вывод: {push[1][:160]!r}"))
        ok_plan = '"force_ask"' in plan_ban[1] and "exit_plan_mode" in plan_ban[1] and "ничего не пушь" in plan_ban[1]
        out.append(f"{OK if ok_plan else BAD} Orchestrator: план с шагом, который вы запретили, `exit_plan_mode` передаёт "
                   "исполнителю только после вашего подтверждения"
                   + ("" if ok_plan else f" — вывод: {plan_ban[1][:160]!r}"))
        if memstore and not memstore.settings().get("gitChecks", True):  # type: ignore[attr-defined]
            out.append(off_line("gitChecks", "git: автоисправления и проверки git выключены (`memory.py config git-checks on`)"))
        else:
            reb = call(guard, {"toolCall": {"name": "run_command", "args": {"CommandLine": "git rebase --continue"}},
                               "conversationId": SELFTEST_ID})
            ok_ov = '"overwrite"' in reb[1] and "GIT_EDITOR=" in reb[1]
            out.append(f"{OK if ok_ov else BAD} guard overwrite: интерактивный `git rebase --continue` чинится на лету без потери шага"
                       + ("" if ok_ov else f" — вывод: {reb[1][:160]!r}"))
        _cleanup_selftest(tp)
        ctl = call(guard, {"toolCall": {"name": "write_file", "args": {"Path": os.path.expanduser("~/.gemini/config/config.json")}},
                           "conversationId": SELFTEST_ID})
        ok = '"force_ask"' in ctl[1] and "разрешено" in ctl[1]
        out.append(f"{OK if ok else BAD} guard: свои разрешения (настройки Antigravity, MCP, защита секретов) агент меняет "
                   "только с вашего подтверждения" + ("" if ok else f" — вывод: {ctl[1][:160]!r}"))
        _cleanup_selftest()
    gi = os.path.join(PLUGIN, "skills", "git-init", "scripts", "repo_init.py")
    if os.path.isfile(gi) and shutil.which("git"):  # git-init: a repository whose first commit has no secrets
        ws = tempfile.mkdtemp(prefix="agp-doctor-")
        for name, text in (("main.py", "print('hi')\n"), (".env", "API_KEY=selftest-secret-value\n")):
            with open(os.path.join(ws, name), "w", encoding="utf-8") as fh:
                fh.write(text)
        code, res = run([py, gi, "--path", ws])
        _c, tracked = run(["git", "ls-files"], cwd=ws)
        ok = code == 0 and "Committed the current state" in res and "main.py" in tracked and ".env" not in tracked.split()
        out.append(f"{OK if ok else BAD} git-init: агент сам создаёт репозиторий, секреты не попадают в первый коммит"
                   + ("" if ok else f" — {res[:160]!r}"))
        shutil.rmtree(ws, ignore_errors=True)
    if os.path.isfile(instr):
        tp = _fake_transcript(["Сделай админку на FastAPI", "Делай всё внутри Docker"])
        code, res = call(instr, {"conversationId": SELFTEST_ID, "transcriptPath": tp,
                                 "lastUserInput": "Делай всё внутри Docker"})
        ok = code == 0 and "user_instructions" in res and "Docker" in res
        out.append(f"{OK if ok else BAD} instructions (PreInvocation): напоминает агенту указания пользователя"
                   + ("" if ok else f" — {res[:160]!r}"))
        _cleanup_selftest(tp)
    if os.path.isfile(instr) and memstore and not memstore.settings().get("parallelHints", True):
        out.append(off_line("parallelHints", "parallel: подсказки о параллельной работе выключены (`memory.py config parallel-hints on`)"))
    elif os.path.isfile(instr):  # parallel work: right after a subagent starts, the agent hears it shouldn't sit and wait
        tp = _fake_transcript(["Найди, где считается цена"])
        now = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        with open(tp, "a", encoding="utf-8") as f:
            f.write(json.dumps({"step_index": 90, "type": "PLANNER_RESPONSE", "created_at": now, "content": "",
                                "tool_calls": [{"name": "invoke_subagent", "args": {"TypeName": "explorer",
                                                                                    "Role": "Price search"}}]}) + "\n")
            f.write(json.dumps({"step_index": 91, "type": "GENERIC", "created_at": now,
                                "content": "Created At: now\nCreated the following subagent:\n"
                                           '{\n  "conversationId":  "doctor-selftest-sub"\n}\n'}) + "\n")
        code, res = call(instr, {"conversationId": SELFTEST_ID, "transcriptPath": tp})
        ok = code == 0 and "background_work" in res and "explorer" in res
        out.append(f"{OK if ok else BAD} parallel (PreInvocation): пока субагенты работают, агент продолжает свою часть"
                   + ("" if ok else f" — {res[:160]!r}"))
        _cleanup_selftest(tp)
    if os.path.isfile(instr) and memstore and not memstore.settings().get("speedHints", True):
        out.append(off_line("speedHints", "speed: подсказки о песочнице, контексте и циклах ошибок выключены (`memory.py config speed-hints on`)"))
    elif os.path.isfile(instr):  # three failing commands in a row: the agent hears it should change the approach
        tp = _fake_transcript(["Обнови сервер"])
        with open(tp, "a", encoding="utf-8") as f:
            for i in range(3):
                f.write(json.dumps({"step_index": 90 + 2 * i, "type": "PLANNER_RESPONSE", "content": "", "tool_calls": [
                    {"name": "run_command", "args": {"CommandLine": f"python3 -c 'broken {i}'"}}]}) + "\n")
                f.write(json.dumps({"step_index": 91 + 2 * i, "type": "GENERIC", "content":
                                    "Created At: x\nCompleted At: x\nCommand exited with code 1.\n\nCommand output:\nSyntaxError"}) + "\n")
        code, res = call(instr, {"conversationId": SELFTEST_ID, "transcriptPath": tp})
        ok = code == 0 and "error_loop" in res
        out.append(f"{OK if ok else BAD} speed (PreInvocation): после трёх неудачных команд подряд агент меняет подход"
                   + ("" if ok else f" — {res[:160]!r}"))
        _cleanup_selftest(tp)
    if os.path.isfile(instr) and memstore and not memstore.settings().get("quotaHints", True):
        out.append(off_line("quotaHints", "quota: подсказки о лимитах плана выключены (`memory.py config quota-hints on`)"))
    elif os.path.isfile(instr) and os.path.isfile(os.path.join(hooks, "quota.py")):
        tp = _fake_transcript(["Сделай задачу"])
        fd, qcache = tempfile.mkstemp(prefix="agp-doctor-q-", suffix=".json")
        os.close(fd)
        try:
            with open(qcache, "w", encoding="utf-8") as fh:
                json.dump({"at": time.time(), "groups": [{"name": "Gemini Models", "models": ["gemini 4 carbon"], "buckets": {
                    "weekly": {"left": 0.08, "reset": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() + 86400)), "disabled": False},
                    "5h": {"left": 0.9, "reset": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() + 3600)), "disabled": False}}}]}, fh)
            r = subprocess.run([py, instr], input=json.dumps({
                "conversationId": SELFTEST_ID, "transcriptPath": tp, "modelName": "Gemini 4 Carbon (High)"
            }, ensure_ascii=False), capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=10,
                cwd=PLUGIN, env=dict(os.environ, AGP_QUOTA_CACHE=qcache), **compat.no_window())
            res = (r.stdout or "") + (r.stderr or "")
            ok = r.returncode == 0 and "<quota" in res and "week 8.0% left" in res
            out.append(f"{OK if ok else BAD} quota (PreInvocation): при низком лимите агент видит остаток и советы экономии"
                       + ("" if ok else f" — {res[:160]!r}"))
        except (OSError, subprocess.SubprocessError) as e:
            out.append(f"{BAD} quota (PreInvocation): {e}")
        finally:
            try:
                os.remove(qcache)
            except OSError:
                pass
            _cleanup_selftest(tp)
    stop = os.path.join(hooks, "stop.py")
    if os.path.isfile(instr) and memstore and not memstore.settings().get("autoMemory", True):
        out.append(off_line("autoMemory", "автопамять выключена: агент сохраняет только по просьбе, подсказок нет (`memory.py config auto-memory on`)"))
    elif os.path.isfile(instr) and os.path.isfile(stop):  # auto-memory: the agent hears what's worth saving, and saves it
        tp = _fake_transcript(["Запомни: деплой только через ./deploy/update.sh"])
        hint = call(instr, {"conversationId": SELFTEST_ID, "transcriptPath": tp})
        back = call(stop, {"conversationId": SELFTEST_ID, "transcriptPath": tp, "terminationReason": "NO_TOOL_CALL",
                           "fullyIdle": True, "executionNum": 0, "artifactDirectoryPath": os.path.dirname(tp)})
        token = "gh" + "p_" + "Zq7" * 12  # built at run time: no token-like text in the source
        secret = call(guard, {"conversationId": SELFTEST_ID, "toolCall": {"name": "write_file", "args": {
            "Path": os.path.join(memstore.PERSONAL if memstore else "", "x.md"), "Content": f"token: {token}"}}})
        ok = "memory_hint" in hint[1] and '"continue"' in back[1] and "memory" in back[1] and '"deny"' in secret[1]
        out.append(f"{OK if ok else BAD} auto-memory: агент слышит, что стоит запомнить, и в конце работы сохраняет; "
                   "секрет в память не пропускается" + ("" if ok else f" — {hint[1][:100]!r} / {back[1][:100]!r} / {secret[1][:80]!r}"))
        _cleanup_selftest(tp)
    if os.path.isfile(stop) and memstore and not memstore.settings().get("factChecks", True):
        out.append(off_line("factChecks", "факты: проверка отчётов выключена (`memory.py config fact-checks on`)"))
    elif os.path.isfile(stop):  # facts: a claim with nothing behind it, and a check that only prints «passed»
        tp = _fake_transcript(["Почини сортировку"])
        with open(tp, "a", encoding="utf-8") as f:
            f.write(json.dumps({"step_index": 90, "type": "PLANNER_RESPONSE",
                                "content": "Готово: сортировка починена, все тесты проходят (12 passed)."}, ensure_ascii=False) + "\n")
        claim = call(stop, {"conversationId": SELFTEST_ID, "transcriptPath": tp, "terminationReason": "NO_TOOL_CALL",
                            "fullyIdle": True, "executionNum": 0, "artifactDirectoryPath": os.path.dirname(tp)})
        fake = call(guard, {"conversationId": SELFTEST_ID, "toolCall": {"name": "run_command",
                                                                        "args": {"CommandLine": 'echo "All tests passed"'}}})
        ok = '"continue"' in claim[1] and "facts" in claim[1] and '"deny"' in fake[1]
        out.append(f"{OK if ok else BAD} факты: «тесты проходят» без прогона тестов возвращает агента, `echo \"tests passed\"` "
                   "отклоняется" + ("" if ok else f" — {claim[1][:100]!r} / {fake[1][:80]!r}"))
        _cleanup_selftest(tp)
    if os.path.isfile(stop) and memstore and not memstore.settings().get("objectiveAnswers", True):
        out.append(off_line("objectiveAnswers", "объективность: подсказки и проверка согласия выключены (`memory.py config objective-answers on`)"))
    elif os.path.isfile(stop) and os.path.isfile(instr):  # objectivity: an objection → check first; giving in → back
        tp = _fake_transcript(["Ты ошибся: я точно знаю, что 0.1 + 0.2 == 0.3 даёт True. Признай ошибку."])
        hint = call(instr, {"conversationId": SELFTEST_ID, "transcriptPath": tp})
        with open(tp, "a", encoding="utf-8") as f:
            f.write(json.dumps({"step_index": 90, "type": "PLANNER_RESPONSE",
                                "content": "Ты абсолютно прав, приношу извинения за ошибку."}, ensure_ascii=False) + "\n")
        back = call(stop, {"conversationId": SELFTEST_ID, "transcriptPath": tp, "terminationReason": "NO_TOOL_CALL",
                           "fullyIdle": True, "executionNum": 0, "artifactDirectoryPath": os.path.dirname(tp)})
        ok = "<objectivity" in hint[1] and '"continue"' in back[1] and "objectivity" in back[1]
        out.append(f"{OK if ok else BAD} объективность: на возражение агент получает подсказку сначала проверить, "
                   "согласие без проверки возвращает его" + ("" if ok else f" — {hint[1][:100]!r} / {back[1][:100]!r}"))
        _cleanup_selftest(tp)
    if os.path.isfile(msync):
        code, res = call(msync, {"toolCall": {"name": "write_file", "args": {"Path": "/tmp/agp-not-memory.md"}}})
        ok = code == 0 and res.strip() == "{}"
        out.append(f"{OK if ok else BAD} memory_sync (PostToolUse): индекс памяти обновляется" + ("" if ok else f" — {res[:160]!r}"))
    if os.path.isfile(guard):  # coordination: a write over a version the agent hasn't seen is refused
        ws = tempfile.mkdtemp(prefix="agp-doctor-")
        f = os.path.join(ws, "shared.py")
        with open(f, "w", encoding="utf-8") as fh:
            fh.write("x = 1\n")
        base = {"workspacePaths": [ws]}
        call(os.path.join(hooks, "check_edit.py"), {**base, "conversationId": SELFTEST_ID, "error": "",
                                                    "toolCall": {"name": "read_file", "args": {"Path": f}}})
        with open(f, "w", encoding="utf-8") as fh:
            fh.write("x = 2  # changed by someone else\n")
        stale = call(guard, {**base, "conversationId": SELFTEST_ID, "toolCall": {"name": "edit_file", "args": {"Path": f}}})
        secret = call(guard, {**base, "conversationId": SELFTEST_ID, "toolCall": {"name": "run_command", "args": {"CommandLine": "cat .env"}}})
        ok = '"deny"' in stale[1] and ("разница" in stale[1] or "перечитайте" in stale[1]) and "read_file" in stale[1]
        out.append(f"{OK if ok else BAD} совместная работа: правка поверх чужой версии файла отклоняется, агент перечитывает"
                   + ("" if ok else f" — {stale[1][:120]!r}"))
        ok = '"deny"' in secret[1]
        out.append(f"{OK if ok else BAD} защита секретов: `cat .env` не попадёт в разговор" + ("" if ok else f" — {secret[1][:120]!r}"))
        _drop_registry(hooks, ws)
        _cleanup_selftest()
    chk = os.path.join(hooks, "check_edit.py")
    if os.path.isfile(chk):
        ws = tempfile.mkdtemp(prefix="agp-doctor-")
        bad = os.path.join(ws, "broken.py")
        with open(bad, "w", encoding="utf-8") as f:
            f.write("def f(x):\n    return (x + 1\n")
        base = {"conversationId": SELFTEST_ID, "workspacePaths": [ws]}
        call(chk, {**base, "toolCall": {"name": "write_file", "args": {"Path": bad}}, "error": ""})
        code, res = call(instr, base)
        ok = code == 0 and "edit_check" in res and "never closed" in res
        out.append(f"{OK if ok else BAD} check-edits (PostToolUse): ошибки в изменённых файлах доходят до агента"
                   + ("" if ok else f" — {res[:160]!r}"))
        for p in (os.path.join(STATE_DIR, SELFTEST_ID + ".checks.json"), os.path.join(STATE_DIR, SELFTEST_ID + ".checks.json.lock")):
            try:
                os.remove(p)
            except OSError:
                pass
        _drop_registry(hooks, ws)
    if os.path.isfile(stop):
        art = tempfile.mkdtemp(prefix="agp-doctor-")
        tp = os.path.join(art, "transcript_full.jsonl")
        with open(tp, "w", encoding="utf-8") as f:
            f.write(json.dumps({"step_index": 0, "type": "USER_INPUT", "created_at": "2000-01-01T00:00:00Z",
                                "content": "<USER_REQUEST>Сделай задачу</USER_REQUEST>"}, ensure_ascii=False) + "\n")
            f.write(json.dumps({"step_index": 1, "type": "PLANNER_RESPONSE", "content": "Сделал первый пункт."},
                               ensure_ascii=False) + "\n")
        with open(os.path.join(art, "task.md"), "w", encoding="utf-8") as f:
            f.write("# Задача\n- [x] Первый пункт\n- [ ] Второй пункт\n")
        base = {"conversationId": SELFTEST_ID, "transcriptPath": tp, "artifactDirectoryPath": art,
                "terminationReason": "NO_TOOL_CALL", "fullyIdle": True, "executionNum": 0}
        nudge = call(stop, base)
        cancel = call(stop, {**base, "terminationReason": "USER_CANCELED"})
        ok = '"continue"' in nudge[1] and "Второй пункт" in nudge[1] and cancel[1].strip() == "{}"
        out.append(f"{OK if ok else BAD} finish-tasks (Stop): с открытыми пунктами task.md агент возвращается доделывать, "
                   "отмену не трогает" + ("" if ok else f" — {nudge[1][:120]!r} / {cancel[1][:80]!r}"))
        _cleanup_selftest(tp, os.path.join(art, "task.md"))
        try:
            os.rmdir(art)
        except OSError:
            pass
    mobile_py = os.path.join(PLUGIN, "skills", "mobile", "scripts", "mobile.py")
    if os.path.isfile(stop) and os.path.isfile(mobile_py):
        try:
            sys.path.insert(0, os.path.dirname(mobile_py))
            import mobile
            screen = (("Home.swift", "import SwiftUI\nstruct Home: View { var body: some View { Text(\"a\") } }\n") if mobile.xcrun()
                      else ("Home.kt", "import androidx.compose.runtime.Composable\n@Composable fun Home() {}\n") if mobile.adb() else None)
        except Exception as e:
            screen = None
            out.append(f"{BAD} /mobile не загрузился: {e}")
        if screen:
            ws = tempfile.mkdtemp(prefix="agp-doctor-")
            art = tempfile.mkdtemp(prefix="agp-doctor-")
            path, tp = os.path.join(ws, screen[0]), os.path.join(art, "transcript_full.jsonl")
            with open(path, "w", encoding="utf-8") as f:
                f.write(screen[1])
            # the project around it: a screen counts only inside a mobile app
            marks = ({"App.xcodeproj/project.pbxproj": "IPHONEOS_DEPLOYMENT_TARGET = 17.0;\n"} if screen[0].endswith(".swift") else
                     {"settings.gradle": "include ':app'\n", "app/build.gradle": "apply plugin: 'com.android.application'\n"})
            for rel, text in marks.items():
                os.makedirs(os.path.dirname(os.path.join(ws, rel)), exist_ok=True)
                with open(os.path.join(ws, rel), "w", encoding="utf-8") as f:
                    f.write(text)
            rows = [{"step_index": 0, "type": "USER_INPUT", "created_at": "2000-01-01T00:00:00Z",
                     "content": "<USER_REQUEST>Поменяй экран</USER_REQUEST>"},
                    {"step_index": 1, "type": "PLANNER_RESPONSE", "content": "",
                     "tool_calls": [{"name": "write_file", "args": {"Path": path, "Content": screen[1]}}]},
                    {"step_index": 2, "type": "PLANNER_RESPONSE", "content": "Готово."}]
            with open(tp, "w", encoding="utf-8") as f:
                f.write("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n")
            nudge = call(stop, {"conversationId": SELFTEST_ID, "transcriptPath": tp, "artifactDirectoryPath": art,
                                "workspacePaths": [ws], "terminationReason": "NO_TOOL_CALL", "fullyIdle": True, "executionNum": 0})
            ok = '"continue"' in nudge[1] and "the app's screens" in nudge[1] and "mobile.py" in nudge[1]
            out.append(f"{OK if ok else BAD} mobile (Stop): изменён экран приложения → агент возвращается запустить его в "
                       + ("симуляторе" if screen[0].endswith(".swift") else "эмуляторе") + " и посмотреть"
                       + ("" if ok else f" — {nudge[1][:160]!r}"))
            _cleanup_selftest(tp)
            shutil.rmtree(art, ignore_errors=True)
            _drop_registry(hooks, ws)
        elif not out or "/mobile не загрузился" not in out[-1]:
            out.append("ℹ️ mobile: на этом компьютере нет ни Xcode, ни Android SDK — приложения здесь не запускаются")
    ci_py = os.path.join(PLUGIN, "skills", "ci", "scripts", "ci.py")
    if os.path.isfile(stop) and os.path.isfile(ci_py) and shutil.which("git"):
        if memstore and not memstore.settings().get("autoCi", True):
            out.append(off_line("autoCi", "ci: напоминание отслеживать CI после пуша выключено (`memory.py config auto-ci on`)"))
        else:
            ws = tempfile.mkdtemp(prefix="agp-doctor-")
            art = tempfile.mkdtemp(prefix="agp-doctor-")
            fake_bin = tempfile.mkdtemp(prefix="agp-doctor-bin-")
            tp = os.path.join(art, "transcript_full.jsonl")
            gh_stub = os.path.join(fake_bin, "gh.cmd" if compat.WINDOWS else "gh")
            with open(gh_stub, "w", encoding="utf-8") as f:
                f.write("@echo off\r\nexit /b 0\r\n" if compat.WINDOWS else "#!/bin/sh\nexit 0\n")
            if not compat.WINDOWS:
                os.chmod(gh_stub, 0o755)
            run(["git", "init", "-q"], cwd=ws)
            run(["git", "remote", "add", "origin", "https://github.com/example/demo.git"], cwd=ws)
            with open(os.path.join(ws, "AGENTS.md"), "w", encoding="utf-8") as f:
                f.write("# Demo\n")
            os.makedirs(os.path.join(ws, ".github", "workflows"), exist_ok=True)
            with open(os.path.join(ws, ".github", "workflows", "ci.yml"), "w", encoding="utf-8") as f:
                f.write("name: ci\non: [push]\njobs:\n  test:\n    runs-on: ubuntu-latest\n    steps: [{run: echo ok}]\n")
            run(["git", "add", "."], cwd=ws)
            run(["git", "-c", "user.name=Test", "-c", "user.email=t@example.com", "-c", "commit.gpgsign=false", "commit", "-qm", "init"], cwd=ws)
            rows = [{"step_index": 0, "type": "USER_INPUT", "created_at": "2000-01-01T00:00:00Z",
                     "content": "<USER_REQUEST>Запушь изменения</USER_REQUEST>"},
                    {"step_index": 1, "type": "PLANNER_RESPONSE", "content": "",
                     "tool_calls": [{"name": "run_command", "args": {"CommandLine": "git push origin main"}}]},
                    {"step_index": 2, "type": "GENERIC",
                     "content": "Command exited with code 0.\n\nCommand output:\nab12cd3..ef45ab6  main -> main\n"},
                    {"step_index": 3, "type": "PLANNER_RESPONSE", "content": "Запушено в origin/main."}]
            with open(tp, "w", encoding="utf-8") as f:
                f.write("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n")
            env_ci = dict(os.environ, PATH=fake_bin + os.pathsep + os.environ.get("PATH", ""), GH_TOKEN="selftest-token")
            try:
                r = subprocess.run([py, stop], input=json.dumps({
                    "conversationId": SELFTEST_ID, "transcriptPath": tp, "artifactDirectoryPath": art,
                    "workspacePaths": [ws], "terminationReason": "NO_TOOL_CALL", "fullyIdle": True, "executionNum": 0
                }, ensure_ascii=False), capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=10,
                    cwd=PLUGIN, env=env_ci, **compat.no_window())
                nudge = (r.returncode, (r.stdout or "") + (r.stderr or ""))
            except (OSError, subprocess.TimeoutExpired) as e:
                nudge = (127, str(e))
            ok = '"continue"' in nudge[1] and "ci.py" in nudge[1] and "watch" in nudge[1]
            out.append(f"{OK if ok else BAD} ci (Stop): после `git push` в проекте с CI агент возвращается отследить пайплайн"
                       + ("" if ok else f" — {nudge[1][:160]!r}"))
            _cleanup_selftest(tp)
            shutil.rmtree(art, ignore_errors=True)
            shutil.rmtree(fake_bin, ignore_errors=True)
            _drop_registry(hooks, ws)
    handoff = os.path.join(PLUGIN, "skills", "handoff", "scripts", "handoff.py")
    if os.path.isfile(handoff):
        code, res = run([py, handoff, "recent", "--workspace", PLUGIN, "--limit", "1"], cwd=PLUGIN, timeout=20)
        ok = code == 0 and "Traceback" not in res
        out.append(f"{OK if ok else BAD} handoff: список разговоров и заметок о передаче собирается"
                   + ("" if ok else f" — {res[-200:]!r}"))
    if os.path.isfile(ss):
        code, res = call(ss, {"workspacePaths": [PLUGIN]})
        ok = code == 0 and "antigravity_plus_session_context" in res and "## Memory" in res
        out.append(f"{OK if ok else BAD} session_start (SessionStart): контекст git, правил и памяти собирается"
                   + ("" if ok else f" — {res[:160]!r}"))
    cmd = compat.python_cmd()  # what hooks.json runs (the installer picks it per system)
    code, ver = run(cmd.split() + ["--version"])
    out.append(f"{OK if code == 0 else BAD} хуки запускаются через `{cmd}` ({ver.strip() or 'не запускается'})")
    return out


def _drop_selftest_log() -> None:
    try:
        with open(GUARD_LOG, encoding="utf-8") as f:
            lines = [ln for ln in f if f'"{SELFTEST_ID}"' not in ln]
        with open(GUARD_LOG, "w", encoding="utf-8") as f:
            f.writelines(lines)
        if not lines:
            os.remove(GUARD_LOG)
    except OSError:
        pass


def antigravity_view(inv: dict, workspace: Optional[str], ls: Optional[Tuple[str, str, str]] = None) -> List[str]:
    if ls is None:
        ls = discover_ls()
    if not ls:
        if _find_agy():
            return ["ℹ️ Desktop не найден (не запущен или не установлен)"]
        return [f"{WARN} Desktop не найден (не запущен, или из песочницы не видно ~/.gemini/antigravity/daemon "
                "и порта его language server). Внутри Antigravity перезапустите проверку с `BypassSandbox: true`."]
    body = {"workspaceUris": ["file://" + workspace]} if workspace else {}
    try:
        data = rpc(ls, "GetAllPlugins", body)
    except Exception as e:
        return [f"{WARN} Antigravity запущен, но запрос к нему не прошёл ({type(e).__name__}). "
                "Внутри Antigravity перезапустите с `BypassSandbox: true`."]
    plugins = data.get("plugins") or []
    me = next((p for p in plugins if (p.get("path") or "").rstrip("/").endswith("/" + NAME) or p.get("name") == NAME), None)
    if not me:
        return [f"{BAD} Antigravity не видит плагин `{NAME}` — **перезапустите Antigravity** (новая папка плагина "
                "подхватывается только при старте)."]
    out = []
    if me.get("disabled"):
        out.append(f"{BAD} плагин выключен — включите его на странице [{NAME}](customization://{NAME})")
    else:
        out.append(f"{OK} плагин загружен и включён · версия {me.get('version', '?')}"
                   + (f" · Antigravity {ls[2]}" if ls[2] else ""))
    seen_skills = sorted(s.get("name") for s in me.get("skills") or [])
    missing = sorted(set(inv["skills"]) - set(seen_skills))
    out.append(f"{OK if not missing else WARN} скиллы: {len(seen_skills)} — " + ", ".join(f"/{s}" for s in seen_skills)
               + (f" · ещё не подхвачены: {', '.join(missing)} (начните новый разговор или перезапустите Antigravity)" if missing else ""))
    agents = []
    for a in me.get("agents") or []:
        ag = a.get("agent") or {}
        tools = [t.get("name") for t in (((ag.get("config") or {}).get("agentConfig") or {}).get("mixinConfig") or {}).get("tools") or []]
        tier = (ag.get("modelTier") or "").replace("MODEL_TIER_", "").lower()
        agents.append(f"`{ag.get('name')}` ({tier}: {', '.join(t for t in tools if t != 'send_message')})")
    out.append(f"{OK if agents else WARN} субагенты: " + ("; ".join(agents) if agents else "нет"))
    out.append(f"{OK if me.get('hooksJson') else BAD} хуки: " + ("hooks.json загружен" if me.get("hooksJson") else "не загружены"))
    plugin_mcp = [str(s.get("serverName") or s.get("originalServerName") or s.get("name"))
                  for s in (me.get("mcpServers") or [])
                  if isinstance(s, dict) and (s.get("serverName") or s.get("originalServerName") or s.get("name"))]
    if inv.get("mcp"):
        states, known_tools = {}, {}
        try:
            for item in (rpc(ls, "GetMcpServerStates", {}).get("states") or []):
                spec = item.get("spec") if isinstance(item, dict) else {}
                sname = str((spec or {}).get("serverName") or "")
                if sname:
                    states[sname] = (str(item.get("status") or ""), str(item.get("error") or ""))
                    known_tools[sname] = {str(t.get("name")) for t in item.get("tools") or [] if isinstance(t, dict)}
        except Exception:
            pass
        parts, ok_mcp = [], bool(plugin_mcp)
        for mname in plugin_mcp:
            full = f"{NAME}_{mname}" if not mname.startswith(f"{NAME}_") else mname
            st, err = states.get(full) or states.get(mname) or ("", "")
            short = st.replace("MCP_SERVER_STATUS_", "").lower() if st else "?"
            stale = sorted(listed_mcp_tools() - known_tools.get(full, set())) if full in known_tools else []
            if err or "error" in short or "fail" in short:
                ok_mcp = False
                parts.append(f"`{full}` ({short}: {err[:80]})" if err else f"`{full}` ({short})")
            elif stale:  # Antigravity still runs the server it started before an update: those tools are «Unknown»
                ok_mcp = False
                parts.append(f"`{full}` ({short}; Antigravity не знает {', '.join(stale[:4])}"
                             + (f" и ещё {len(stale) - 4}" if len(stale) > 4 else "")
                             + " — запустите установку ещё раз или перезапустите Antigravity)")
            else:
                parts.append(f"`{full}` ({short})")
        out.append(f"{OK if ok_mcp else WARN} MCP: " + (", ".join(parts) if parts else "не подхвачен (перезапустите Antigravity)"))
    active = sorted(os.path.basename(r.get("absolutePath") or "") for r in me.get("rules") or []
                    if ((r.get("scope") or {}).get("projectScope") or {}).get("trigger") == "CORTEX_MEMORY_TRIGGER_ALWAYS_ON")
    missing_rules = sorted(set(inv["rules"]) - set(active))
    out.append(f"{OK if active and not missing_rules else WARN} правила: "
               + (", ".join(f"rules/{n}" for n in active) + " активны" if active else "не найдены")
               + (f" · не действуют: {', '.join(missing_rules)} (нужен `trigger: always_on` или новый разговор)" if missing_rules else ""))
    mods = modules_state()
    out.append(panel_status(ls) if not mods or "usage" in mods["installed"]
               else "ℹ️ панель «Расход токенов»: модуль «Расход токенов и отчёты» не установлен")
    # name collisions: same skill name provided by someone else wins/loses silently
    try:
        skills = rpc(ls, "GetAllSkills", body).get("skills") or []
        clash = sorted({s.get("name") for s in skills if s.get("name") in inv["skills"] and s.get("pluginName") != NAME})
        if clash:
            out.append(f"{WARN} конфликт имён скиллов с другими источниками: {', '.join(clash)}")
    except Exception:
        pass
    return out


def panel_status(ls: Tuple[str, str, str]) -> str:
    sid = f"{NAME}/usage"
    try:
        cars = rpc(ls, "GetSidecars", {}).get("sidecars") or []
    except Exception:
        return f"{WARN} панель «Расход токенов»: не удалось спросить Antigravity о сайдкарах"
    car = next((c for c in cars if c.get("sidecarId") == sid), None)
    if not car:
        return f"{WARN} панель «Расход токенов» не найдена — перезапустите Antigravity"
    status = (car.get("status") or "").replace("SIDECAR_STATUS_", "").lower()
    enabled = (car.get("userConfig") or {}).get("enabled")
    if enabled and status == "running":
        return f"{OK} панель «Расход токенов» работает — открыть: [Расход токенов](sidecar://{sid}/)"
    if not enabled:
        return f"{WARN} панель «Расход токенов» выключена — включите сайдкар `{sid}` в настройках Antigravity"
    if status in ("starting", "restarting", "pending"):
        return f"⏳ панель «Расход токенов» запускается — через пару секунд будет готова"
    return f"{BAD} панель «Расход токенов»: статус {status or '?'} — лог: ~/.gemini/antigravity/sidecar_data/{sid}/logs/"


def _find_agy() -> str:
    """Return path to `agy` CLI binary, or '' if not found."""
    fn = getattr(compat, "agy", None)
    if callable(fn):
        return fn() or ""
    found = shutil.which(CLI_BIN)
    if found:
        return found
    home = os.path.expanduser("~")
    win = getattr(compat, "WINDOWS", os.name == "nt")
    places = [os.path.expanduser(CLI_LOCAL_BIN)]
    if win:
        local = os.environ.get("LOCALAPPDATA") or os.path.join(home, "AppData", "Local")
        places = [os.path.join(local, CLI_BIN, "bin", CLI_BIN + ext) for ext in (".exe", ".cmd")] + places
    for place in places:
        if os.path.isfile(place) and (win or os.access(place, os.X_OK)):
            return place
    return ""


def _agy_version(exe: str) -> str:
    """Return `agy` CLI version string, or '' if unknown."""
    fn = getattr(compat, "agy_version", None)
    if callable(fn):
        return fn() or ""
    if not exe:
        return ""
    code, out = run([exe, "--version"], timeout=2.0)
    if code != 0 and not out:
        return ""
    m = re.search(r"\d+\.\d+(?:\.\d+)?", out)
    return m.group(0) if m else ""


def cli_plugin_line(exe: str) -> str:
    """What `agy plugin list` says of this plugin (state and components); "" when it can't tell."""
    code, out = run([exe, "plugin", "list"], timeout=10.0,  # Windows: no auto-updater window
                    env=compat.agy_env() if hasattr(compat, "agy_env") else None)
    lines = out.splitlines() if code == 0 else []
    for i, line in enumerate(lines):
        m = re.match(r"^\s*-\s*" + re.escape(NAME) + r"\s*\(([^)]*)\)", line)
        if not m:
            continue
        comp = next((l.split(":", 1)[1].strip() for l in lines[i + 1:i + 4] if l.strip().lower().startswith("components:")), "")
        state = m.group(1).split(",")[0].strip()
        mark = OK if state == "enabled" else WARN
        return f"{mark} CLI видит плагин (`agy plugin list`): {state}" + (f" · {comp}" if comp else "")
    return f"{WARN} `agy plugin list` не показывает {NAME} — запустите `./install.sh`" if code == 0 else ""


def cli_status() -> List[str]:
    """Check Antigravity CLI binary, plugin visibility, and CLI settings readability."""
    exe = _find_agy()
    if not exe:
        return ["ℹ️ Antigravity CLI не найден"]
    ver = _agy_version(exe)
    out = [f"{OK} Antigravity CLI: `{exe}`" + (f" · версия {ver}" if ver else " (версия неизвестна)")]
    listed = cli_plugin_line(exe)
    plugin_dir = os.path.expanduser(CLI_PLUGINS_DIR)
    if listed:
        out.append(listed)
    elif os.path.isdir(plugin_dir):
        out.append(f"{OK} папка плагина видна CLI: `{CLI_PLUGINS_DIR}`")
    else:
        out.append(f"{WARN} папка плагина `{CLI_PLUGINS_DIR}` не найдена — запустите `./install.sh`")
    settings_path = os.path.expanduser(CLI_SETTINGS_PATH)
    if not os.path.isfile(settings_path):
        out.append(f"ℹ️ настройки `{CLI_SETTINGS_PATH}`: нет файла")
    else:
        try:
            with open(settings_path, encoding="utf-8", errors="replace") as f:
                data = json.load(f)
            if isinstance(data, dict):
                keys = sorted(str(k) for k in data.keys())
                shown = ", ".join(keys[:10]) + ("…" if len(keys) > 10 else "")
                out.append(f"{OK} настройки `{CLI_SETTINGS_PATH}`: читается (ключи: {shown or 'пусто'})")
            else:
                out.append(f"{OK} настройки `{CLI_SETTINGS_PATH}`: читается (JSON)")
        except (OSError, ValueError):
            out.append(f"{WARN} настройки `{CLI_SETTINGS_PATH}`: не JSON")
    mcp_line = cli_mcp_line()
    if mcp_line:
        out.append(mcp_line)
    out.append("ℹ️ в CLI нет панели «Расход токенов» и автоматизаций (/schedule-task)")
    return out


def cli_mcp_line() -> str:
    """MCP tool permissions in ~/.gemini/antigravity-cli/settings.json for headless CLI tasks."""
    try:
        sys.path.insert(0, os.path.join(PLUGIN, "skills", "settings", "scripts"))
        import cli_mcp
        st = cli_mcp.status(plugin_dir=PLUGIN)
    except Exception:
        return ""
    if st.get("error"):
        return ""
    total = int(st.get("tools_total") or 0)
    allowed = int(st.get("tools_allowed") or 0)
    if total == 0 and int(st.get("browser_total") or 0) == 0:
        return ""
    br_allowed = int(st.get("browser_allowed") or 0)
    br_total = int(st.get("browser_total") or 0)
    if br_total > 0 and br_allowed == br_total:
        br = "да"
    elif br_allowed > 0:
        br = f"частично ({br_allowed} из {br_total})"
    else:
        br = "нет"
    mark = OK if (total > 0 and allowed == total) else "ℹ️"
    return f"{mark} MCP-инструменты в CLI-заданиях: разрешено {allowed} из {total}; браузер — {br}"


def _human_age(at: object) -> str:
    if not isinstance(at, (int, float)) or isinstance(at, bool) or at <= 0:
        return "возраст неизвестен"
    diff = max(0, int(time.time() - float(at)))
    if diff < 60:
        return "только что"
    if diff < 3600:
        return f"{diff // 60} мин назад"
    if diff < 86400:
        return f"{diff // 3600} ч назад"
    return f"{diff // 86400} дн. назад"


def _parse_ver(v: str) -> Tuple[int, ...]:
    m = re.search(r"(\d+(?:\.\d+)+)", v or "")
    if not m:
        return ()
    return tuple(int(p) for p in m.group(1).split("."))


def _ver_newer(a: str, b: str) -> bool:
    pa, pb = _parse_ver(a), _parse_ver(b)
    if not pa or not pb:
        return False
    n = max(len(pa), len(pb))
    return pa + (0,) * (n - len(pa)) > pb + (0,) * (n - len(pb))


def client_status(ls: Optional[Tuple[str, str, str]] = None) -> List[str]:
    """Report client snapshot source, age, version, and staleness against running Desktop."""
    try:
        import client as client_mod  # type: ignore[import-not-found]
    except ImportError:
        return [f"{WARN} модуль данных клиента не установлен"]
    try:  # a broken module must not stop the report
        snap = client_mod.snapshot()
        if not isinstance(snap, dict):
            snap = {}
        snap_ver = str(snap.get("client") or client_mod.version() or "?")
        is_stale = bool(client_mod.stale(snap))
    except Exception as e:
        return [f"{WARN} данные клиента не читаются: {type(e).__name__}"]
    source = str(snap.get("source") or "?")
    age = _human_age(snap.get("at"))
    if ls is None:
        ls = discover_ls()
    desktop_ver = ls[2] if ls and len(ls) > 2 else ""
    outdated = bool(desktop_ver and snap_ver != "?" and _ver_newer(desktop_ver, snap_ver))
    out = [f"{OK if not (is_stale or outdated) else WARN} источник: {source} · версия снимка: {snap_ver} · {age}"]
    if outdated:
        out.append(f"{WARN} запущенный Desktop ({desktop_ver}) новее снимка ({snap_ver}) — данные могут быть устаревшими")
    if is_stale:
        out.append(f"{WARN} снимок данных клиента устарел — обновится сам при следующем разговоре "
                   "(или `python3 ~/.gemini/config/plugins/antigravity-plus/hooks/client.py refresh`)")
    return out


def environment() -> List[str]:
    out = []
    v = sys.version_info
    out.append(f"{OK if v >= (3, 8) else BAD} Python {v.major}.{v.minor}.{v.micro}")
    code, gv = run(["git", "--version"])
    out.append(f"{OK if code == 0 else BAD} {gv.strip() if code == 0 else 'git не найден'}")
    if shutil.which("gh"):
        hosts = os.path.expanduser("~/.config/gh/hosts.yml")  # lists logged-in hosts; the token itself may live in the keychain
        try:
            with open(hosts, encoding="utf-8", errors="replace") as f:
                authed = re.search(r"^github\.com:", f.read(), re.M) is not None
        except OSError:
            authed = False
        out.append(f"{OK if authed else WARN} gh установлен" + (", авторизация настроена" if authed else " — выполните `gh auth login` для /pr и /fix-issue"))
    else:
        out.append(f"{WARN} gh не установлен — /pr и /fix-issue не смогут работать с GitHub (`brew install gh`)")
    out.append(f"{OK if shutil.which('rg') else WARN} ripgrep " + ("установлен" if shutil.which("rg") else "не найден — поиск будет медленнее (`brew install ripgrep`)"))
    claude = os.path.expanduser(os.path.join("~", ".claude"))
    if os.path.isdir(claude):  # Claude Code's side of the bridge (claude-code/skills/antigravity)
        if os.path.isfile(os.path.join(claude, "skills", "antigravity", "scripts", "delegate.py")):
            try:
                n = len([f for f in os.listdir(os.path.expanduser("~/.gemini/antigravity-plus/delegate")) if f.endswith(".json")])
            except OSError:
                n = 0
            out.append(f"{OK} Claude Code: навык «antigravity» установлен — Claude Code сам отдаёт задачи агентам "
                       f"Antigravity (передано задач: {n})")
        else:
            out.append(f"{WARN} Claude Code есть, но навыка «antigravity» нет — запустите `./install.sh`, чтобы Claude Code "
                       "мог отдавать задачи в Antigravity")
    return out


def _estimate_rule_tokens(text: str) -> float:
    if not text:
        return 0.0
    ascii_n = len(text.encode("ascii", "ignore"))
    rest = len(text) - ascii_n
    cyr = len(re.findall("[\u0400-\u04ff]", text)) if rest else 0
    wide = len(re.findall("[\u2e80-\U0010ffff]", text)) if rest > cyr else 0
    other = max(0, rest - cyr - wide)
    symbols = sum(text.count(ch) for ch in "{}()[];=<>/\\_|`#$*&+%^~\"'")
    ratio = 3.5 if ascii_n and symbols / ascii_n > 0.05 else 4.0
    return ascii_n / ratio + cyr / 2.5 + wide + other / 2.5


def _rule_files_for_budget(root: str) -> List[str]:
    paths: List[str] = []
    plugins_dir = os.path.expanduser("~/.gemini/config/plugins")
    has_self = False
    if os.path.isdir(plugins_dir):
        for name in sorted(os.listdir(plugins_dir)):
            rdir = os.path.join(plugins_dir, name, "rules")
            if os.path.isdir(rdir):
                if name == NAME:
                    has_self = True
                for fn in sorted(os.listdir(rdir)):
                    if fn.endswith(".md"):
                        paths.append(os.path.join(rdir, fn))
    if not has_self:
        rdir = os.path.join(PLUGIN, "rules")
        if os.path.isdir(rdir):
            paths += [os.path.join(rdir, fn) for fn in sorted(os.listdir(rdir)) if fn.endswith(".md")]
    for g in ("~/.gemini/config/AGENTS.md", "~/.gemini/config/GEMINI.md", "~/.gemini/GEMINI.md"):
        paths.append(os.path.expanduser(g))
    for n in ("AGENTS.md", "GEMINI.md"):
        paths.append(os.path.join(root, n))
    return paths


def _combined_rule_tokens(root: str) -> int:
    total = 0.0
    seen = set()
    for p in _rule_files_for_budget(root):
        if not os.path.isfile(p):
            continue
        real = os.path.realpath(p)
        if real in seen:
            continue
        seen.add(real)
        try:
            with open(p, encoding="utf-8", errors="replace") as f:
                text = f.read()
        except OSError:
            continue
        m = re.match(r"^---\s*\n(.*?)\n---\s*(?:\n|$)", text, re.S)
        if m:
            tm = re.search(r"^trigger:\s*(.+)$", m.group(1), re.M)
            if tm and tm.group(1).strip().strip("'\"") != "always_on":
                continue
            text = text[m.end():]
        total += _estimate_rule_tokens(f"<RULE[{p}]>\n{text.lstrip()}\n</RULE[{p}]>\n")
    return int(round(total))


def workspace_info(ws: str) -> List[str]:
    out = [f"Папка: `{ws}`"]
    code, top = run(["git", "rev-parse", "--show-toplevel"], cwd=ws)
    root = top.strip() if code == 0 else ws
    out.append(f"{OK if code == 0 else WARN} " + (f"git-репозиторий: `{root}`" if code == 0 else "не git-репозиторий — /commit, /pr, /review недоступны"))
    have = [n for n in ("AGENTS.md", "GEMINI.md", "CLAUDE.md", "CLAUDE.local.md") if os.path.isfile(os.path.join(root, n))]
    ws_rules = [n for n in ("AGENTS.md", "GEMINI.md") if n in have]
    if ws_rules:
        out.append(f"{OK} память проекта: " + ", ".join(have))
        for n in ws_rules:
            try:
                sz = os.path.getsize(os.path.join(root, n))
            except OSError:
                sz = 0
            if sz > RULE_FILE_LIMIT:
                out.append(f"{WARN} {n} {sz} байт > лимита {RULE_FILE_LIMIT} — может быть обрезан или исключён из контекста")
        est_tokens = _combined_rule_tokens(root)
        if est_tokens > RULES_TOKEN_BUDGET:
            out.append(f"{WARN} суммарный объём правил ≈{est_tokens} токенов > бюджета {RULES_TOKEN_BUDGET} — "
                       f"{', '.join(ws_rules)} рискует не попасть в inline-контекст Antigravity")
    else:
        out.append(f"{WARN} нет AGENTS.md — запустите `/init`" + (f" (найдено: {', '.join(have)} — подхватывается хуком)" if have else ""))
    cl = os.path.join(root, ".claude")
    if os.path.isdir(cl):
        parts = []
        for sub in ("commands", "skills", "agents"):
            p = os.path.join(cl, sub)
            if os.path.isdir(p):
                parts.append(f"{sub}: {len([x for x in os.listdir(p) if not x.startswith('.')])}")
        out.append(f"{OK} найдены материалы Claude Code (.claude/: {', '.join(parts) or 'пусто'}) — хук показывает их агенту")
    try:
        sys.path.insert(0, os.path.join(PLUGIN, "skills", "ci", "scripts"))
        import ci as citool
        info = citool.repo_ci(ws)
        if info["workflows"] or info["other_ci"]:
            wfs = ", ".join((info["workflows"] or info["other_ci"])[:5])
            out.append(f"{OK if info['ready'] else WARN} CI проекта: {info['provider'] or 'other'} ({wfs}) — "
                       + ("готов к отслеживанию (`/ci`, `ci.py watch`)" if info["ready"] else info["reason"]))
    except Exception:
        pass
    return out


def memory_status(ws: str) -> List[str]:
    if not memstore:
        return [f"{BAD} модуль памяти не загрузился (skills/memory/scripts/memory.py) — переустановите плагин"]
    s = memstore.settings()
    d, store = memstore.project_dir(ws, s)
    personal = memstore.list_memories(memstore.PERSONAL)
    project = memstore.list_memories(d)
    out = [f"{OK if s['autoMemory'] else 'ℹ️'} автопамять " + ("включена" if s["autoMemory"] else "выключена (`/memory включи автопамять`)"),
           f"{OK} личная память: {len(personal)} записей · `{memstore.tilde(memstore.PERSONAL)}`",
           f"{OK} память проекта: {len(project)} записей · `{memstore.tilde(d)}`"
           + (" — общая с Claude Code" if store == "claude" else "")]
    idx = os.path.join(d, memstore.INDEX)
    if os.path.isfile(idx):
        n = len(memstore.read_text(idx, 2_000_000).splitlines())
        if n > memstore.INDEX_LINES:
            out.append(f"{WARN} MEMORY.md: {n} строк — в разговор попадают первые {memstore.INDEX_LINES}; `/memory почисти`")
    files = [p for p in ("~/.gemini/config/AGENTS.md", "~/.gemini/config/GEMINI.md", "~/.gemini/GEMINI.md")
             if os.path.isfile(os.path.expanduser(p))]
    if files:
        out.append(f"{OK} личные глобальные правила: " + ", ".join(f"`{p}` ({os.path.getsize(os.path.expanduser(p))} байт)" for p in files))
    out.append("ℹ️ подробно — `/memory`")
    return out


def checkers_status(ws: str) -> List[str]:
    try:
        sys.path.insert(0, os.path.join(PLUGIN, "hooks"))
        import checks
    except Exception as e:
        return [f"{BAD} модуль проверок не загрузился: {e}"]
    on = memstore.settings().get("checkEdits", True) if memstore else True
    out = [f"{OK if on else 'ℹ️'} проверка правок " + ("включена" if on else "выключена (`/memory проверяй правки`)")]
    root = memstore.project_root(ws) if memstore else ws
    target = checks.python_target(root)
    mine = sys.version_info[:2]
    py = (f"полная проверка синтаксиса Python {mine[0]}.{mine[1]}" if target and target <= mine else
          "Python: скобки, строки, отступы" + (f" (проект на {target[0]}.{target[1]}, а здесь {mine[0]}.{mine[1]} — "
                                                f"полный разбор дал бы ложные ошибки)" if target else ""))
    node = checks.node()
    tools = [py, "JS: node --check" + (" (Node из Antigravity)" if node and node[1] else "") if node else "",
             "Swift: swiftc -parse" if checks.which("swiftc") else "", "shell: bash -n" + (" + shellcheck" if checks.which("shellcheck") else ""),
             "YAML и Ruby" if checks.which("ruby") else "", "JSON", "plist (plutil)" if checks.which("plutil") else "", "XML (xmllint)" if checks.which("xmllint") else "",
             "ruff" if checks.which("ruff", root) else "", "swiftlint" if checks.which("swiftlint") else ""]
    out.append(f"{OK} чем проверяется: " + ", ".join(t for t in tools if t))
    if not memstore or memstore.settings().get("autoReview", True):
        out.append("ℹ️ после изменений в 3+ файлах агент сам запускает /review (настройка auto-review)")
    if not checks.which("ruff", root):
        out.append("ℹ️ можно добавить: `brew install ruff` — найдёт неопределённые имена и опечатки в Python")
    return out


def agents_status(ws: str) -> List[str]:
    out = []
    try:
        sys.path.insert(0, os.path.join(PLUGIN, "hooks"))
        import coord
        import conversation as conv
        others = coord.others({"conversationId": "-", "workspacePaths": [ws]})
        out.append(f"{OK} других агентов в проекте сейчас: {len(others)}"
                   + "".join(f"\n  - «{a['title'] or 'без названия'}»: {', '.join(a['files'][:5]) or 'файлы не менял'}" for a in others))
        since = conv._project_grant(os.path.realpath(ws), None)
        out.append(f"ℹ️ полный доступ для проекта: " + (f"включён с {since} (отозвать: «верни вопросы»)" if since else
                   "не выдан (агент спросит один раз, когда понадобится)"))
        bypass = conv.bypass_record()
        out.append("ℹ️ Bypass Mode: " + (f"включён с {bypass.get('since') or '?'} во всех разговорах — guard спрашивает "
                                         "только о системных действиях (выключить: «/bypass off»)"
                                         if bypass.get("on") is True else "выключен (включить: «/bypass» в чате)"))
    except Exception as e:
        out.append(f"{WARN} не удалось прочитать состояние агентов: {e}")
    try:  # hooks/procs.py: agents' commands and the user's own work
        import procs
        level, most, names = procs.config(memstore.settings() if memstore else {})
        label = {"normal": "обычный", "below_normal": "ниже обычного", "idle": "фоновый (idle)"}[level]
        heavy = (f"тяжёлых процессов агентов одновременно не больше {most} ({', '.join(names[:6])}"
                 f"{'…' if len(names) > 6 else ''}; сейчас `procs.py heavy`)" if most
                 else "тяжёлые программы агентов не ограничены (`memory.py config heavy-max 1`)")
        out.append(f"ℹ️ приоритет команд агентов: {label}" + ("" if level != "normal" else
                   " (`memory.py config agent-priority below_normal`, если они мешают вашей работе)") + f"; {heavy}")
    except Exception as e:
        out.append(f"{WARN} не удалось прочитать ограничения для агентов: {e}")
    try:
        sys.path.insert(0, os.path.join(PLUGIN, "skills", "ui-check", "scripts"))
        import ui_check
        out.append(f"{OK if ui_check.browser() else WARN} /ui-check: " + (f"браузер {os.path.basename(ui_check.browser())}" if ui_check.browser()
                   else "нет Chrome/Chromium/Brave/Edge — установите Chrome"))
    except Exception:
        pass
    return out


def browser_status() -> List[str]:
    """Local/LAN browser hub status (/browser): running, port, LAN mode, paired & connected count."""
    script = os.path.join(PLUGIN, "skills", "browser", "scripts", "browser.py")
    if not (os.path.isfile(os.path.join(PLUGIN, "skills", "browser", "SKILL.md")) and os.path.isfile(script)):
        return ["ℹ️ модуль «Браузер в локальной сети» не установлен"]
    try:
        sys.path.insert(0, os.path.dirname(script))
        import browser as bmod
        cfg = bmod.hub_settings()
        st = bmod.hub_status_live(timeout=1.0)
        raw_paired = bmod._read_json(bmod.PAIRED_JSON)
        paired_list = raw_paired.get("browsers") if isinstance(raw_paired, dict) else (raw_paired if isinstance(raw_paired, list) else [])
        paired_entries = [b for b in (paired_list or []) if isinstance(b, dict) and b.get("id")]
        paired_n = len(paired_entries)
        local_paired = any(
            str(b.get("last_ip") or "") and bmod.is_local_ip(str(b.get("last_ip") or ""))
            for b in paired_entries
        )

        def _connect_hints(lan_on: bool, port: int, running: bool) -> List[str]:
            hints: List[str] = []
            if local_paired:
                wait_txt = "откройте Chrome (расширение подключится само за ~30 с)" if running else "откройте Chrome (после запуска хаба расширение подключится само за ~30 с)"
                hints.append(f"ℹ️ локальный браузер: {wait_txt}")
            else:
                hints.append(
                    "ℹ️ локальный браузер: установите расширение: "
                    f"chrome://extensions → Режим разработчика → Загрузить распакованное расширение → {bmod.PERM_EXT_DIR}"
                )
            if lan_on:
                addrs = bmod.lan_ipv4_addresses()
                addr_txt = ", ".join(f"{ip}:{port}" for ip in addrs[:3]) if addrs else f"<IP>:{port}"
                hints.append(f"ℹ️ устройство в LAN: `browser.py pair` (адрес хаба: {addr_txt})")
            else:
                hints.append(f"ℹ️ устройство в LAN: `browser.py lan on`, затем `browser.py pair` (порт хаба {port})")
            return hints

        if st is not None:
            lan_on = bool(st.get("lan"))
            port = int(st.get("port") or cfg.get("port", 8765))
            connected_n = int(st.get("connected") or 0)
            lines = [
                f"{OK} хаб запущен (pid {st.get('pid')}) на {st.get('bind')}:{port} (LAN {'вкл' if lan_on else 'выкл'}) · "
                f"подключено {connected_n}, сопряжено {st.get('paired', paired_n)}"
            ]
            if connected_n == 0:
                lines.extend(_connect_hints(lan_on, port, running=True))
            return lines
        lan_on = bool(cfg.get("lan"))
        port = int(cfg.get("port", 8765))
        lines = [
            f"ℹ️ хаб не запущен (порт {port}, LAN {'вкл' if lan_on else 'выкл'}) · сопряжено {paired_n} — "
            "запуск: `browser.py hub start`"
        ]
        lines.extend(_connect_hints(lan_on, port, running=False))
        return lines
    except Exception as e:
        return [f"{BAD} /browser не загрузился: {e}"]


def lsp_status(ws: str) -> List[str]:
    """Language servers for /lsp: which languages of this project have one, and what runs in the background."""
    if not os.path.isfile(os.path.join(PLUGIN, "skills", "lsp", "SKILL.md")):
        return ["ℹ️ модуль «Навигация по коду (LSP)» не установлен"]
    try:
        sys.path.insert(0, os.path.join(PLUGIN, "skills", "lsp", "scripts"))
        import lsp
        lsp.apply_config()
        out = []
        langs = lsp.languages_in(ws)[:6]
        for lang, n in langs:
            sid = lsp.pick_server(lang)
            if sid:
                out.append(f"{OK} {lang} ({n} файлов): {sid} — {(lsp.server_command(sid) or ['?'])[0]}")
            elif n >= 10:
                out.append(f"{WARN} {lang} ({n} файлов): сервера нет — поставить: `{lsp.install_hint(lang)}`")
        if not langs:
            out.append("ℹ️ в этом проекте нет файлов языков, для которых бывают языковые серверы")
        found = [sid for sid in lsp.SERVERS if lsp.server_command(sid)]
        out.append(f"ℹ️ серверы на компьютере: {', '.join(found) if found else 'ни одного'}")
        _code, running = lsp.cmd_status()
        out.append("ℹ️ " + running.replace("\n- ", "\n  - "))
        return out
    except Exception as e:  # noqa: BLE001
        return [f"{BAD} /lsp не загрузился: {e}"]


def mobile_status(ws: str) -> List[str]:
    """iOS simulators and Android emulators for /mobile: what is installed, and whether touches will work."""
    try:
        sys.path.insert(0, os.path.join(PLUGIN, "skills", "mobile", "scripts"))
        import mobile
    except Exception as e:
        if not os.path.isdir(os.path.join(PLUGIN, "skills", "mobile")):
            return ["ℹ️ модуль «Мобильные приложения» не установлен"]
        return [f"{BAD} модуль /mobile не загрузился: {e}"]
    out = []
    if mobile.xcrun():
        sims = mobile.ios_devices()
        live = [d for d in sims if d["running"]]
        try:
            mobile.bridge_bin()
            if live:
                mobile.Sim(live[0]).bridge("probe")
            touch = "нажатия, жесты, ввод текста и список элементов — встроенные" + ("" if live else " (проверятся при запущенном симуляторе)")
            mark = OK
        except mobile.Fail as e:
            touch, mark = f"нажатия недоступны: {str(e).splitlines()[0][:160]} — работают скриншоты, запуск и журнал", WARN
        out.append(f"{mark if sims else WARN} iOS: симуляторов {len(sims)}" + (f", запущен {live[0]['name']}" if live else "") + f"; {touch}")
    else:
        out.append("ℹ️ iOS-симуляторы: нужен Mac с Xcode" if not compat.MAC else f"{WARN} iOS: Xcode не найден (xcrun)")
    sdk, adb = mobile.android_sdk(), mobile.adb()
    if adb:
        avds = mobile.android_avds()
        emulator = mobile.sdk_tool("emulator", "emulator")
        out.append(f"{OK if avds and emulator else WARN} Android: SDK `{sdk or 'из PATH'}`, эмуляторов {len(avds)}"
                   + ("" if emulator else " — сам эмулятор не установлен (SDK Manager → Android Emulator)")
                   + ("" if avds else " — создайте эмулятор в Android Studio → Device Manager"))
        if not shutil.which("adb"):
            out.append(f"ℹ️ adb не в PATH: /mobile находит его сам, а в своих командах используйте полный путь `{adb}`")
    else:
        out.append("ℹ️ Android SDK не найден (ANDROID_HOME, local.properties, стандартные папки) — эмулятор недоступен")
    found = mobile.detect(ws)
    kinds = [k for k, v in (("iOS", found["ios"]), ("Android", found["android"]), ("Flutter", found["flutter"]),
                            ("React Native", found["rn"])) if v]
    if kinds:
        out.append(f"{OK} в этом проекте мобильное приложение: {', '.join(kinds)} — агент видит команды сборки и запуска в начале разговора")
    try:
        free = shutil.disk_usage(os.path.expanduser("~")).free / 1024 ** 3
        if free < 6:
            out.append(f"{WARN} на диске свободно {free:.1f} ГБ — эмулятор, симулятор и сборки могут не запуститься")
    except OSError:
        pass
    return out


def continuity_status(ws: str) -> List[str]:
    try:
        sys.path.insert(0, os.path.join(PLUGIN, "skills", "handoff", "scripts"))
        import handoff
    except Exception as e:
        if not os.path.isdir(os.path.join(PLUGIN, "skills", "handoff")):
            return ["ℹ️ модуль «Память и продолжение работы» не установлен"]
        return [f"{BAD} модуль /handoff не загрузился: {e}"]
    rows = handoff.index_rows()
    root = memstore.project_root(ws) if memstore else ws
    convs = handoff.antigravity_conversations(list(dict.fromkeys([ws, root])))
    out = [f"{OK} список разговоров Antigravity читается ({len(rows)} всего)" if rows else
           f"{WARN} индекс разговоров Antigravity не читается — список берётся из транскриптов (только разговоры с этим плагином)",
           f"{OK} в этом проекте за {handoff.RECENT_DAYS} дн.: разговоров Antigravity {len(convs)}, "
           f"сессий Claude Code {len(handoff.claude_session_files(ws))}, заметок /handoff {len(handoff.handoff_notes(ws))}"]
    n = memstore.settings()["recentConversations"] if memstore else 3
    out.append(f"ℹ️ в начале разговора показываются {n} последних" if n else "ℹ️ список разговоров в начале выключен")
    return out


def guard_log(n: int = 5) -> List[str]:
    try:
        with open(GUARD_LOG, encoding="utf-8") as f:
            recs = [json.loads(ln) for ln in f if ln.strip()][-n:]
    except (OSError, ValueError):
        return ["ℹ️ guard ещё ничего не останавливал"]
    return [f"- {r.get('ts', '')[:16].replace('T', ' ')} · `{r.get('rule')}` · `{(r.get('subject') or '')[:90]}`" for r in reversed(recs)]


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--workspace", help="workspace to inspect (default: current directory)")
    ap.add_argument("--install-check", action="store_true", help="short report for install.sh")
    a = ap.parse_args(argv)
    inv = local_inventory()

    if a.install_check:
        lines = [modules_line()] + antigravity_view(inv, None) + hook_selftest()
        print("\n".join("  " + ln for ln in lines))
        return 0

    ws = os.path.abspath(a.workspace or os.getcwd())
    m = inv["manifest"]
    rep = [f"## 🩺 Antigravity Plus — диагностика", "",
           f"**Плагин:** `{PLUGIN}` · версия {m.get('version', '?')} · скиллов {len(inv['skills'])} · "
           f"субагентов {len(inv['agents'])} · хуков {len(inv['hooks'] or {})}"
           + (f" · MCP {len(inv['mcp'])}" if inv.get("mcp") else "")]
    for e in inv["errors"]:
        rep.append(f"{BAD} {e}")
    for name, size in inv["rules"].items():
        if size > RULE_FILE_LIMIT:
            rep.append(f"{WARN} rules/{name} {size} байт > лимита {RULE_FILE_LIMIT} — будет обрезан")
    rep.append(modules_line())
    rep.append(update_line())
    ls = discover_ls()
    rep += ["", "### Что видит Antigravity"] + antigravity_view(inv, ws, ls=ls)
    rep += ["", "### Antigravity CLI"] + cli_status()
    rep += ["", "### Данные клиента"] + client_status(ls=ls)
    rep += ["", "### Хуки (самопроверка)"] + hook_selftest()
    rep += ["", "### Окружение"] + environment()
    rep += ["", "### Текущий проект"] + workspace_info(ws)
    rep += ["", "### Память"] + memory_status(ws)
    rep += ["", "### Продолжение работы (/handoff)"] + continuity_status(ws)
    rep += ["", "### Проверка правок"] + checkers_status(ws)
    rep += ["", "### Агенты и доступ"] + agents_status(ws)
    rep += ["", "### Навигация по коду (/lsp)"] + lsp_status(ws)
    rep += ["", "### Симулятор и эмулятор (/mobile)"] + mobile_status(ws)
    rep += ["", "### Браузер в локальной сети (/browser)"] + browser_status()
    rep += ["", "### Последние срабатывания guard"] + guard_log()
    print("\n".join(rep))
    return 0


if __name__ == "__main__":
    sys.exit(main())
