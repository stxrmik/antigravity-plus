#!/usr/bin/env python3
"""Antigravity Plus — CLI MCP tool permissions in ~/.gemini/antigravity-cli/settings.json.

Headless `agy -p` denies MCP tools unless each tool is explicitly allowed in
`~/.gemini/antigravity-cli/settings.json` under `permissions.allow` as
`mcp(antigravity-plus_tools/<tool>)` (Antigravity's docs forbid `mcp(*)`).

Two groups are managed separately:
  - tools   — every tool from `mcp/server.py --list` except `browser_*`
  - browser — `browser_*` tools (the user's signed-in Chrome, unattended)

Only the user (directly or via the interactive installer) should change this file;
guard.py stops agents from modifying it or running allow/deny without confirmation.
Stdlib only, Python 3.8+.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from typing import Any, Dict, List, Optional, Tuple

HERE = os.path.dirname(os.path.abspath(__file__))
PLUGIN = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
sys.path.insert(0, os.path.join(PLUGIN, "hooks"))
import compat  # noqa: E402

SERVER = "antigravity-plus_tools"
BROWSER_PREFIX = "browser_"
TOOL_NAME = re.compile(r"^[A-Za-z0-9_.-]+$")
RULE_PREFIX = f"mcp({SERVER}/"
RULE_RE = re.compile(r"^mcp\(" + re.escape(SERVER) + r"/([A-Za-z0-9_.-]+)\)$")


def cli_settings_path() -> str:
    return os.path.expanduser(os.path.join("~", ".gemini", "antigravity-cli", "settings.json"))


def server_script(plugin_dir: Optional[str] = None) -> str:
    return os.path.join(plugin_dir or PLUGIN, "mcp", "server.py")


def list_server_tools(plugin_dir: Optional[str] = None) -> List[str]:
    """Tool names reported by `python3 mcp/server.py --list`, preserving order."""
    script = server_script(plugin_dir)
    if not os.path.isfile(script):
        return []
    try:
        r = subprocess.run(
            [sys.executable, script, "--list"],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=10,
            **compat.no_window(),
        )
    except (OSError, subprocess.TimeoutExpired):
        return []
    if r.returncode != 0:
        return []
    out: List[str] = []
    seen = set()
    for line in (r.stdout or "").splitlines():
        name = line.strip()
        if name and TOOL_NAME.match(name) and name not in seen:
            seen.add(name)
            out.append(name)
    return out


def split_tools(tools: List[str]) -> Tuple[List[str], List[str]]:
    """Split tool names into (non-browser tools, browser_* tools)."""
    core = [t for t in tools if not t.startswith(BROWSER_PREFIX)]
    browser = [t for t in tools if t.startswith(BROWSER_PREFIX)]
    return core, browser


def rule_for(tool: str) -> str:
    """Single-tool allow rule `mcp(antigravity-plus_tools/<tool>)`; never a wildcard."""
    if not TOOL_NAME.match(tool):
        raise ValueError(f"invalid MCP tool name: {tool!r}")
    return f"mcp({SERVER}/{tool})"


def read_settings(path: Optional[str] = None) -> Tuple[dict, Optional[str]]:
    """Read CLI settings.json. Returns (data, error_message_or_None)."""
    target = os.path.expanduser(path) if path else cli_settings_path()
    if not os.path.isfile(target):
        return {}, None
    try:
        with open(target, encoding="utf-8") as f:
            text = f.read()
        data = json.loads(text) if text.strip() else {}
    except (OSError, ValueError) as e:
        return {}, str(e)
    if not isinstance(data, dict):
        return {}, "settings.json root is not a JSON object"
    return data, None


def read_allow(path: Optional[str] = None) -> List[str]:
    """Current `permissions.allow` list from CLI settings.json (or [] when absent/invalid)."""
    data, err = read_settings(path)
    if err:
        return []
    perms = data.get("permissions")
    if not isinstance(perms, dict):
        return []
    allow = perms.get("allow")
    if not isinstance(allow, list):
        return []
    return [x for x in allow if isinstance(x, str)]


def status(plugin_dir: Optional[str] = None, path: Optional[str] = None) -> Dict[str, Any]:
    """How many of this server's tools and browser tools are allowed in CLI settings.json."""
    target = os.path.expanduser(path) if path else cli_settings_path()
    tools, browser = split_tools(list_server_tools(plugin_dir))
    data, err = read_settings(target)
    allow_set = set()
    if not err:
        perms = data.get("permissions")
        if isinstance(perms, dict) and isinstance(perms.get("allow"), list):
            allow_set = {x for x in perms["allow"] if isinstance(x, str)}
    tools_allowed = sum(1 for t in tools if rule_for(t) in allow_set)
    browser_allowed = sum(1 for t in browser if rule_for(t) in allow_set)
    return {
        "path": target,
        "error": err,
        "tools": tools,
        "browser": browser,
        "tools_allowed": tools_allowed,
        "tools_total": len(tools),
        "browser_allowed": browser_allowed,
        "browser_total": len(browser),
        "all_tools": len(tools) > 0 and tools_allowed == len(tools),
        "all_browser": len(browser) > 0 and browser_allowed == len(browser),
        "any_browser": browser_allowed > 0,
    }


