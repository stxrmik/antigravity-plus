#!/usr/bin/env python3
"""Antigravity Plus — browser side-panel chat driver (`agchat.py`).

Bridges WebSocket `chat` messages from the Chrome extension to Antigravity agents
(Antigravity Desktop via `delegate.py`'s `agentapi`/RPCs, or Antigravity CLI `agy`
in headless `stream-json` mode).

Conversations started here are the user's own conversations — never tagged with
`DELEGATED_MARK` or Claude Code run rules — so they show up normally in Antigravity
Desktop and hooks treat them as user conversations.

Stdlib only, Python 3.8+, macOS / Linux / Windows.
"""
from __future__ import annotations

import importlib.util
import json
import os
import re
import secrets
import shutil
import stat
import subprocess
import sys
import threading
import time
import urllib.parse
from typing import Any, Callable, Dict, List, Optional, Tuple

HERE = os.path.dirname(os.path.abspath(__file__))
PLUGIN = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
HOOKS_DIR = os.path.join(PLUGIN, "hooks")
if HOOKS_DIR not in sys.path:
    sys.path.insert(0, HOOKS_DIR)
import compat  # noqa: E402
try:
    import client as client_mod  # noqa: E402
except ImportError:
    client_mod = None

WINDOWS = os.name == "nt"
HOME = os.path.expanduser("~")
DATA = os.path.join(HOME, ".gemini", "antigravity-plus")
BROWSER_DIR = os.path.join(DATA, "browser")
CHATS_JSON = os.path.join(BROWSER_DIR, "chats.json")
SITES_ROOT = os.path.join(DATA, "browser-sites")

MAX_THREAD_EVENTS = 500
MAX_SELECTION_BYTES = 4096
MAX_SITE_KEY_LEN = 100
DEFAULT_POLL_INTERVAL = 1.0
DEFAULT_MODEL = "standard"

_DELEGATE_MOD: Any = None
_DELEGATE_LOADED = False
_DELEGATE_LOCK = threading.Lock()
_AGY_MODELS_CACHE: Dict[str, Tuple[float, List[Dict[str, str]], str]] = {}
_TEST_DRIVER: Optional[Callable[..., None]] = None
_TEST_PROJECTS: Optional[List[Dict[str, Any]]] = None
_TEST_DELETE_CONVERSATION: Optional[Callable[[str, str], bool]] = None
_TEST_DELETE_PROJECT: Optional[Callable[[str, str], bool]] = None


# --------------------------------------------------------------------------- delegate.py loader


def delegate_candidates() -> List[str]:
    """Search order from spec v2: repo path -> ~/.claude skill -> vendor copy."""
    return [
        os.path.abspath(os.path.join(PLUGIN, "..", "claude-code", "skills", "antigravity", "scripts", "delegate.py")),
        os.path.join(HOME, ".claude", "skills", "antigravity", "scripts", "delegate.py"),
        os.path.join(HERE, "vendor", "delegate.py"),
    ]


def load_delegate() -> Any:
    """Import delegate.py as a library by path (cached, thread-safe). Returns None if unavailable."""
    global _DELEGATE_MOD, _DELEGATE_LOADED
    if _DELEGATE_LOADED:
        return _DELEGATE_MOD
    with _DELEGATE_LOCK:
        if _DELEGATE_LOADED:
            return _DELEGATE_MOD
        for path in delegate_candidates():
            if not os.path.isfile(path):
                continue
            try:
                spec = importlib.util.spec_from_file_location("_agp_delegate_lib", path)
                if spec is None or spec.loader is None:
                    continue
                mod = importlib.util.module_from_spec(spec)
                sys.modules[spec.name] = mod
                try:
                    spec.loader.exec_module(mod)
                except Exception:
                    sys.modules.pop(spec.name, None)
                    continue
                _DELEGATE_MOD = mod
                break
            except Exception:
                continue
        _DELEGATE_LOADED = True
        return _DELEGATE_MOD


def set_test_driver(driver: Optional[Callable[..., None]]) -> None:
    """Test seam: inject an in-process fake Antigravity chat driver (or None to clear)."""
    global _TEST_DRIVER
    _TEST_DRIVER = driver


def set_test_projects(projects: Optional[List[Dict[str, Any]]]) -> None:
    """Test seam: override delegate.projects() for meta() and workspace allowlist (or None to clear)."""
    global _TEST_PROJECTS
    _TEST_PROJECTS = list(projects) if projects is not None else None


def set_test_delete_hooks(
    delete_conversation: Optional[Callable[[str, str], bool]] = None,
    delete_project: Optional[Callable[[str, str], bool]] = None,
) -> None:
    """Test seam: inject fake conversation/project deletion callbacks (or None to clear)."""
    global _TEST_DELETE_CONVERSATION, _TEST_DELETE_PROJECT
    _TEST_DELETE_CONVERSATION = delete_conversation
    _TEST_DELETE_PROJECT = delete_project


# --------------------------------------------------------------------------- per-site workspaces

_HOST_SCHEMES = frozenset(("http", "https", "ws", "wss", "ftp"))
_VALID_SITE_KEY_RE = re.compile(r"^[a-z0-9][a-z0-9.-]*$")


def site_key(url: Any) -> str:
    """Derive a filesystem-safe site key from a URL (shared contract with extension/site.js)."""
    if not isinstance(url, str):
        return "other"
    raw = url.strip()
    if not raw:
        return "other"
    try:
        parsed = urllib.parse.urlsplit(raw)
    except ValueError:
        return "other"

    scheme = (parsed.scheme or "").lower()
    if scheme == "file":
        return "local-files"
    if scheme not in _HOST_SCHEMES:
        return "other"

    host = (parsed.hostname or "").lower()
    if not host:
        return "other"

    # IPv6 host: `ipv6-` + address without brackets, lowercased, `:` -> `-`.
    # Step 5 trimming does not apply to IPv6 keys.
    if ":" in host:
        inner = host.strip("[]").replace(":", "-")
        if not inner:
            return "other"
        return f"ipv6-{inner}"

    # IDN as punycode (matches JS `new URL().hostname`).
    if not host.isascii():
        try:
            host = host.encode("idna").decode("ascii").lower()
        except UnicodeError:
            return "other"

    # Drop one leading `www.`.
    if host.startswith("www."):
        host = host[4:]

    # Keep [a-z0-9.-], anything else -> `-`; trim dots/dashes at the ends; max 100 chars.
    host = re.sub(r"[^a-z0-9.-]", "-", host).strip(".-")
    if len(host) > MAX_SITE_KEY_LEN:
        host = host[:MAX_SITE_KEY_LEN].rstrip(".-")
    if not host or host in (".", ".."):
        return "other"
    return host


def _is_valid_site_key(key: str) -> bool:
    if not isinstance(key, str) or not key or len(key) > MAX_SITE_KEY_LEN + 5:
        return False
    if key in (".", "..") or "/" in key or "\\" in key or "\x00" in key:
        return False
    if key.endswith("."):
        return False
    return bool(_VALID_SITE_KEY_RE.match(key))


def _is_link_or_junction(path: str) -> bool:
    try:
        if os.path.islink(path):
            return True
        if hasattr(os.path, "isjunction") and os.path.isjunction(path):
            return True
        st = os.lstat(path)
        reparse = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
        if getattr(st, "st_file_attributes", 0) & reparse:
            return True
    except OSError:
        pass
    return False


def _is_strictly_inside(path: str, root: str) -> bool:
    try:
        p = os.path.normcase(os.path.realpath(path))
        r = os.path.normcase(os.path.realpath(root))
        if p == r:
            return False
        return os.path.commonpath([p, r]) == r
    except (OSError, ValueError):
        return False


def _safe_site_dir(root: str, key: str, must_exist: bool = False) -> Optional[str]:
    """Return the validated path `<root>/<key>` strictly inside `root`, never following links/junctions."""
    if not _is_valid_site_key(key):
        return None
    root_real = os.path.realpath(root)
    cand = os.path.join(root_real, key)
    if os.path.lexists(cand):
        if _is_link_or_junction(cand):
            return None
        if not os.path.isdir(cand):
            return None
        cand_real = os.path.realpath(cand)
        if not _is_strictly_inside(cand_real, root_real):
            return None
        return cand_real
    if must_exist:
        return None
    if os.path.normcase(os.path.dirname(os.path.abspath(cand))) != os.path.normcase(root_real):
        return None
    return cand


def _safe_dir_bytes(root: str, folder: str) -> int:
    """Sum file sizes inside `folder` strictly under `root`, never following symlinks or junctions."""
    root_real = os.path.realpath(root)
    if _is_link_or_junction(folder) or not os.path.isdir(folder):
        return 0
    folder_real = os.path.realpath(folder)
    if not _is_strictly_inside(folder_real, root_real):
        return 0
    total = 0
    stack = [folder_real]
    while stack:
        cur = stack.pop()
        try:
            with os.scandir(cur) as it:
                for entry in it:
                    ep = entry.path
                    if _is_link_or_junction(ep):
                        continue
                    try:
                        if entry.is_dir(follow_symlinks=False):
                            ep_real = os.path.realpath(ep)
                            if _is_strictly_inside(ep_real, root_real):
                                stack.append(ep_real)
                        elif entry.is_file(follow_symlinks=False):
                            total += entry.stat(follow_symlinks=False).st_size
                    except OSError:
                        pass
        except OSError:
            pass
    return total


def _unlink_force(path: str) -> None:
    try:
        os.unlink(path)
    except PermissionError:
        try:
            os.chmod(path, 0o600)
            os.unlink(path)
        except OSError:
            pass
    except OSError:
        pass


def _safe_rmtree(root: str, folder: str) -> Tuple[bool, int]:
    """Delete `folder` strictly inside `root`, never following symlinks or Windows junctions.

    Returns (removed, bytes_freed). If `folder` itself is a link/junction or outside `root`,
    nothing is deleted and (False, 0) is returned.
    """
    root_real = os.path.realpath(root)
    if not os.path.lexists(folder) or _is_link_or_junction(folder) or not os.path.isdir(folder):
        return False, 0
    folder_real = os.path.realpath(folder)
    if not _is_strictly_inside(folder_real, root_real):
        return False, 0

    freed = 0

    def _clear_dir(cur: str) -> None:
        nonlocal freed
        try:
            with os.scandir(cur) as it:
                entries = list(it)
        except OSError:
            return
        for entry in entries:
            ep = entry.path
            if _is_link_or_junction(ep):
                # Remove only the link/junction entry itself, never its target.
                try:
                    os.unlink(ep)
                except OSError:
                    try:
                        os.rmdir(ep)
                    except OSError:
                        pass
                continue
            try:
                if entry.is_dir(follow_symlinks=False):
                    ep_real = os.path.realpath(ep)
                    if _is_strictly_inside(ep_real, root_real):
                        _clear_dir(ep_real)
                        try:
                            os.rmdir(ep_real)
                        except OSError:
                            pass
                else:
                    try:
                        freed += entry.stat(follow_symlinks=False).st_size
                    except OSError:
                        pass
                    _unlink_force(ep)
            except OSError:
                pass

    _clear_dir(folder_real)
    try:
        os.rmdir(folder_real)
        return True, freed
    except OSError:
        return False, freed


