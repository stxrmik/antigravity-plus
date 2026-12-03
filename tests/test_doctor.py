"""Tests for doctor.py: Antigravity CLI section, client data section, and CLI-only machine behavior."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time

PLUGIN, SP = sys.argv[1], sys.argv[2]
sys.path.insert(0, os.path.join(PLUGIN, "skills", "doctor", "scripts"))
sys.path.insert(0, os.path.join(PLUGIN, "hooks"))

import compat  # noqa: E402
import doctor  # noqa: E402

ok = True


def check(name: str, cond: bool, got: object = "") -> None:
    global ok
    ok &= bool(cond)
    print(f"{'✅' if cond else '❌'} {name}" + ("" if cond else f" → {got!r}"))


HOME = os.environ["HOME"]
SAVED_PATH = os.environ.get("PATH", "")

# 1. CLI not found → single informational line, no error
empty_bin = os.path.join(SP, "empty_bin")
os.makedirs(empty_bin, exist_ok=True)
os.environ["PATH"] = empty_bin
if hasattr(compat, "_AGY_VERSION"):
    compat._AGY_VERSION = None
lines = doctor.cli_status()
check("CLI not found -> single line without error",
      lines == ["ℹ️ Antigravity CLI не найден"], lines)

# 2. Fake agy in PATH + settings.json with secret-like value (must never be printed)
fake_bin = os.path.join(SP, "fake_bin")
os.makedirs(fake_bin, exist_ok=True)
if compat.WINDOWS:
    fake_agy = os.path.join(fake_bin, "agy.cmd")
    with open(fake_agy, "w", encoding="utf-8") as f:
        f.write("@echo off\necho agy version 1.5.16\n")
else:
    fake_agy = os.path.join(fake_bin, "agy")
    with open(fake_agy, "w", encoding="utf-8") as f:
        f.write("#!/bin/sh\necho 'agy version 1.5.16'\n")
    os.chmod(fake_agy, 0o755)

os.environ["PATH"] = fake_bin + os.pathsep + SAVED_PATH
if hasattr(compat, "_AGY_VERSION"):
    compat._AGY_VERSION = None

cli_dir = os.path.join(HOME, ".gemini", "antigravity-cli")
os.makedirs(cli_dir, exist_ok=True)
secret_val = "sk-secret-value-never-print-999"
with open(os.path.join(cli_dir, "settings.json"), "w", encoding="utf-8") as f:
    json.dump({"apiKey": secret_val, "theme": "dark"}, f)

lines = doctor.cli_status()
joined = "\n".join(lines)
check("Fake agy -> version shown", "1.5.16" in joined and "✅" in lines[0], lines)
check("CLI settings.json -> readable, secret value not printed",
      "читается" in joined and "apiKey" in joined and secret_val not in joined and "dark" not in joined, lines)
check("CLI MCP permissions line shown when agy installed (0 allowed, browser no)",
      any("MCP-инструменты в CLI-заданиях: разрешено 0 из " in ln and "браузер — нет" in ln for ln in lines), lines)
check("CLI info line about missing panel and automations",
      "Расход токенов" in joined and "/schedule-task" in joined, lines)

# CLI MCP permissions allowed -> tools N из N, browser да/нет
sys.path.insert(0, os.path.join(PLUGIN, "skills", "settings", "scripts"))
import cli_mcp as _cli_mcp  # noqa: E402
_cli_mcp.apply_rules(allow_tools=True, allow_browser=False, plugin_dir=PLUGIN)
lines_mcp_tools = doctor.cli_status()
check("CLI MCP permissions -> tools allowed, browser no",
      any("MCP-инструменты в CLI-заданиях: разрешено " in ln and "браузер — нет" in ln and ln.startswith("✅")
          for ln in lines_mcp_tools), lines_mcp_tools)
_cli_mcp.apply_rules(allow_browser=True, plugin_dir=PLUGIN)
lines_mcp_all = doctor.cli_status()
check("CLI MCP permissions -> tools + browser allowed",
      any("MCP-инструменты в CLI-заданиях: разрешено " in ln and "браузер — да" in ln and ln.startswith("✅")
          for ln in lines_mcp_all), lines_mcp_all)

# Invalid JSON settings.json
with open(os.path.join(cli_dir, "settings.json"), "w", encoding="utf-8") as f:
    f.write("{broken json")
lines_bad_json = doctor.cli_status()
check("CLI settings.json broken -> 'не JSON'",
      any("не JSON" in ln for ln in lines_bad_json), lines_bad_json)

# 3. Machine without Desktop → "Desktop не найден", exit code 0, no error
real_discover = doctor.discover_ls
doctor.discover_ls = lambda: None
view_cli = doctor.antigravity_view(doctor.local_inventory(), None)
check("No Desktop (CLI present) -> 'Desktop не найден' without error",
      len(view_cli) == 1 and "Desktop не найден" in view_cli[0] and "❌" not in view_cli[0], view_cli)

# Subprocess --install-check without Desktop
r_ic = subprocess.run(
    [sys.executable, os.path.join(PLUGIN, "skills", "doctor", "scripts", "doctor.py"), "--install-check"],
    capture_output=True, text=True, encoding="utf-8", errors="replace",
    env=dict(os.environ, PATH=fake_bin + os.pathsep + SAVED_PATH),
)
check("doctor.py --install-check exits 0 without Desktop",
      r_ic.returncode == 0 and "Traceback" not in r_ic.stdout + r_ic.stderr, (r_ic.returncode, r_ic.stdout[-200:]))

# 4. client.py missing → warning without traceback
saved_client = sys.modules.get("client", ...)
sys.modules["client"] = None  # type: ignore[assignment]
try:
    cl_missing = doctor.client_status(ls=("127.0.0.1:1", "tok", "hub-2.35.2"))
finally:
    if saved_client is ...:
        sys.modules.pop("client", None)
    else:
        sys.modules["client"] = saved_client
check("client.py missing -> warning without traceback",
      len(cl_missing) == 1 and cl_missing[0].startswith("⚠️") and "модуль данных клиента не установлен" in cl_missing[0],
      cl_missing)

# 5. Fake client.py in subprocess (ahead of hooks/ on sys.path): snapshot older than running Desktop
fake_pkg = os.path.join(SP, "fake_client_pkg")
os.makedirs(fake_pkg, exist_ok=True)
with open(os.path.join(fake_pkg, "client.py"), "w", encoding="utf-8") as f:
    f.write(
        "import time\n"
        "def snapshot():\n"
        "    return {'v': 1, 'at': time.time() - 3 * 3600, 'client': '2.35.1', 'source': 'desktop', 'models': []}\n"
        "def stale(snap=None):\n"
        "    return False\n"
        "def version():\n"
        "    return '2.35.1'\n"
    )

probe_code = (
    "import sys; sys.path.insert(0, sys.argv[1]); import doctor\n"
    "sys.path.insert(0, sys.argv[2])\n"
    "print('\\n'.join(doctor.client_status(ls=('127.0.0.1:1', 'tok', 'hub-2.35.2'))))\n"
)
r_old = subprocess.run(
    [sys.executable, "-c", probe_code, os.path.join(PLUGIN, "skills", "doctor", "scripts"), fake_pkg],
    capture_output=True, text=True, encoding="utf-8", errors="replace",
)
check("Snapshot older than running Desktop -> warning",
      r_old.returncode == 0 and "⚠️" in r_old.stdout and "hub-2.35.2" in r_old.stdout
      and "2.35.1" in r_old.stdout and "3 ч назад" in r_old.stdout,
      (r_old.returncode, r_old.stdout, r_old.stderr))

# Fresh snapshot matching Desktop version
with open(os.path.join(fake_pkg, "client.py"), "w", encoding="utf-8") as f:
    f.write(
        "import time\n"
        "def snapshot():\n"
        "    return {'v': 1, 'at': time.time() - 30, 'client': '2.35.2', 'source': 'desktop', 'models': []}\n"
        "def stale(snap=None):\n"
        "    return False\n"
        "def version():\n"
        "    return '2.35.2'\n"
    )
r_fresh = subprocess.run(
    [sys.executable, "-c", probe_code, os.path.join(PLUGIN, "skills", "doctor", "scripts"), fake_pkg],
    capture_output=True, text=True, encoding="utf-8", errors="replace",
)
check("Fresh snapshot matching Desktop -> ✅",
      r_fresh.returncode == 0 and "✅" in r_fresh.stdout and "только что" in r_fresh.stdout,
      (r_fresh.returncode, r_fresh.stdout, r_fresh.stderr))

# 6. browser_status() hints: no local paired / local paired offline / LAN
sys.path.insert(0, os.path.join(PLUGIN, "skills", "browser", "scripts"))
import browser as bmod  # noqa: E402

saved_live = bmod.hub_status_live
saved_cfg = bmod.hub_settings
saved_lan_ips = bmod.lan_ipv4_addresses
saved_paired_json = bmod.PAIRED_JSON
test_paired_path = os.path.join(SP, "doctor_paired.json")
bmod.PAIRED_JSON = test_paired_path
try:
    bmod.hub_settings = lambda: {"port": 8765, "lan": False}
    bmod.lan_ipv4_addresses = lambda: ["192.0.2.10"]

    # 6a. No paired browsers, hub stopped -> Load unpacked from permanent folder + LAN pair hint
    if os.path.exists(test_paired_path):
        os.remove(test_paired_path)
    bmod.hub_status_live = lambda timeout=1.0: None
    bs_empty = "\n".join(doctor.browser_status())
    check("browser_status with 0 paired instructs Load unpacked from permanent folder",
          "chrome://extensions" in bs_empty and "Загрузить распакованное расширение" in bs_empty
          and bmod.PERM_EXT_DIR in bs_empty and "browser.py pair" in bs_empty,
          bs_empty)

    # 6b. Local browser paired, hub running with 0 connected -> open Chrome (~30 s)
    with open(test_paired_path, "w", encoding="utf-8") as f:
        json.dump({"hub_id": "h1", "next_id": 2, "browsers": [
            {"id": "b1", "name": "Chrome", "last_ip": "127.0.0.1"},
        ]}, f)
    bmod.hub_status_live = lambda timeout=1.0: {"pid": 1234, "bind": "127.0.0.1", "port": 8765, "lan": False, "connected": 0, "paired": 1}
    bs_local_off = "\n".join(doctor.browser_status())
    check("browser_status with local paired offline asks to open Chrome (~30 s)",
          "откройте Chrome" in bs_local_off and "~30 с" in bs_local_off
          and "Загрузить распакованное расширение" not in bs_local_off,
          bs_local_off)

    # 6c. LAN enabled, 0 connected -> shows browser.py pair and hub LAN address
    bmod.hub_status_live = lambda timeout=1.0: {"pid": 1234, "bind": "0.0.0.0", "port": 8765, "lan": True, "connected": 0, "paired": 1}
    bs_lan = "\n".join(doctor.browser_status())
    check("browser_status with LAN on shows browser.py pair and hub address",
          "browser.py pair" in bs_lan and "192.0.2.10:8765" in bs_lan,
          bs_lan)
finally:
    bmod.hub_status_live = saved_live
    bmod.hub_settings = saved_cfg
    bmod.lan_ipv4_addresses = saved_lan_ips
    bmod.PAIRED_JSON = saved_paired_json

doctor.discover_ls = real_discover
os.environ["PATH"] = SAVED_PATH
print("ALL OK" if ok else "FAILURES")
sys.exit(0 if ok else 1)