def _write_json(path: str, data: dict) -> None:
    parent = os.path.dirname(os.path.abspath(path))
    if parent:
        os.makedirs(parent, exist_ok=True)
    tmp = f"{path}.{os.getpid()}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
        f.write("\n")
    compat.replace(tmp, path)


def apply_rules(
    allow_tools: Optional[bool] = None,
    allow_browser: Optional[bool] = None,
    plugin_dir: Optional[str] = None,
    path: Optional[str] = None,
) -> Dict[str, Any]:
    """Add or remove `mcp(antigravity-plus_tools/<tool>)` rules in CLI settings.json.

    Preserves all other top-level keys, other `permissions` keys, and other `permissions.allow`
    entries. Writes atomically via `compat.replace`. Raises ValueError on invalid JSON.
    """
    target = os.path.expanduser(path) if path else cli_settings_path()
    data, err = read_settings(target)
    if err:
        raise ValueError(f"{target} is not valid JSON: {err}")

    tools, browser = split_tools(list_server_tools(plugin_dir))
    perms = data.get("permissions")
    if perms is None:
        perms = {}
    elif not isinstance(perms, dict):
        raise ValueError(f"{target}: 'permissions' must be a JSON object")

    raw_allow = perms.get("allow")
    if raw_allow is None:
        current: List[str] = []
    elif isinstance(raw_allow, list):
        current = list(raw_allow)
    else:
        raise ValueError(f"{target}: 'permissions.allow' must be a JSON array")

    added: List[str] = []
    removed: List[str] = []
    new_allow: List[str] = []

    for item in current:
        m = RULE_RE.match(item) if isinstance(item, str) else None
        if m:
            tname = m.group(1)
            is_browser = tname.startswith(BROWSER_PREFIX)
            if not is_browser and allow_tools is False:
                removed.append(item)
                continue
            if is_browser and allow_browser is False:
                removed.append(item)
                continue
        new_allow.append(item)

    present = {x for x in new_allow if isinstance(x, str)}
    if allow_tools is True:
        for t in tools:
            r = rule_for(t)
            if r not in present:
                new_allow.append(r)
                present.add(r)
                added.append(r)
    if allow_browser is True:
        for t in browser:
            r = rule_for(t)
            if r not in present:
                new_allow.append(r)
                present.add(r)
                added.append(r)

    changed = bool(added or removed)
    if changed:
        out_data = dict(data)
        out_perms = dict(perms)
        out_perms["allow"] = new_allow
        out_data["permissions"] = out_perms
        _write_json(target, out_data)

    st = status(plugin_dir=plugin_dir, path=target)
    st["added"] = added
    st["removed"] = removed
    st["changed"] = changed
    return st


def format_status(st: Dict[str, Any]) -> str:
    if st.get("error"):
        return f"invalid JSON in {st['path']}: {st['error']}"
    br = "yes" if st["all_browser"] else (
        f"partial ({st['browser_allowed']}/{st['browser_total']})" if st["browser_allowed"] else "no"
    )
    return (f"tools {st['tools_allowed']}/{st['tools_total']} allowed · "
            f"browser: {br} ({st['browser_allowed']}/{st['browser_total']})")


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="action")
    sub.add_parser("status")
    for act in ("allow", "deny"):
        p = sub.add_parser(act)
        p.add_argument("group", choices=("tools", "browser", "all"))
    a = ap.parse_args(argv)
    if a.action in (None, "status"):
        st = status()
        print(f"CLI MCP permissions ({st['path']}): {format_status(st)}")
        return 0 if not st.get("error") else 2
    val = a.action == "allow"
    allow_tools = val if a.group in ("tools", "all") else None
    allow_browser = val if a.group in ("browser", "all") else None
    try:
        res = apply_rules(allow_tools=allow_tools, allow_browser=allow_browser)
    except ValueError as e:
        print(str(e), file=sys.stderr)
        return 2
    print(f"Updated {res['path']}: +{len(res['added'])} / -{len(res['removed'])} ({format_status(res)})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