def _site_agents_md(site: str) -> str:
    return (
        f"# Browser chat workspace: {site}\n\n"
        f"Workspace of the Antigravity Plus browser chat for `{site}`. The page lives in the user's Chrome: "
        "use the `antigravity-plus_tools` `browser_page` / `browser_act` tools (or `browser.py`). "
        "This folder has no project code; keep notes about this site here.\n\n"
        f"Рабочая папка чата Antigravity Plus для сайта `{site}`. Страница открыта в Chrome пользователя — "
        "используйте инструменты `browser_page` / `browser_act` (или `browser.py`). "
        "Кода проекта здесь нет; храните здесь заметки по этому сайту.\n"
    )


def _derive_legacy_site(rec: Dict[str, Any]) -> str:
    """Derive a thread's site key (stored `site`, else first context URL, else `other`)."""
    existing = str(rec.get("site") or "").strip()
    if existing and _is_valid_site_key(existing):
        return existing
    for key in ("context_url", "url"):
        val = str(rec.get(key) or "").strip()
        if val:
            return site_key(val)
    ctx = rec.get("context")
    if isinstance(ctx, dict) and ctx.get("url"):
        return site_key(str(ctx.get("url") or ""))
    for ev in rec.get("events") or []:
        if isinstance(ev, dict):
            ev_ctx = ev.get("context")
            if isinstance(ev_ctx, dict) and ev_ctx.get("url"):
                return site_key(str(ev_ctx.get("url") or ""))
    return "other"


def _epoch_sec(val: Any) -> float:
    try:
        v = float(val or 0)
    except (TypeError, ValueError):
        return 0.0
    if v > 1e12:
        return v / 1000.0
    return v if v > 0 else 0.0


# --------------------------------------------------------------------------- helpers


def _atomic_write_json(path: str, data: Any) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = f"{path}.{os.getpid()}.{threading.get_ident()}.tmp"
    text = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)
    if not WINDOWS:
        try:
            os.chmod(tmp, 0o600)
        except OSError:
            pass
    compat.replace(tmp, path)


def _read_json(path: str) -> Any:
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def _truncate_utf8(text: str, max_bytes: int = MAX_SELECTION_BYTES) -> str:
    raw = text.encode("utf-8")
    if len(raw) <= max_bytes:
        return text
    cut = raw[:max_bytes]
    return cut.decode("utf-8", errors="ignore") + "…"


def _poll_interval() -> float:
    try:
        v = float(os.environ.get("AGP_BROWSER_CHAT_POLL") or DEFAULT_POLL_INTERVAL)
        return v if v > 0 else DEFAULT_POLL_INTERVAL
    except ValueError:
        return DEFAULT_POLL_INTERVAL


def _client_mod(delegate_mod: Any) -> Any:
    c = getattr(delegate_mod, "client", None) if delegate_mod is not None else None
    return c if c is not None else client_mod


def _agy_cli_mod(delegate_mod: Any) -> Any:
    return getattr(delegate_mod, "agy_cli", None) if delegate_mod is not None else None


def _agy_env() -> Optional[Dict[str, str]]:
    """The environment for agy: compat.agy_env() — on Windows without the CLI's auto-updater, whose update process
    opens a console window — or the inherited one with an older compat."""
    return compat.agy_env() if hasattr(compat, "agy_env") else None


def _resolve_tier_rule(rule: Any, delegate_mod: Any) -> str:
    if isinstance(rule, str):
        return rule
    if isinstance(rule, (list, tuple)) and len(rule) == 2:
        fam, eff = str(rule[0]), str(rule[1])
        if delegate_mod is not None and hasattr(delegate_mod, "rule_id"):
            try:
                return str(delegate_mod.rule_id(fam, eff) or "")
            except Exception:
                pass
        cmod = _client_mod(delegate_mod)
        if cmod is not None:
            try:
                got = str(cmod.resolve(fam, eff) or "")
                if got:
                    return got
                if cmod.snapshot():
                    return ""
            except Exception:
                pass
        legacy = getattr(delegate_mod, "LEGACY_IDS", None) if delegate_mod is not None else None
        if isinstance(legacy, dict) and (fam, eff) in legacy:
            return str(legacy[(fam, eff)])
        return f"{fam}-{eff}" if eff else fam
    return ""


def _tier_for_model(model_id: str, delegate_mod: Any) -> str:
    tiers = getattr(delegate_mod, "TIERS", None) if delegate_mod is not None else None
    if isinstance(tiers, dict):
        for tier_name, rules in tiers.items():
            if not isinstance(rules, (list, tuple)):
                continue
            for rule in rules:
                if _resolve_tier_rule(rule, delegate_mod) == model_id:
                    return str(tier_name)
    return ""


def _format_model_entry(
    mid: str,
    label: str,
    delegate_mod: Any,
    tag: str = "",
    note: str = "",
) -> Dict[str, str]:
    if not tag or not note:
        cmod = _client_mod(delegate_mod)
        if cmod is not None:
            try:
                extra = (cmod.models() or {}).get(mid) or {}
                tag = tag or str(extra.get("tag") or "")
                note = note or str(extra.get("note") or "")
            except Exception:
                pass
    return {
        "id": mid,
        "label": label or mid,
        "tier": _tier_for_model(mid, delegate_mod),
        "tag": tag,
        "note": note,
    }


def _fallback_models(delegate_mod: Any) -> List[Dict[str, str]]:
    cmod = _client_mod(delegate_mod)
    if cmod is not None:
        try:
            snap = cmod.snapshot() or {}
            ms = cmod.models() or {}
            if isinstance(ms, dict) and ms:
                sort_order = snap.get("sort") if isinstance(snap.get("sort"), list) else []
                ordered: List[str] = [mid for mid in sort_order if isinstance(mid, str) and mid in ms]
                seen_ord = set(ordered)
                for mid in ms:
                    if mid not in seen_ord:
                        ordered.append(mid)
                return [
                    _format_model_entry(
                        mid,
                        str(ms[mid].get("label") or mid),
                        delegate_mod,
                        str(ms[mid].get("tag") or ""),
                        str(ms[mid].get("note") or ""),
                    )
                    for mid in ordered
                    if isinstance(ms.get(mid), dict)
                ]
        except Exception:
            pass
    tiers = getattr(delegate_mod, "TIERS", None) if delegate_mod is not None else None
    if not isinstance(tiers, dict):
        return []
    seen = set()
    out: List[Dict[str, str]] = []
    for tier_name, rules in tiers.items():
        if not isinstance(rules, (list, tuple)):
            continue
        for rule in rules:
            mid = _resolve_tier_rule(rule, delegate_mod)
            if not mid or mid in seen:
                continue
            seen.add(mid)
            label = mid.replace("-", " ").title()
            out.append({"id": mid, "label": label, "tier": str(tier_name), "tag": "", "note": ""})
    return out


def _cli_models_with_default(agy_path: str, delegate_mod: Any) -> Tuple[List[Dict[str, str]], str]:
    cmod = _client_mod(delegate_mod)
    acli = _agy_cli_mod(delegate_mod)

    # Prefer agy_cli.models() when agy_path matches agy_cli.exe() (or isn't overridden).
    if acli is not None:
        try:
            default_exe = acli.exe()
            same_exe = (
                not agy_path
                or (
                    bool(default_exe)
                    and os.path.normcase(os.path.realpath(agy_path))
                    == os.path.normcase(os.path.realpath(default_exe))
                )
            )
            if same_exe and default_exe:
                ms, dflt = acli.models()
                out = [
                    _format_model_entry(
                        str(m.get("id") or ""),
                        str(m.get("label") or m.get("id") or ""),
                        delegate_mod,
                        str(m.get("tag") or ""),
                        str(m.get("note") or ""),
                    )
                    for m in ms
                    if isinstance(m, dict) and m.get("id")
                ]
                return out, str(dflt or "")
        except Exception:
            pass

    if not agy_path:
        return [], ""

    cache_key = os.path.normcase(os.path.realpath(agy_path))
    now = time.time()
    cached = _AGY_MODELS_CACHE.get(cache_key)
    if cached and cached[1] and now - cached[0] < 120.0:
        return list(cached[1]), cached[2]

    cmd = acli.command(agy_path) if acli is not None else (
        [sys.executable, "-X", "utf8", agy_path] if agy_path.endswith(".py") else [agy_path]
    )
    try:
        kw: Dict[str, Any] = {
            "capture_output": True,
            "text": True,
            "encoding": "utf-8",
            "errors": "replace",
            "stdin": subprocess.DEVNULL,
            "timeout": 15.0,
            "env": _agy_env(),
        }
        if WINDOWS:
            kw["creationflags"] = 0x08000000
        r = subprocess.run(cmd + ["models"], **kw)
        if r.returncode != 0:
            return [], ""
        parsed: List[Tuple[str, str]] = []
        if cmod is not None and hasattr(cmod, "parse_agy_models"):
            parsed = cmod.parse_agy_models(r.stdout or "")
        if not parsed:
            for line in (r.stdout or "").splitlines():
                parts = re.split(r"\t+|\s{2,}", line.strip(), maxsplit=1)
                if parts and re.fullmatch(r"[a-z0-9][\w.\-]*", parts[0] or ""):
                    parsed.append((parts[0], (parts[1].strip() if len(parts) > 1 else "") or parts[0]))
        out = [_format_model_entry(mid, label, delegate_mod) for mid, label in parsed]
        dflt = ""
        if cmod is not None:
            try:
                dflt = str(cmod.default_model() or "")
            except Exception:
                dflt = ""
        if out:
            _AGY_MODELS_CACHE[cache_key] = (now, out, dflt)
        return out, dflt
    except (OSError, subprocess.TimeoutExpired):
        return [], ""


def _agy_models_list(agy_path: str, delegate_mod: Any) -> List[Dict[str, str]]:
    out, _ = _cli_models_with_default(agy_path, delegate_mod)
    return out


def _resolve_cli_model(model_arg: str, agy_path: str, delegate_mod: Any) -> str:
    arg = (model_arg or "").strip() or DEFAULT_MODEL
    live, default_id = _cli_models_with_default(agy_path, delegate_mod)
    if not live:
        live = _fallback_models(delegate_mod)
        cmod = _client_mod(delegate_mod)
        if not default_id and cmod is not None:
            try:
                default_id = str(cmod.default_model() or "")
            except Exception:
                default_id = ""
    if live and delegate_mod is not None and hasattr(delegate_mod, "pick"):
        chosen, _, _ = delegate_mod.pick(arg, live, default_id)
        return str(chosen.get("id") or arg)
    if live:
        for m in live:
            if m["id"] == arg:
                return m["id"]
        if default_id:
            return default_id
    return arg


def build_context_block(
    browser_info: Dict[str, Any],
    context: Optional[Dict[str, Any]],
    screenshot_path: str = "",
) -> str:
    """Build the short context block prepended to the user's text (user's words follow verbatim)."""
    ctx = context if isinstance(context, dict) else {}
    bid = str(browser_info.get("id") or "b1")
    where = str(browser_info.get("where") or "local")
    bname = str(browser_info.get("name") or "Chrome")
    bip = str(browser_info.get("ip") or "")

    if where == "remote":
        loc = f'remote: "{bname}", {bip}' if bip else f'remote: "{bname}"'
    else:
        loc = f'local: "{bname}"'

    tab_id = ctx.get("tabId")
    url = str(ctx.get("url") or "").strip()
    title = str(ctx.get("title") or "").strip()

    parts: List[str] = [f"From Chrome {bid} ({loc})"]
    if tab_id is not None:
        parts.append(f", tab {tab_id}")
    if url or title:
        page_desc = url
        if title:
            page_desc = f'{page_desc} "{title}"' if page_desc else f'"{title}"'
        parts.append(f": {page_desc}")

    if ctx.get("tabAllowed") is False:
        header = (
            f"[{''.join(parts)}. Agents do not have access to this tab yet "
            f"(the user can allow it via side panel … → Let agents use this tab, "
            f"or allow all tabs in the extension's Permissions).]"
        )
    else:
        tool_hint = f'browser="{bid}"'
        if tab_id is not None:
            tool_hint += f" tab={tab_id}"
        header = (
            f"[{''.join(parts)}. To look at or act on this page use the "
            f"antigravity-plus_tools browser_page / browser_act with {tool_hint}.]"
        )

    lines = [header]
    selection = ctx.get("selection")
    if isinstance(selection, str) and selection.strip():
        lines.append(f"[Selected text:\n{_truncate_utf8(selection.strip(), MAX_SELECTION_BYTES)}\n]")
    if screenshot_path:
        lines.append(f"[Screenshot of the current tab saved at: {screenshot_path}]")
    return "\n".join(lines)


def _now_ms() -> int:
    return int(time.time() * 1000)


_BROWSER_CMD_RE = re.compile(r"""\bbrowser\.py["']?\s+(page|act|list)\b(.*)$""", re.I)


def _browser_cmd_activity(cmd: str) -> Tuple[str, str]:
    """Detect `browser.py page|act|list` commands; return (activity, target) or ('', '')."""
    m = _BROWSER_CMD_RE.search(cmd or "")
    if not m:
        return "", ""
    sub = m.group(1).lower()
    rest = (m.group(2) or "").strip()
    if sub in ("page", "list"):
        if sub == "list":
            return "page_read", "list"
        for flag in ("tree", "text", "shot", "console", "network"):
            if f"--{flag}" in rest:
                return "page_read", flag
        fm = re.search(r"""--find\s+(?:"([^"]+)"|'([^']+)'|(\S+))""", rest)
        if fm:
            q = next((g for g in fm.groups() if g), "")
            return "page_read", f"find {q}"[:120]
        return "page_read", "page"
    # sub == "act"
    op_m = re.search(
        r"""\b(click|drag|hold|type|open|scroll|hover|select|wait|key|back|forward|reload|close|activate|eval)\b(.*)$""",
        rest,
        re.I,
    )
    if not op_m:
        return "page_act", "act"
    op = op_m.group(1).lower()
    tail = (op_m.group(2) or "").strip()
    # Extract quoted label/text or URL when present
    qm = re.search(r"""(?:"([^"]+)"|'([^']+)'|(https?://\S+))""", tail)
    arg = next((g for g in qm.groups() if g), "") if qm else ""
    if arg:
        return "page_act", f"{op} {arg}"[:120]
    return "page_act", op


def _browser_mcp_activity(tool_name: str, params: Optional[Dict[str, Any]] = None) -> Tuple[str, str]:
    """Detect `browser_page`/`browser_list`/`browser_act` MCP tools; return (activity, target) or ('', '')."""
    low = (tool_name or "").lower()
    p = params if isinstance(params, dict) else {}
    if "browser_page" in low or "browser_list" in low:
        if "browser_list" in low:
            return "page_read", "list"
        act = str(p.get("action") or p.get("op") or "page").strip()
        q = str(p.get("query") or p.get("text") or "").strip()
        target = f"{act} {q}".strip() if q else act
        return "page_read", target[:120]
    if "browser_act" in low:
        act = str(p.get("action") or p.get("op") or "act").strip()
        el = str(
            p.get("label")
            or p.get("name")
            or p.get("element")
            or p.get("text")
            or p.get("url")
            or p.get("ref")
            or ""
        ).strip()
        target = f"{act} {el}".strip() if el else act
        return "page_act", target[:120]
    return "", ""


def _parse_mcp_args(raw: Any) -> Dict[str, Any]:
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str) and raw.strip():
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, dict):
                return parsed
        except ValueError:
            pass
    return {}


def _step_to_event(st: Dict[str, Any], delegate_mod: Any) -> Optional[Dict[str, Any]]:
    """Map one Antigravity Desktop trajectory step to a chat_event dict (without thread)."""
    stype = str(st.get("type") or "")
    status_raw = str(st.get("status") or "")
    if "ERROR" in status_raw or "FAILED" in status_raw:
        status = "error"
    elif "DONE" in status_raw or "COMPLETE" in status_raw:
        status = "done"
    else:
        status = "running"
    ts = _now_ms()

    # Waiting for user approval
    ask = st.get("requestedInteraction")
    if status_raw == "CORTEX_STEP_STATUS_WAITING" and isinstance(ask, dict) and ask:
        if delegate_mod is not None and hasattr(delegate_mod, "approval"):
            info = delegate_mod.approval(ask)
            detail = " — ".join(p for p in (info.get("action"), info.get("target"), info.get("reason")) if p)
        else:
            detail = json.dumps(ask, ensure_ascii=False)[:240]
        return {"event": "approval", "text": f"Waiting for approval in Antigravity: {detail}", "ts": ts}

    if stype == "CORTEX_STEP_TYPE_PLANNER_RESPONSE":
        pr = st.get("plannerResponse") or {}
        text = str(pr.get("modifiedResponse") or pr.get("response") or "").strip()
        if text:
            return {"event": "message", "role": "agent", "text": text, "final": False}
        return None

    if stype == "CORTEX_STEP_TYPE_ERROR_MESSAGE":
        if delegate_mod is not None and hasattr(delegate_mod, "error_text"):
            msg = delegate_mod.error_text(st)
        else:
            msg = str((st.get("errorMessage") or {}).get("message") or "Agent error")
        return {"event": "error", "message": msg or "Agent error"}

    if stype == "CORTEX_STEP_TYPE_RUN_COMMAND":
        rc = st.get("runCommand") or {}
        cmd = re.sub(r"\s+", " ", str(rc.get("commandLine") or rc.get("proposedCommandLine") or "")).strip()
        b_act, b_target = _browser_cmd_activity(cmd)
        if b_act:
            return {
                "event": "step",
                "kind": "browse",
                "activity": b_act,
                "target": b_target,
                "summary": b_target or cmd[:140] or "browser",
                "status": status,
                "ts": ts,
            }
        return {
            "event": "step",
            "kind": "command",
            "activity": "command",
            "target": cmd[:140],
            "summary": cmd[:140] or "run command",
            "status": status,
            "ts": ts,
        }

    if stype in (
        "CORTEX_STEP_TYPE_WRITE_TO_FILE",
        "CORTEX_STEP_TYPE_REPLACE_FILE_CONTENT",
        "CORTEX_STEP_TYPE_MULTI_REPLACE_FILE_CONTENT",
        "CORTEX_STEP_TYPE_CODE_ACTION",
    ):
        for key in ("writeToFile", "replaceFileContent", "multiReplaceFileContent", "codeAction"):
            sub = st.get(key)
            if isinstance(sub, dict):
                target_path = str(sub.get("targetFile") or sub.get("filePath") or sub.get("path") or "")
                if target_path:
                    base = os.path.basename(target_path) or target_path
                    return {
                        "event": "step",
                        "kind": "edit",
                        "activity": "edit",
                        "target": base,
                        "summary": base,
                        "status": status,
                        "ts": ts,
                    }
        return {"event": "step", "kind": "edit", "activity": "edit", "target": "", "summary": "edit file", "status": status, "ts": ts}

    if stype in (
        "CORTEX_STEP_TYPE_VIEW_FILE",
        "CORTEX_STEP_TYPE_VIEW_CODE_ITEM",
        "CORTEX_STEP_TYPE_VIEW_FILE_OUTLINE",
    ):
        for key in ("viewFile", "viewCodeItem", "viewFileOutline"):
            sub = st.get(key)
            if isinstance(sub, dict):
                target_path = str(sub.get("absolutePath") or sub.get("filePath") or sub.get("path") or "")
                if target_path:
                    base = os.path.basename(target_path) or target_path
                    return {
                        "event": "step",
                        "kind": "read",
                        "activity": "read",
                        "target": base,
                        "summary": base,
                        "status": status,
                        "ts": ts,
                    }
        return {"event": "step", "kind": "read", "activity": "read", "target": "", "summary": "read file", "status": status, "ts": ts}

    if stype in (
        "CORTEX_STEP_TYPE_GREP_SEARCH",
        "CORTEX_STEP_TYPE_FIND_BY_NAME",
        "CORTEX_STEP_TYPE_SEARCH_WEB",
        "CORTEX_STEP_TYPE_LIST_DIR",
    ):
        activity = "web" if stype == "CORTEX_STEP_TYPE_SEARCH_WEB" else "search"
        for key in ("grepSearch", "findByName", "searchWeb", "listDir"):
            sub = st.get(key)
            if isinstance(sub, dict):
                q = str(sub.get("query") or sub.get("pattern") or sub.get("directoryPath") or "")
                if q:
                    t = os.path.basename(q) if key == "listDir" else q[:120]
                    return {
                        "event": "step",
                        "kind": "search",
                        "activity": activity,
                        "target": t,
                        "summary": q[:120],
                        "status": status,
                        "ts": ts,
                    }
        return {"event": "step", "kind": "search", "activity": activity, "target": "", "summary": "search", "status": status, "ts": ts}

    # MCP tool calls (e.g. browser_page, browser_act)
    for mcp_key in ("mcpTool", "callMcpTool", "mcp"):
        mcp = st.get(mcp_key)
        if isinstance(mcp, dict):
            tname = str(mcp.get("toolName") or mcp.get("name") or mcp.get("tool") or "")
            args = _parse_mcp_args(mcp.get("arguments") or mcp.get("argumentsJson") or mcp.get("input"))
            b_act, b_target = _browser_mcp_activity(tname, args)
            if b_act:
                return {
                    "event": "step",
                    "kind": "browse",
                    "activity": b_act,
                    "target": b_target,
                    "summary": b_target or tname or "browser",
                    "status": status,
                    "ts": ts,
                }
            if tname:
                kind, activity, target = _classify_tool_activity(tname, args)
                return {
                    "event": "step",
                    "kind": kind,
                    "activity": activity,
                    "target": target,
                    "summary": target or tname[:140],
                    "status": status,
                    "ts": ts,
                }

    if "BROWSER" in stype:
        label = stype.replace("CORTEX_STEP_TYPE_", "").lower()
        act = "page_act" if any(k in stype for k in ("CLICK", "TYPE", "SCROLL", "OPEN", "NAVIGATE", "ACT", "PRESS", "SELECT", "HOVER", "INPUT")) else "page_read"
        return {"event": "step", "kind": "browse", "activity": act, "target": label, "summary": label, "status": status, "ts": ts}

    if stype in ("CORTEX_STEP_TYPE_ASK_USER_QUESTION", "CORTEX_STEP_TYPE_NOTIFY_USER"):
        for key in ("askUserQuestion", "notifyUser"):
            sub = st.get(key)
            if isinstance(sub, dict):
                q = str(sub.get("question") or sub.get("message") or "").strip()
                if q:
                    return {"event": "question", "text": q}

    if stype.startswith("CORTEX_STEP_TYPE_") and stype not in (
        "CORTEX_STEP_TYPE_USER_INPUT",
        "CORTEX_STEP_TYPE_SYSTEM_MESSAGE",
        "CORTEX_STEP_TYPE_EPHEMERAL_MESSAGE",
        "CORTEX_STEP_TYPE_UNSPECIFIED",
    ):
        label = stype.replace("CORTEX_STEP_TYPE_", "").lower().replace("_", " ")
        return {"event": "step", "kind": "other", "activity": "other", "target": "", "summary": label, "status": status, "ts": ts}

    return None


def _classify_tool_kind(tool_name: str) -> str:
    low = (tool_name or "").lower()
    if any(k in low for k in ("run_command", "bash", "shell", "exec", "command")):
        return "command"
    if any(k in low for k in ("edit", "write", "replace", "patch")):
        return "edit"
    if any(k in low for k in ("browser", "navigate", "click", "screenshot")):
        return "browse"
    if any(k in low for k in ("read", "view", "open", "cat")):
        return "read"
    if any(k in low for k in ("search", "grep", "find", "list_dir", "glob")):
        return "search"
    return "other"


def _classify_tool_activity(
    tool_name: str,
    params: Optional[Dict[str, Any]] = None,
    cmd: str = "",
    file_path: str = "",
) -> Tuple[str, str, str]:
    """Return (kind, activity, target) consistently across Desktop and CLI tool calls."""
    p = params if isinstance(params, dict) else {}
    b_act, b_target = _browser_mcp_activity(tool_name, p)
    if b_act:
        return "browse", b_act, b_target
    if cmd:
        bc_act, bc_target = _browser_cmd_activity(cmd)
        if bc_act:
            return "browse", bc_act, bc_target

    low = (tool_name or "").lower()
    if any(k in low for k in ("search_web", "web_search", "read_url", "fetch_url")):
        q = str(p.get("query") or p.get("Query") or p.get("url") or p.get("Url") or "").strip()
        return "search", "web", q[:120]

    kind = _classify_tool_kind(tool_name)
    if kind == "command":
        return "command", "command", cmd[:140]
    if kind == "edit":
        fp = file_path or str(p.get("Path") or p.get("TargetFile") or p.get("file_path") or p.get("path") or "")
        return "edit", "edit", (os.path.basename(fp) if fp else "")
    if kind == "read":
        fp = file_path or str(p.get("Path") or p.get("AbsolutePath") or p.get("file_path") or p.get("path") or "")
        return "read", "read", (os.path.basename(fp) if fp else "")
    if kind == "search":
        q = str(p.get("query") or p.get("Query") or p.get("pattern") or p.get("Pattern") or p.get("SearchPath") or "").strip()
        return "search", "search", q[:120]
    if kind == "browse":
        act = "page_act" if any(k in low for k in ("click", "type", "act", "open", "navigate", "scroll")) else "page_read"
        el = str(p.get("label") or p.get("text") or p.get("url") or p.get("action") or "").strip()
        return "browse", act, el[:120]
    return "other", "other", ""


# --------------------------------------------------------------------------- ChatManager


class ChatManager:
    """Manages browser side-panel chat threads and streaming runs against Antigravity."""

    def __init__(
        self,
        antigravity_fn: Optional[Callable[[], Dict[str, Any]]] = None,
        chats_path: Optional[str] = None,
        sites_root: Optional[str] = None,
    ) -> None:
        self._antigravity_fn = antigravity_fn
        self.chats_path = chats_path or CHATS_JSON
        self._custom_sites_root = sites_root
        self._lock = threading.RLock()
        self._threads: Dict[str, Dict[str, Any]] = {}
        self._active: Dict[str, Dict[str, Any]] = {}  # tid -> {cancel_event, proc?, cid?, via?, thread_obj?}
        self._load_unlocked()

    def _sites_root(self) -> str:
        return self._custom_sites_root or SITES_ROOT

    def _load_unlocked(self) -> None:
        raw = _read_json(self.chats_path)
        if isinstance(raw, dict) and isinstance(raw.get("threads"), dict):
            for tid, rec in raw["threads"].items():
                if isinstance(tid, str) and isinstance(rec, dict):
                    if rec.get("state") == "running":
                        rec["state"] = "idle"
                    if not rec.get("site"):
                        rec["site"] = _derive_legacy_site(rec)
                    self._threads[tid] = rec

    def _ensure_site_dir(self, site: str) -> str:
        root = self._sites_root()
        os.makedirs(root, exist_ok=True)
        key = site if _is_valid_site_key(site) else "other"
        target = _safe_site_dir(root, key, must_exist=False)
        if target is None:
            key = "other"
            target = _safe_site_dir(root, key, must_exist=False)
            assert target is not None
        os.makedirs(target, exist_ok=True)
        agents_path = os.path.join(target, "AGENTS.md")
        if not os.path.exists(agents_path):
            try:
                with open(agents_path, "w", encoding="utf-8", newline="\n") as f:
                    f.write(_site_agents_md(key))
            except OSError:
                pass
        return os.path.realpath(target)

    def _is_site_workspace(self, workspace: str, site: Optional[str] = None) -> bool:
        if not workspace or _is_link_or_junction(workspace):
            return False
        root_real = os.path.realpath(self._sites_root())
        ws_real = os.path.realpath(workspace)
        if site:
            if not _is_valid_site_key(site):
                return False
            exp_real = os.path.realpath(os.path.join(root_real, site))
            return os.path.normcase(ws_real) == os.path.normcase(exp_real) or _is_strictly_inside(ws_real, exp_real)
        return _is_strictly_inside(ws_real, root_real)

    def _offered_workspaces(self, dmod: Any) -> List[Dict[str, Any]]:
        workspaces: List[Dict[str, Any]] = []
        seen_paths: set = set()
        root_real = os.path.realpath(self._sites_root())

        def _add_ws(path: str, name: str, recent: bool) -> None:
            if not path or not os.path.isdir(path):
                return
            real = os.path.realpath(path)
            if _is_strictly_inside(real, root_real) or os.path.normcase(real) == os.path.normcase(root_real):
                return
            norm = os.path.normcase(real)
            if norm in seen_paths:
                return
            seen_paths.add(norm)
            workspaces.append({
                "path": real,
                "name": name or os.path.basename(path.rstrip("\\/")) or path,
                "recent": recent,
            })

        if _TEST_PROJECTS is not None:
            for p in _TEST_PROJECTS:
                pname = str(p.get("name") or "")
                for root in p.get("roots") or []:
                    _add_ws(str(root), pname, True)
        elif dmod is not None and hasattr(dmod, "projects"):
            try:
                for p in dmod.projects():
                    pname = str(p.get("name") or "")
                    for root in p.get("roots") or []:
                        _add_ws(str(root), pname, True)
            except Exception:
                pass
        cwd = os.getcwd()
        _add_ws(cwd, os.path.basename(cwd.rstrip("\\/")) or cwd, False)
        return workspaces

    def _is_allowed_workspace(self, workspace: str, dmod: Any) -> Optional[str]:
        if not workspace or _is_link_or_junction(workspace) or not os.path.isdir(workspace):
            return None
        ws_real = os.path.realpath(workspace)
        ws_norm = os.path.normcase(ws_real)
        for ws in self._offered_workspaces(dmod):
            if os.path.normcase(os.path.realpath(ws["path"])) == ws_norm:
                return ws_real
        root_real = os.path.realpath(self._sites_root())
        if _is_strictly_inside(ws_real, root_real) and os.path.normcase(os.path.dirname(ws_real)) == os.path.normcase(root_real):
            key = os.path.basename(ws_real)
            if _is_valid_site_key(key) and not _is_link_or_junction(ws_real):
                return ws_real
        return None

    def _save_unlocked(self) -> None:
        _atomic_write_json(self.chats_path, {"threads": self._threads})

    def _antigravity(self) -> Dict[str, Any]:
        if self._antigravity_fn is not None:
            return self._antigravity_fn()
        return {"desktop": {"running": False, "version": ""}, "cli": {"installed": False, "path": "", "version": ""}, "default": None}

    def _append_event(self, tid: str, ev: Dict[str, Any]) -> None:
        with self._lock:
            rec = self._threads.get(tid)
            if rec is None:
                return
            events = rec.setdefault("events", [])
            stored = dict(ev)
            stored.setdefault("ts", time.time())
            events.append(stored)
            if len(events) > MAX_THREAD_EVENTS:
                del events[:-MAX_THREAD_EVENTS]
            rec["updated"] = time.time()
            self._save_unlocked()

    def meta(self) -> Dict[str, Any]:
        ag = self._antigravity()
        dmod = load_delegate()
        workspaces = self._offered_workspaces(dmod)

        # Models: live Desktop models -> CLI `agy models` -> client.py snapshot / fallback tiers
        if dmod is not None and hasattr(dmod, "fresh_client"):
            try:
                dmod.fresh_client()
            except Exception:
                pass
        models_out: List[Dict[str, str]] = []
        if ag.get("desktop", {}).get("running") and dmod is not None:
            try:
                ls = dmod.discover()
                if ls is not None:
                    ms, _ = dmod.models(ls)
                    for m in ms:
                        mid = str(m.get("id") or "")
                        if mid:
                            models_out.append(
                                _format_model_entry(
                                    mid,
                                    str(m.get("label") or mid),
                                    dmod,
                                    str(m.get("tag") or ""),
                                    str(m.get("note") or ""),
                                )
                            )
            except Exception:
                pass
        if not models_out and ag.get("cli", {}).get("installed"):
            models_out = _agy_models_list(str(ag["cli"].get("path") or ""), dmod)
        if not models_out:
            models_out = _fallback_models(dmod)

        return {
            "type": "chat_meta",
            "antigravity": ag,
            "workspaces": workspaces,
            "models": models_out,
            "default_model": DEFAULT_MODEL,
            "sites_root": self._sites_root(),
        }

    def list_threads(self) -> Dict[str, Any]:
        with self._lock:
            items = []
            for rec in self._threads.values():
                upd = float(rec.get("updated") or 0)
                upd_ms = int(upd * 1000) if 0 < upd < 1e12 else int(upd)
                items.append({
                    "thread": rec.get("thread"),
                    "title": rec.get("title") or "New chat",
                    "updated": upd_ms,
                    "state": rec.get("state") or "idle",
                    "via": rec.get("via") or "",
                    "site": _derive_legacy_site(rec),
                })
        items.sort(key=lambda x: int(x.get("updated") or 0), reverse=True)
        return {"type": "chat_threads", "threads": items}

    def list_sites(self) -> Dict[str, Any]:
        root = self._sites_root()
        root_real = os.path.realpath(root)
        by_site: Dict[str, Dict[str, Any]] = {}

        if os.path.isdir(root_real) and not _is_link_or_junction(root_real):
            try:
                with os.scandir(root_real) as it:
                    for entry in it:
                        key = entry.name
                        if not _is_valid_site_key(key):
                            continue
                        ep = entry.path
                        if _is_link_or_junction(ep) or not entry.is_dir(follow_symlinks=False):
                            continue
                        ep_real = os.path.realpath(ep)
                        if not _is_strictly_inside(ep_real, root_real):
                            continue
                        try:
                            mtime = float(entry.stat(follow_symlinks=False).st_mtime)
                        except OSError:
                            mtime = 0.0
                        by_site[key] = {
                            "site": key,
                            "path": ep_real,
                            "threads": 0,
                            "conversations": 0,
                            "bytes": _safe_dir_bytes(root_real, ep_real),
                            "last_used": mtime,
                            "_has_thread": False,
                        }
            except OSError:
                pass

        with self._lock:
            threads_snap = list(self._threads.values())

        for rec in threads_snap:
            key = _derive_legacy_site(rec)
            entry_d = by_site.get(key)
            if entry_d is None:
                entry_d = {
                    "site": key,
                    "path": os.path.join(root_real, key),
                    "threads": 0,
                    "conversations": 0,
                    "bytes": 0,
                    "last_used": 0.0,
                    "_has_thread": False,
                }
                by_site[key] = entry_d
            entry_d["threads"] += 1
            ws = str(rec.get("workspace") or "")
            if self._is_site_workspace(ws, key):
                entry_d["conversations"] += 1
            upd = _epoch_sec(rec.get("updated") or rec.get("created") or 0)
            if not entry_d["_has_thread"]:
                entry_d["_has_thread"] = True
                entry_d["last_used"] = upd if upd > 0 else entry_d["last_used"]
            elif upd > entry_d["last_used"]:
                entry_d["last_used"] = upd

        items: List[Dict[str, Any]] = []
        for entry_d in by_site.values():
            items.append({
                "site": entry_d["site"],
                "path": entry_d["path"],
                "threads": int(entry_d["threads"]),
                "conversations": int(entry_d["conversations"]),
                "bytes": int(entry_d["bytes"]),
                "last_used": int(entry_d["last_used"]),
            })
        items.sort(key=lambda x: (-int(x["last_used"]), str(x["site"])))
        return {"type": "chat_sites", "root": root, "sites": items}

    def _delete_desktop_conversation(self, cid: str) -> bool:
        if not cid:
            return False
        if _TEST_DELETE_CONVERSATION is not None:
            try:
                return bool(_TEST_DELETE_CONVERSATION("desktop", cid))
            except Exception:
                return False
        dmod = load_delegate()
        if dmod is None:
            return False
        try:
            ls = dmod.discover()
            if ls is None:
                return False
            dmod.rpc(ls, "DeleteCascadeTrajectory", {"cascadeId": cid}, timeout=15)
            return True
        except Exception:
            return False

    def _delete_desktop_project(self, site_dir: str) -> bool:
        root_real = os.path.realpath(self._sites_root())
        if not site_dir or _is_link_or_junction(site_dir):
            return False
        site_real = os.path.realpath(site_dir)
        if not _is_strictly_inside(site_real, root_real):
            return False
        dmod = load_delegate()
        if dmod is None:
            return False
        target_norm = os.path.normcase(site_real)
        matched_ids: List[str] = []
        if hasattr(dmod, "projects"):
            try:
                for p in dmod.projects():
                    pid = str(p.get("id") or "")
                    roots = [os.path.normcase(os.path.realpath(str(r))) for r in (p.get("roots") or []) if r]
                    if pid and len(roots) == 1 and roots[0] == target_norm:
                        matched_ids.append(pid)
            except Exception:
                pass
        if not matched_ids:
            return False
        deleted_any = False
        for pid in matched_ids:
            if _TEST_DELETE_PROJECT is not None:
                try:
                    if _TEST_DELETE_PROJECT(site_real, pid):
                        deleted_any = True
                except Exception:
                    pass
                continue
            try:
                ls = dmod.discover()
                if ls is None:
                    continue
                dmod.rpc(ls, "DeleteProject", {"id": pid}, timeout=15)  # {"projectId": …} → 400 «id is required» (2.35.2)
                deleted_any = True
            except Exception:
                pass
        return deleted_any

    def _resolve_agy_path(self) -> str:
        ag = self._antigravity()
        agy_path = str((ag.get("cli") or {}).get("path") or "")
        if not agy_path:
            acli = _agy_cli_mod(load_delegate())
            agy_path = (
                acli.exe()
                if acli is not None
                else ((compat.agy() if hasattr(compat, "agy") else "") or shutil.which("agy") or "")
            )
        return agy_path

    def _delete_cli_conversations(self, cids: List[str]) -> Tuple[int, int]:
        clean_cids = [c for c in cids if c and not c.startswith("-")]
        if not clean_cids:
            return 0, len(cids)
        if _TEST_DELETE_CONVERSATION is not None:
            deleted = 0
            kept = len(cids) - len(clean_cids)
            for cid in clean_cids:
                try:
                    if _TEST_DELETE_CONVERSATION("cli", cid):
                        deleted += 1
                    else:
                        kept += 1
                except Exception:
                    kept += 1
            return deleted, kept
        agy_path = self._resolve_agy_path()
        if not agy_path or not os.path.isfile(agy_path):
            return 0, len(cids)
        acli = _agy_cli_mod(load_delegate())
        base_cmd = (
            acli.command(agy_path)
            if acli is not None and hasattr(acli, "command")
            else ([sys.executable, "-X", "utf8", agy_path] if agy_path.endswith(".py") else [agy_path])
        )
        cmd = list(base_cmd) + ["conversations", "clean", "--yes"] + clean_cids
        kw: Dict[str, Any] = {
            "capture_output": True,
            "text": True,
            "encoding": "utf-8",
            "errors": "replace",
            "stdin": subprocess.DEVNULL,
            "timeout": 30.0,
            "env": _agy_env(),
        }
        if WINDOWS:
            kw["creationflags"] = 0x08000000
        try:
            r = subprocess.run(cmd, **kw)
            if r.returncode == 0:
                return len(clean_cids), len(cids) - len(clean_cids)
        except (OSError, subprocess.TimeoutExpired):
            pass
        return 0, len(cids)

    def _clear_targets(
        self,
        keys: List[str],
        emit: Callable[[Dict[str, Any]], None],
        site_label: str,
    ) -> Dict[str, Any]:
        valid_keys = [k for k in dict.fromkeys(keys) if _is_valid_site_key(k)]
        key_set = set(valid_keys)
        root = self._sites_root()
        root_real = os.path.realpath(root)

        with self._lock:
            affected_tids = [
                tid for tid, rec in self._threads.items()
                if _derive_legacy_site(rec) in key_set
            ]
            active_entries = [
                (tid, self._active.get(tid))
                for tid in affected_tids
                if tid in self._active
            ]

        # Cancel running turns first and wait briefly for worker threads to stop.
        for tid, _ in active_entries:
            self.cancel(tid, emit)
        for _, act in active_entries:
            th = act.get("thread_obj") if isinstance(act, dict) else None
            if isinstance(th, threading.Thread) and th.is_alive() and th is not threading.current_thread():
                th.join(timeout=3.0)

        # Snapshot affected thread records after cancellation.
        with self._lock:
            affected_recs = [
                (tid, dict(self._threads[tid]))
                for tid in affected_tids
                if tid in self._threads
            ]

        desktop_cids: List[str] = []
        cli_cids: List[str] = []
        conversations_deleted = 0
        conversations_kept = 0
        seen_cids: set = set()

        for _tid, rec in affected_recs:
            cid = str(rec.get("conversation_id") or "").strip()
            if not cid or cid in seen_cids:
                continue
            seen_cids.add(cid)
            rec_site = _derive_legacy_site(rec)
            ws = str(rec.get("workspace") or "").strip()
            if not self._is_site_workspace(ws, rec_site):
                # User project conversation: stays in Antigravity, only removed from chat history.
                conversations_kept += 1
                continue
            via = str(rec.get("via") or "").strip().lower()
            if via == "cli":
                cli_cids.append(cid)
            else:
                desktop_cids.append(cid)

        for cid in desktop_cids:
            if self._delete_desktop_conversation(cid):
                conversations_deleted += 1
            else:
                conversations_kept += 1

        if cli_cids:
            cli_del, cli_kept = self._delete_cli_conversations(cli_cids)
            conversations_deleted += cli_del
            conversations_kept += cli_kept

        bytes_freed = 0
        for key in valid_keys:
            site_dir = _safe_site_dir(root_real, key, must_exist=True)
            if site_dir is None:
                continue
            self._delete_desktop_project(site_dir)
            _removed, freed = _safe_rmtree(root_real, site_dir)
            bytes_freed += freed

        threads_removed = 0
        with self._lock:
            for tid, _ in affected_recs:
                if tid in self._threads:
                    self._threads.pop(tid, None)
                    threads_removed += 1
            if threads_removed:
                self._save_unlocked()

        cleared = {
            "type": "chat_cleared",
            "site": site_label,
            "threads_removed": threads_removed,
            "conversations_deleted": conversations_deleted,
            "conversations_kept": conversations_kept,
            "bytes_freed": bytes_freed,
        }
        emit(cleared)
        emit(self.list_sites())
        emit(self.list_threads())
        return cleared

    def clear_site(self, site: str, emit: Callable[[Dict[str, Any]], None]) -> Dict[str, Any]:
        key = (site or "").strip()
        if not _is_valid_site_key(key):
            cleared = {
                "type": "chat_cleared",
                "site": key,
                "threads_removed": 0,
                "conversations_deleted": 0,
                "conversations_kept": 0,
                "bytes_freed": 0,
            }
            emit(cleared)
            emit(self.list_sites())
            emit(self.list_threads())
            return cleared
        return self._clear_targets([key], emit, site_label=key)

    def clear_sites(self, emit: Callable[[Dict[str, Any]], None]) -> Dict[str, Any]:
        keys: List[str] = []
        root_real = os.path.realpath(self._sites_root())
        if os.path.isdir(root_real) and not _is_link_or_junction(root_real):
            try:
                with os.scandir(root_real) as it:
                    for entry in it:
                        if _is_valid_site_key(entry.name) and not _is_link_or_junction(entry.path) and entry.is_dir(follow_symlinks=False):
                            keys.append(entry.name)
            except OSError:
                pass
        with self._lock:
            for rec in self._threads.values():
                k = _derive_legacy_site(rec)
                if _is_valid_site_key(k):
                    keys.append(k)
        return self._clear_targets(keys, emit, site_label="*")

    def history(self, thread: str) -> Dict[str, Any]:
        tid = (thread or "").strip()
        with self._lock:
            rec = self._threads.get(tid)
            events = list(rec.get("events") or []) if rec is not None else []
        return {"type": "chat_history", "thread": tid, "events": events}

    def cancel(self, thread: str, emit: Callable[[Dict[str, Any]], None]) -> None:
        tid = (thread or "").strip()
        with self._lock:
            act = self._active.get(tid)
            rec = self._threads.get(tid)
            if act is None or act["cancel_event"].is_set():
                return
            act["cancel_event"].set()
            proc = act.get("proc")
            via = act.get("via")
            cid = act.get("cid")
        if proc is not None and getattr(proc, "pid", 0):
            try:
                compat.kill_tree(proc.pid)
            except Exception:
                pass
        if via == "desktop" and cid:
            dmod = load_delegate()
            if dmod is not None:
                try:
                    ls = dmod.discover()
                    if ls is not None:
                        dmod.rpc(ls, "CancelCascadeInvocation", {"cascadeId": cid}, timeout=10)
                except Exception:
                    pass
        if rec is not None:
            with self._lock:
                rec["state"] = "idle"
                rec["updated"] = time.time()
                self._save_unlocked()
        done_ts = _now_ms()
        ev = {"type": "chat_event", "thread": tid, "event": "done", "summary": "Canceled", "ts": done_ts}
        self._append_event(tid, {"event": "done", "summary": "Canceled", "ts": done_ts})
        emit(ev)

    def send(
        self,
        msg: Dict[str, Any],
        browser_info: Dict[str, Any],
        emit: Callable[[Dict[str, Any]], None],
        take_screenshot: Optional[Callable[[Optional[int]], str]] = None,
    ) -> str:
        """Start or continue a chat turn on a background thread. Returns thread id."""
        text = str(msg.get("text") or "").strip()
        tid = str(msg.get("thread") or "").strip()
        workspace = str(msg.get("workspace") or "").strip()
        model_req = str(msg.get("model") or DEFAULT_MODEL).strip() or DEFAULT_MODEL
        via_req = str(msg.get("via") or "auto").strip().lower()
        context = msg.get("context") if isinstance(msg.get("context"), dict) else None

        if not text:
            emit({"type": "chat_event", "thread": tid or None, "event": "error", "message": "Empty message"})
            return tid

        ctx_url = str((context or {}).get("url") or "").strip()
        dmod = load_delegate()
        now = time.time()
        with self._lock:
            existing_rec = self._threads.get(tid) if tid else None

        if existing_rec is not None:
            site = _derive_legacy_site(existing_rec)
            prev_ws = str(existing_rec.get("workspace") or "")
            if not workspace:
                ws_dir = prev_ws or self._ensure_site_dir(site)
            elif workspace.lower() == "site":
                ws_dir = self._ensure_site_dir(site)
            else:
                allowed = self._is_allowed_workspace(workspace, dmod)
                if allowed is None and prev_ws and os.path.isdir(workspace):
                    if os.path.normcase(os.path.realpath(workspace)) == os.path.normcase(os.path.realpath(prev_ws)):
                        allowed = os.path.realpath(workspace)
                if allowed is None:
                    emit({
                        "type": "chat_event",
                        "thread": tid,
                        "event": "error",
                        "message": f"Workspace path is not allowed: {workspace}",
                    })
                    return tid
                ws_dir = allowed
        else:
            site = site_key(ctx_url)
            if not workspace or workspace.lower() == "site":
                ws_dir = self._ensure_site_dir(site)
            else:
                allowed = self._is_allowed_workspace(workspace, dmod)
                if allowed is None:
                    emit({
                        "type": "chat_event",
                        "thread": tid or None,
                        "event": "error",
                        "message": f"Workspace path is not allowed: {workspace}",
                    })
                    return tid
                ws_dir = allowed

        with self._lock:
            if tid and tid in self._threads:
                rec = self._threads[tid]
                rec["site"] = site
                rec["workspace"] = ws_dir
            else:
                if not tid:
                    tid = f"t{secrets.token_hex(6)}"
                title = (text.splitlines()[0][:60]).strip() or "Chat"
                rec = {
                    "thread": tid,
                    "conversation_id": "",
                    "via": "",
                    "site": site,
                    "workspace": ws_dir,
                    "model": model_req,
                    "title": title,
                    "created": now,
                    "updated": now,
                    "state": "running",
                    "events": [],
                }
                if ctx_url:
                    rec["context_url"] = ctx_url
                self._threads[tid] = rec
            rec["state"] = "running"
            rec["updated"] = now
            self._save_unlocked()

        self._append_event(tid, {"event": "message", "role": "user", "text": text})

        cancel_ev = threading.Event()
        act_entry: Dict[str, Any] = {
            "cancel_event": cancel_ev,
            "proc": None,
            "cid": rec.get("conversation_id") or "",
            "via": "",
            "thread_obj": None,
        }
        with self._lock:
            self._active[tid] = act_entry

        def _worker() -> None:
            def _push(payload: Dict[str, Any]) -> None:
                if cancel_ev.is_set() and payload.get("event") != "done":
                    return
                if payload.get("event") == "started":
                    payload = {"workspace": ws_dir, "site": site, **payload}
                if payload.get("event") in ("started", "step", "done") and "ts" not in payload:
                    payload = {**payload, "ts": _now_ms()}
                full = {"type": "chat_event", "thread": tid, **payload}
                self._append_event(tid, payload)
                emit(full)

            try:
                shot_path = ""
                if context and context.get("screenshot") and take_screenshot is not None:
                    try:
                        shot_path = take_screenshot(context.get("tabId"))
                    except Exception:
                        shot_path = ""

                if context:
                    ctx_block = build_context_block(browser_info, context, screenshot_path=shot_path)
                    full_prompt = f"{ctx_block}\n\n{text}"
                else:
                    full_prompt = text

                with self._lock:
                    prev_cid = str(self._threads[tid].get("conversation_id") or "")
                    prev_via = str(self._threads[tid].get("via") or "")

                if _TEST_DRIVER is not None:
                    _TEST_DRIVER(
                        thread=tid,
                        prompt=full_prompt,
                        user_text=text,
                        workspace=ws_dir,
                        model=model_req,
                        via=via_req,
                        conversation_id=prev_cid,
                        cancel_event=cancel_ev,
                        emit=_push,
                        set_meta=lambda cid, via, mdl: self._record_started(tid, cid, via, mdl, act_entry),
                    )
                    return

                ag = self._antigravity()
                chosen_via = self._choose_via(via_req, prev_via, ag)
                if not chosen_via:
                    _push({
                        "event": "error",
                        "message": "Neither Antigravity Desktop nor Antigravity CLI (agy) is available on this hub.",
                    })
                    return

                act_entry["via"] = chosen_via
                if chosen_via == "desktop":
                    self._run_desktop(tid, full_prompt, ws_dir, model_req, prev_cid, cancel_ev, act_entry, _push)
                else:
                    agy_path = self._resolve_agy_path()
                    self._run_cli(tid, full_prompt, ws_dir, model_req, prev_cid, agy_path, cancel_ev, act_entry, _push)
            except Exception as e:
                if not cancel_ev.is_set():
                    _push({"event": "error", "message": str(e)})
            finally:
                with self._lock:
                    if self._active.get(tid) is act_entry:
                        self._active.pop(tid, None)
                    if tid in self._threads:
                        self._threads[tid]["state"] = "idle"
                        self._threads[tid]["updated"] = time.time()
                        self._save_unlocked()

        th = threading.Thread(target=_worker, name=f"agp-chat-{tid}", daemon=True)
        act_entry["thread_obj"] = th
        th.start()
        return tid

    def _record_started(
        self,
        tid: str,
        cid: str,
        via: str,
        model: str,
        act_entry: Dict[str, Any],
    ) -> None:
        act_entry["cid"] = cid
        act_entry["via"] = via
        with self._lock:
            rec = self._threads.get(tid)
            if rec is not None:
                if cid:
                    rec["conversation_id"] = cid
                if via:
                    rec["via"] = via
                if model:
                    rec["model"] = model
                rec["updated"] = time.time()
                self._save_unlocked()

    def _choose_via(self, via_req: str, prev_via: str, ag: Dict[str, Any]) -> str:
        desk_ok = bool((ag.get("desktop") or {}).get("running"))
        cli_ok = bool((ag.get("cli") or {}).get("installed"))
        if via_req == "desktop":
            return "desktop" if desk_ok else ""
        if via_req == "cli":
            return "cli" if cli_ok else ""
        if prev_via == "desktop" and desk_ok:
            return "desktop"
        if prev_via == "cli" and cli_ok:
            return "cli"
        if desk_ok:
            return "desktop"
        if cli_ok:
            return "cli"
        return ""

    # ----------------------------------------------------------------------- Desktop driver

    def _run_desktop(
        self,
        tid: str,
        prompt: str,
        workspace: str,
        model_req: str,
        prev_cid: str,
        cancel_ev: threading.Event,
        act_entry: Dict[str, Any],
        push: Callable[[Dict[str, Any]], None],
    ) -> None:
        dmod = load_delegate()
        if dmod is None:
            push({"event": "error", "message": "delegate.py library not found on hub."})
            return
        ls = dmod.discover()
        if ls is None:
            push({"event": "error", "message": "Antigravity Desktop is not running."})
            return

        # Resolve project id
        project_id = ""
        ws_real = os.path.realpath(workspace) if workspace and os.path.isdir(workspace) else os.path.realpath(os.getcwd())
        found = dmod.find_project(ws_real)
        if found is not None:
            project_id = str(found[0]["id"])
        else:
            try:
                project_id = str(dmod.create_project(ls, ws_real)["id"])
            except Exception:
                project_id = ""

        if hasattr(dmod, "fresh_client"):
            try:
                dmod.fresh_client()
            except Exception:
                pass

        # Resolve model
        model_id = model_req
        try:
            ms, default_id = dmod.models(ls)
        except Exception as e:
            push({"event": "error", "message": str(e)})
            return
        try:
            groups = dmod.quota(ls)
        except Exception:
            groups = []
        try:
            chosen, _, _ = dmod.pick(model_req, ms, default_id, groups)
            model_id = str(chosen.get("id") or model_req)
        except Exception as e:
            push({"event": "error", "message": str(e)})
            return

        if cancel_ev.is_set():
            return

        step_offset = 0
        if prev_cid:
            cid = prev_cid
            try:
                cur_s = dmod.listed(ls, cid) or {}
                step_offset = int(cur_s.get("stepCount") or 0)
            except Exception:
                step_offset = 0
            dmod.agentapi(ls, ["send-message", "--", cid, prompt], project_id)
        else:
            title = self._threads.get(tid, {}).get("title") or "Browser Chat"
            resp = dmod.agentapi(
                ls,
                ["new-conversation", f"--model={model_id}", f"--title={title}", "--", prompt],
                project_id,
            )
            cid = str((resp.get("newConversation") or {}).get("conversationId") or "")
            if not cid:
                push({"event": "error", "message": "Antigravity Desktop did not return a conversationId."})
                return

        self._record_started(tid, cid, "desktop", model_id, act_entry)
        if cancel_ev.is_set():
            try:
                dmod.rpc(ls, "CancelCascadeInvocation", {"cascadeId": cid}, timeout=10)
            except Exception:
                pass
            return
        push({"event": "started", "conversation_id": cid, "via": "desktop", "model": model_id, "ts": _now_ms()})

        turn_start = step_offset
        sent_at = time.time()
        seen_signatures: Dict[int, str] = {}
        last_agent_text = ""
        poll = _poll_interval()

        def _drain_steps() -> None:
            nonlocal step_offset, last_agent_text
            try:
                steps_resp = dmod.rpc(ls, "GetCascadeTrajectorySteps", {"cascadeId": cid, "stepOffset": step_offset}, timeout=20)
                steps = steps_resp.get("steps") or []
            except Exception:
                steps = []
            for idx, st in enumerate(steps, step_offset):
                if not isinstance(st, dict):
                    continue
                ev = _step_to_event(st, dmod)
                if ev is None:
                    continue
                sig = json.dumps({k: v for k, v in ev.items() if k != "ts"}, sort_keys=True, ensure_ascii=False)
                if seen_signatures.get(idx) == sig:
                    continue
                seen_signatures[idx] = sig
                if ev.get("event") == "message" and ev.get("role") == "agent":
                    last_agent_text = str(ev.get("text") or "")
                push(ev)
            if len(steps) > 1:
                step_offset += len(steps) - 1

        while not cancel_ev.is_set():
            _drain_steps()
            summary = dmod.listed(ls, cid)
            if isinstance(summary, dict) and summary.get("status") == "CASCADE_RUN_STATUS_IDLE":
                pseudo = {"id": cid, "started": sent_at, "sent": sent_at, "turn": turn_start, "since": turn_start}
                st_idle = dmod.idle_state(ls, pseudo, summary)
                if st_idle == "done":
                    _drain_steps()  # final pass to avoid dropping the last PLANNER_RESPONSE
                    if last_agent_text:
                        push({"event": "message", "role": "agent", "text": last_agent_text, "final": True})
                    push({"event": "done", "summary": last_agent_text[:200] if last_agent_text else "Done", "ts": _now_ms()})
                    return
            cancel_ev.wait(timeout=poll)

    # ----------------------------------------------------------------------- CLI driver (agy)

    def _run_cli(
        self,
        tid: str,
        prompt: str,
        workspace: str,
        model_req: str,
        prev_cid: str,
        agy_path: str,
        cancel_ev: threading.Event,
        act_entry: Dict[str, Any],
        push: Callable[[Dict[str, Any]], None],
    ) -> None:
        dmod = load_delegate()
        acli = _agy_cli_mod(dmod)

        if not agy_path and acli is not None:
            agy_path = acli.exe()
        if not agy_path or not os.path.isfile(agy_path):
            push({"event": "error", "message": "Antigravity CLI (agy) not found."})
            return

        if cancel_ev.is_set():
            return

        try:
            model_id = _resolve_cli_model(model_req, agy_path, dmod)
            if model_id.startswith("-"):
                model_id = _resolve_cli_model(DEFAULT_MODEL, agy_path, dmod)
        except Exception as e:
            push({"event": "error", "message": str(e)})
            return

        flag_model = getattr(acli, "FLAG_MODEL", "--model")
        flag_output = tuple(getattr(acli, "FLAG_OUTPUT", ("--output-format", "stream-json")))
        flag_input = tuple(getattr(acli, "FLAG_INPUT", ("--input-format", "stream-json")))
        flag_mode = tuple(getattr(acli, "FLAG_MODE", ("--mode", "accept-edits")))
        flag_print = getattr(acli, "FLAG_PRINT", "-p")
        flag_conv = getattr(acli, "FLAG_CONVERSATION", "--conversation")
        never_flags = tuple(getattr(acli, "NEVER", ("--dangerously-skip-permissions", "--settings")))
        stdin_over = int(getattr(acli, "STDIN_OVER", 24000))
        stdin_env = str(getattr(acli, "STDIN_ENV", "AGP_AGY_STDIN"))
        param_command = tuple(getattr(acli, "PARAM_COMMAND", ("CommandLine", "command", "commandLine")))
        param_file = tuple(getattr(acli, "PARAM_FILE", ("Path", "TargetFile", "AbsolutePath", "file_path", "path", "FilePath")))
        denied_actions_key = str(getattr(acli, "DENIED_ACTIONS", "denied_actions"))
        finished_reason_key = str(getattr(acli, "FINISHED_REASON", "finished_reason"))
        print_timeout_val = str(getattr(acli, "PRINT_TIMEOUT", "print_timeout"))
        exit_print_timeout = int(getattr(acli, "EXIT_PRINT_TIMEOUT", 3))
        status_canceled = str(getattr(acli, "STATUS_CANCELED", "CANCELED"))
        status_waiting = str(getattr(acli, "STATUS_WAITING", "WAITING"))
        denied_error_re = getattr(
            acli,
            "DENIED_ERROR",
            re.compile(r"(?i)denied by pre-tool hook|denied permission|permission check failed|not allowed"),
        )
        soft_denied_re = getattr(
            acli,
            "SOFT_DENIED",
            re.compile(r"(?i)^.*\b(?:soft[- ]?denied|requires? (?:approval|permission)|permission required)\b.*$", re.M),
        )

        def _first_of(dct: Dict[str, Any], keys: Tuple[str, ...]) -> str:
            if acli is not None and hasattr(acli, "first_of"):
                return str(acli.first_of(dct, keys) or "")
            for k in keys:
                v = dct.get(k)
                if isinstance(v, str) and v:
                    return v
            return ""

        base_cmd = (
            acli.command(agy_path)
            if acli is not None and hasattr(acli, "command")
            else ([sys.executable, "-X", "utf8", agy_path] if agy_path.endswith(".py") else [agy_path])
        )
        stdin_mode = (
            agy_path.lower().endswith((".cmd", ".bat"))
            or len(prompt) > stdin_over
            or os.environ.get(stdin_env, "") == "1"
        )
        cmd: List[str] = list(base_cmd)
        if model_id:
            cmd.extend([flag_model, model_id])
        cmd.extend(flag_output)
        cmd.extend(flag_mode)
        if prev_cid and not prev_cid.startswith("-"):
            cmd.extend([flag_conv, prev_cid])
        flag_part = list(cmd)
        if stdin_mode:
            cmd.extend(flag_input)
        else:
            cmd.extend([flag_print, prompt])
        assert not any(x in never_flags for x in flag_part) and flag_mode[-1] != "auto"

        if cancel_ev.is_set():
            return

        cwd = workspace if workspace and os.path.isdir(workspace) else HOME
        kw: Dict[str, Any] = {
            "cwd": cwd,
            "stdin": subprocess.PIPE if stdin_mode else subprocess.DEVNULL,
            "stdout": subprocess.PIPE,
            "stderr": subprocess.PIPE,
            "text": True,
            "encoding": "utf-8",
            "errors": "replace",
            "bufsize": 1,
            "env": _agy_env(),
        }
        if WINDOWS:
            kw["creationflags"] = 0x08000000 | 0x00000200  # CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP
            try:  # the CLI's own updater is off in _agy_env(): keep it current, without a window
                if hasattr(compat, "agy_update_daily"):
                    compat.agy_update_daily(list(base_cmd))
            except Exception:
                pass
        else:
            kw["start_new_session"] = True

        proc = subprocess.Popen(cmd, **kw)
        if stdin_mode and proc.stdin is not None:
            try:
                user_line = json.dumps({"event": "user", "message": {"content": prompt}}, ensure_ascii=False)
                proc.stdin.write(user_line + "\n")
                proc.stdin.flush()
                proc.stdin.close()
            except OSError:
                pass
        with self._lock:
            act_entry["proc"] = proc
            already_canceled = cancel_ev.is_set()
        if already_canceled:
            try:
                compat.kill_tree(proc.pid)
            except Exception:
                pass
            return

        stderr_chunks: List[str] = []

        def _drain_stderr() -> None:
            try:
                if proc.stderr is not None:
                    for chunk in iter(lambda: proc.stderr.read(4096), ""):
                        if len(stderr_chunks) < 16:
                            stderr_chunks.append(chunk)
            except OSError:
                pass

        stderr_th = threading.Thread(target=_drain_stderr, daemon=True)
        stderr_th.start()

        cid = prev_cid
        started_emitted = False
        last_text = ""
        done_emitted = False
        denied_list: List[str] = []

        def _ensure_started(new_cid: str = "") -> None:
            nonlocal cid, started_emitted
            if new_cid and not cid:
                cid = new_cid
            if not started_emitted:
                started_emitted = True
                self._record_started(tid, cid, "cli", model_id, act_entry)
                push({"event": "started", "conversation_id": cid, "via": "cli", "model": model_id, "ts": _now_ms()})

        assert proc.stdout is not None
        acc_by_step: Dict[int, str] = {}
        seen_step_sigs: Dict[int, str] = {}
        for raw_line in proc.stdout:
            if cancel_ev.is_set():
                break
            line = raw_line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
            except ValueError:
                continue
            if not isinstance(obj, dict):
                continue

            ev_name = str(obj.get("event") or obj.get("type") or "").lower()
            nested = obj.get(ev_name) if isinstance(obj.get(ev_name), dict) else {}
            found_cid = str(
                obj.get("conversation_id")
                or obj.get("conversationId")
                or obj.get("session_id")
                or nested.get("conversation_id")
                or nested.get("conversationId")
                or ""
            )
            if found_cid and not cid:
                cid = found_cid
                self._record_started(tid, cid, "cli", model_id, act_entry)
            if not started_emitted:
                _ensure_started(found_cid)

            if ev_name in ("init", "system", "start", "started"):
                continue

            # Native `agy --output-format stream-json` step_update events
            if ev_name == "step_update" and isinstance(nested, dict):
                su = nested
                sidx = int(su.get("step_index") or 0)
                stype = str(su.get("step_type") or "").lower()
                sstate = str(su.get("state") or "").upper()
                if stype in ("user_input", "system_message", "ephemeral_message", ""):
                    continue
                if stype in ("agent_response", "planner_response", "assistant"):
                    delta = str(su.get("text_delta") or su.get("text") or "")
                    if delta:
                        acc_by_step[sidx] = acc_by_step.get(sidx, "") + delta
                        txt = acc_by_step[sidx].strip()
                        if txt and txt != last_text:
                            last_text = txt
                            push({"event": "message", "role": "agent", "text": txt, "final": False})
                    continue
                info = su.get("tool_info") if isinstance(su.get("tool_info"), dict) else {}
                raw_tool = str(su.get("tool_name") or info.get("name") or "")
                tool_name = compat.tool(raw_tool) if raw_tool and hasattr(compat, "tool") else raw_tool
                params = info.get("parameters") if isinstance(info.get("parameters"), dict) else {}
                if sstate == "WAITING":
                    desc = str(su.get("summary") or tool_name or stype)
                    push({"event": "approval", "text": f"CLI mode denies interactive approval: {desc}"})
                    continue
                status = "error" if sstate in ("ERROR", "FAILED") else ("done" if sstate == "DONE" else "running")
                cmd_val = re.sub(r"\s+", " ", _first_of(params, param_command)).strip()
                file_val = _first_of(params, param_file)
                kind, activity, target = _classify_tool_activity(tool_name or stype, params, cmd=cmd_val, file_path=file_val)
                if cmd_val and activity == "command":
                    summary = cmd_val[:140]
                elif target:
                    summary = target[:140]
                elif file_val:
                    summary = os.path.basename(file_val) or file_val[:140]
                else:
                    summary = str(su.get("summary") or su.get("command") or tool_name or stype.replace("_", " "))[:140]
                err_obj = info.get("error") if isinstance(info.get("error"), dict) else None
                emsg = re.sub(r"\s+", " ", str(err_obj.get("message") or "")).strip() if err_obj else ""
                step_ev: Dict[str, Any] = {
                    "event": "step",
                    "kind": kind,
                    "activity": activity,
                    "target": target,
                    "summary": summary,
                    "status": status,
                }
                if emsg and status == "error":
                    step_ev["error"] = emsg[:200]
                sig = json.dumps(step_ev, sort_keys=True)
                if seen_step_sigs.get(sidx) != sig:
                    seen_step_sigs[sidx] = sig
                    push({**step_ev, "ts": _now_ms()})
                if err_obj:
                    if denied_error_re.search(emsg):
                        what = cmd_val or file_val or tool_name or stype
                        desc = f"{tool_name or stype}: {what[:120]} — {emsg[:200]}"
                        if desc not in denied_list:
                            denied_list.append(desc)
                            push({
                                "event": "approval",
                                "text": f"CLI mode denied action: {desc}",
                                "denied_actions": [desc],
                            })
                continue

            if ev_name in ("assistant", "message", "text", "response", "content"):
                txt = self._extract_cli_text(obj)
                if txt and txt != last_text:
                    last_text = txt
                    push({"event": "message", "role": "agent", "text": txt, "final": False})
                for tc in self._extract_cli_tools(obj):
                    push(tc)
                continue

            if ev_name in ("tool_use", "tool_call", "step"):
                tname = str(obj.get("name") or obj.get("tool") or obj.get("tool_name") or "tool")
                tparams = obj.get("input") if isinstance(obj.get("input"), dict) else (obj.get("parameters") if isinstance(obj.get("parameters"), dict) else {})
                tcmd = str(tparams.get("CommandLine") or tparams.get("command") or tparams.get("commandLine") or "")
                kind, activity, target = _classify_tool_activity(tname, tparams, cmd=tcmd)
                summary = str(obj.get("summary") or target or tname)[:140]
                push({"event": "step", "kind": kind, "activity": activity, "target": target, "summary": summary, "status": "running", "ts": _now_ms()})
                continue

            if ev_name in ("tool_result",):
                tname = str(obj.get("name") or obj.get("tool") or "tool")
                is_err = bool(obj.get("is_error") or obj.get("error"))
                kind, activity, target = _classify_tool_activity(tname)
                ev_res: Dict[str, Any] = {
                    "event": "step",
                    "kind": kind,
                    "activity": activity,
                    "target": target,
                    "summary": (target or tname)[:140],
                    "status": "error" if is_err else "done",
                    "ts": _now_ms(),
                }
                if is_err and isinstance(obj.get("error"), str):
                    ev_res["error"] = obj["error"][:200]
                push(ev_res)
                continue

            if ev_name in ("approval", "permission", "permission_request"):
                desc = str(obj.get("message") or obj.get("text") or obj.get("tool") or "permission required")
                push({"event": "approval", "text": f"CLI mode denies interactive approval: {desc}"})
                continue

            if ev_name == "error":
                push({"event": "error", "message": str(obj.get("message") or obj.get("error") or nested.get("message") or "CLI error")})
                continue

            if ev_name in ("result", "done", "complete"):
                res_obj = nested if nested else obj
                res_denied: List[str] = []
                for a_ in res_obj.get(denied_actions_key) or []:
                    if isinstance(a_, dict):
                        res_denied.append(f"{a_.get('action') or '?'} ({a_.get('display_name') or '?'})")
                if res_denied and not denied_list:
                    denied_list.extend(res_denied)
                    push({
                        "event": "approval",
                        "text": "CLI mode denied action(s): " + "; ".join(res_denied),
                        "denied_actions": list(res_denied),
                    })
                res_txt = str(res_obj.get("response") or res_obj.get("result") or res_obj.get("text") or "").strip()
                if res_txt:
                    last_text = res_txt
                res_status = str(res_obj.get("status") or "").upper()
                if res_status == status_canceled:
                    push({"event": "done", "summary": "Canceled", "ts": _now_ms()})
                elif res_obj.get(finished_reason_key) == print_timeout_val:
                    push({"event": "error", "message": str(res_obj.get("error") or "Antigravity CLI timed out")})
                elif res_status == status_waiting:
                    push({"event": "error", "message": str(res_obj.get("error") or "Antigravity CLI ended waiting for interactive input")})
                else:
                    is_err = bool(res_obj.get("is_error")) or res_status in ("ERROR", "FAILED")
                    if last_text:
                        push({"event": "message", "role": "agent", "text": last_text, "final": True})
                    if is_err:
                        push({"event": "error", "message": str(res_obj.get("error") or last_text or "CLI execution failed")})
                    else:
                        done_ev: Dict[str, Any] = {"event": "done", "summary": last_text[:200] if last_text else "Done", "ts": _now_ms()}
                        if denied_list:
                            done_ev["denied_actions"] = list(denied_list)
                        push(done_ev)
                done_emitted = True
                break

        stderr_th.join(timeout=2.0)
        stderr_txt = "".join(stderr_chunks)
        rc = proc.wait()

        if cancel_ev.is_set():
            return
        _ensure_started()
        if not denied_list and stderr_txt:
            soft = [re.sub(r"\s+", " ", m.group(0)).strip()[:240] for m in soft_denied_re.finditer(stderr_txt)]
            soft = [x for x in soft if x]
            if soft:
                denied_list.extend(soft[:10])
                push({
                    "event": "approval",
                    "text": "CLI mode denied action(s): " + "; ".join(denied_list),
                    "denied_actions": list(denied_list),
                })
        if not done_emitted:
            if rc == exit_print_timeout:
                push({"event": "error", "message": (stderr_txt or "").strip()[-400:] or "Antigravity CLI timed out"})
            elif rc != 0:
                err_msg = (stderr_txt or "").strip()[-400:] or f"agy exited with code {rc}"
                push({"event": "error", "message": err_msg})
            else:
                if last_text:
                    push({"event": "message", "role": "agent", "text": last_text, "final": True})
                done_ev2: Dict[str, Any] = {"event": "done", "summary": last_text[:200] if last_text else "Done", "ts": _now_ms()}
                if denied_list:
                    done_ev2["denied_actions"] = list(denied_list)
                push(done_ev2)

    @staticmethod
    def _extract_cli_text(obj: Dict[str, Any]) -> str:
        if isinstance(obj.get("text"), str) and obj["text"].strip():
            return obj["text"].strip()
        if isinstance(obj.get("content"), str) and obj["content"].strip():
            return obj["content"].strip()
        msg = obj.get("message")
        if isinstance(msg, str) and msg.strip():
            return msg.strip()
        if isinstance(msg, dict):
            content = msg.get("content")
            if isinstance(content, str) and content.strip():
                return content.strip()
            if isinstance(content, list):
                parts = [
                    str(b.get("text") or "")
                    for b in content
                    if isinstance(b, dict) and b.get("type") == "text" and b.get("text")
                ]
                joined = "\n".join(parts).strip()
                if joined:
                    return joined
        return ""

    @staticmethod
    def _extract_cli_tools(obj: Dict[str, Any]) -> List[Dict[str, Any]]:
        out: List[Dict[str, Any]] = []
        msg = obj.get("message")
        content = msg.get("content") if isinstance(msg, dict) else obj.get("content")
        if isinstance(content, list):
            for b in content:
                if isinstance(b, dict) and b.get("type") in ("tool_use", "tool_call"):
                    tname = str(b.get("name") or "tool")
                    tparams = b.get("input") if isinstance(b.get("input"), dict) else {}
                    tcmd = str(tparams.get("CommandLine") or tparams.get("command") or tparams.get("commandLine") or "")
                    kind, activity, target = _classify_tool_activity(tname, tparams, cmd=tcmd)
                    out.append({
                        "event": "step",
                        "kind": kind,
                        "activity": activity,
                        "target": target,
                        "summary": (target or tname)[:140],
                        "status": "running",
                        "ts": _now_ms(),
                    })
        return out
