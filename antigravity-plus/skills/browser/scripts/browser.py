#!/usr/bin/env python3
"""Antigravity Plus — browser control hub and CLI (local and LAN Chrome browsers).

A single long-lived background hub speaks RFC 6455 WebSocket to paired Chrome extensions
(`/ext`), serves an install page and `/extension.zip`, pairs new browsers via one-time
6-digit codes (`POST /pair`), and exposes a loopback-only authenticated JSON API (`/api/*`)
for this CLI and the bundled MCP server.

  browser.py hub start | stop | status | run [--port N] [--lan]
  browser.py ensure
  browser.py extension [--json]
  browser.py pair
  browser.py lan on | off
  browser.py list
  browser.py forget <browser>
  browser.py page [--browser B] [--tab T] (--tree [--all] | --text | --find Q | --shot [--full] | --console [--errors] | --network | --tabs)
  browser.py act  [--browser B] [--tab T] <op> ...

Stdlib only, Python 3.8+, macOS / Linux / Windows.
"""
from __future__ import annotations

import argparse
import base64
import datetime as dt
import errno
import faulthandler
import filecmp
import hashlib
import hmac
import html
import http.server
import io
import ipaddress
import json
import os
import re
import secrets
import shutil
import signal
import socket
import socketserver
import struct
import subprocess
import sys
import threading
import time
import traceback
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from typing import Any, Dict, List, Optional, Set, Tuple

HERE = os.path.dirname(os.path.abspath(__file__))
PLUGIN = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
EXT_DIR = os.path.abspath(os.path.join(HERE, "..", "extension"))
sys.path.insert(0, os.path.join(PLUGIN, "hooks"))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
import compat  # noqa: E402

WINDOWS = os.name == "nt"
HOME = os.path.expanduser("~")
DATA = os.path.join(HOME, ".gemini", "antigravity-plus")
SETTINGS_PATH = os.path.join(DATA, "settings.json")
BROWSER_DIR = os.path.join(DATA, "browser")
HUB_JSON = os.path.join(BROWSER_DIR, "hub.json")
PAIRED_JSON = os.path.join(BROWSER_DIR, "paired.json")
HUB_LOG = os.path.join(BROWSER_DIR, "hub.log")
HUB_LOCK = os.path.join(BROWSER_DIR, "hub.lock")
SHOTS_DIR = os.path.join(BROWSER_DIR, "shots")
PERM_EXT_DIR = os.path.join(BROWSER_DIR, "extension")
EXT_SKIP = {"__pycache__", ".git", ".DS_Store", "Thumbs.db"}

DEFAULT_HUB_SETTINGS: Dict[str, Any] = {
    "lan": False,
    "port": 8765,
    "rewriteLocalhost": True,
    "default": None,
    "chat": True,
}

WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
EXTENSION_ID = "nbdklgbaadmfiaafefebnefkdnoiofbg"
AG_POLL_INTERVAL = 30.0
RECONNECT_GRACE = 35.0  # after the hub starts: how long a paired Chrome on this computer may take to connect (its
                        # extension retries every 30 s), during which a call waits for it instead of «no browser»
STANDBY_POLL = 2.0      # `hub run --standby` (Desktop's sidecar): how often it looks whether the serving hub is gone
STANDBY_RECHECK = 60.0  # … by its pid; over HTTP (/api/status, a line in hub.log each) only this often
MAX_WS_FRAME = 32 * 1024 * 1024  # 32 MB for full-page screenshots
PAIR_CODE_TTL = 600.0            # 10 minutes
PAIR_RATE_LIMIT = 5              # wrong tries per IP per minute
PAIR_RATE_WINDOW = 60.0
HELLO_TIMEOUT = 10.0
TABS_TIMEOUT = 3.0
DEFAULT_CALL_TIMEOUT = 30.0
TCP_PROBE_TIMEOUT = 0.5
HOST_IPS_TTL = 300.0             # the hostname's addresses are looked up again after 5 minutes
HOST_LOOKUP_WAIT = 1.0           # the first caller waits this long for that lookup at most

EXIT_OK = 0
EXIT_ERR = 1
EXIT_USER = 2
EXIT_TIMEOUT = 3

USER_ERROR_CODES = {
    "dialog",
    "no_browser",
    "ambiguous_browser",
    "no_tab",
    "not_allowed",
    "unpaired",
    "localhost_only",
}


# --------------------------------------------------------------------------- files & settings


def _atomic_write_json(path: str, data: Any, mode: Optional[int] = None) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = f"{path}.{os.getpid()}.{threading.get_ident()}.tmp"
    text = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)
    if mode is not None and not WINDOWS:
        try:
            os.chmod(tmp, mode)
        except OSError:
            pass
    compat.replace(tmp, path)


def _read_json(path: str) -> Any:
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def hub_settings() -> Dict[str, Any]:
    """Read `browserHub` from ~/.gemini/antigravity-plus/settings.json with defaults."""
    out = dict(DEFAULT_HUB_SETTINGS)
    raw = _read_json(SETTINGS_PATH)
    if isinstance(raw, dict) and isinstance(raw.get("browserHub"), dict):
        bh = raw["browserHub"]
        if isinstance(bh.get("lan"), bool):
            out["lan"] = bh["lan"]
        if isinstance(bh.get("port"), int) and not isinstance(bh.get("port"), bool) and 0 <= bh["port"] < 65536:
            out["port"] = bh["port"]
        if isinstance(bh.get("rewriteLocalhost"), bool):
            out["rewriteLocalhost"] = bh["rewriteLocalhost"]
        if "default" in bh and (bh["default"] is None or isinstance(bh["default"], str)):
            out["default"] = bh["default"]
        if isinstance(bh.get("chat"), bool):
            out["chat"] = bh["chat"]
    return out


def save_hub_settings(**changes: Any) -> Dict[str, Any]:
    """Update keys inside `browserHub` in settings.json safely under the shared lock."""
    os.makedirs(DATA, exist_ok=True)
    with open(SETTINGS_PATH + ".lock", "w", encoding="utf-8") as lock_fh:
        compat.lock(lock_fh)
        try:
            raw = _read_json(SETTINGS_PATH)
            if not isinstance(raw, dict):
                raw = {}
            bh = raw.get("browserHub")
            if not isinstance(bh, dict):
                bh = dict(DEFAULT_HUB_SETTINGS)
            else:
                merged = dict(DEFAULT_HUB_SETTINGS)
                merged.update(bh)
                bh = merged
            bh.update(changes)
            raw["browserHub"] = bh
            _atomic_write_json(SETTINGS_PATH, raw)
        finally:
            compat.unlock(lock_fh)
    return hub_settings()


_PLUGIN_VERSION_CACHE: Optional[str] = None
_AGY_VERSION_CACHE: Dict[Tuple[str, float], str] = {}


def extension_id() -> str:
    """Pinned Chrome extension ID, overridable via AGP_BROWSER_EXTENSION_ID for tests/dev."""
    return (os.environ.get("AGP_BROWSER_EXTENSION_ID") or EXTENSION_ID).strip() or EXTENSION_ID


def _plugin_version() -> str:
    global _PLUGIN_VERSION_CACHE
    if _PLUGIN_VERSION_CACHE is not None:
        return _PLUGIN_VERSION_CACHE
    try:
        with open(os.path.join(PLUGIN, "plugin.json"), encoding="utf-8") as f:
            m = re.search(r'"version"\s*:\s*"([^"]+)"', f.read())
        if m:
            _PLUGIN_VERSION_CACHE = m.group(1)
            return _PLUGIN_VERSION_CACHE
    except OSError:
        pass
    _PLUGIN_VERSION_CACHE = "0.0.0"
    return _PLUGIN_VERSION_CACHE


def _installed_version() -> str:
    """plugin.json's version now ("" when unreadable) — _plugin_version() keeps the one this process started with."""
    try:
        with open(os.path.join(PLUGIN, "plugin.json"), encoding="utf-8") as f:
            m = re.search(r'"version"\s*:\s*"([^"]+)"', f.read())
        return m.group(1) if m else ""
    except OSError:
        return ""


def _test_antigravity_override() -> Optional[Dict[str, Any]]:
    if os.environ.get("AGP_BROWSER_TEST_SEAM") != "1":
        return None
    raw = (os.environ.get("AGP_BROWSER_TEST_ANTIGRAVITY") or "").strip()
    if not raw:
        return None
    if raw.startswith("{"):
        try:
            obj = json.loads(raw)
            return obj if isinstance(obj, dict) else None
        except ValueError:
            return None
    obj = _read_json(raw)
    return obj if isinstance(obj, dict) else None


def _find_agy_binary() -> str:
    found = shutil.which("agy")
    if found and os.path.isfile(found):
        return found
    if WINDOWS:
        local = os.environ.get("LOCALAPPDATA") or os.path.join(HOME, "AppData", "Local")
        cands = [
            os.path.join(local, "agy", "bin", "agy.exe"),
            os.path.join(HOME, ".agy", "bin", "agy.exe"),
            os.path.join(HOME, ".gemini", "antigravity-cli", "bin", "agy.exe"),
        ]
    else:
        cands = [
            os.path.join(HOME, ".local", "bin", "agy"),
            os.path.join(HOME, ".agy", "bin", "agy"),
            os.path.join(HOME, ".gemini", "antigravity-cli", "bin", "agy"),
            "/usr/local/bin/agy",
            "/opt/homebrew/bin/agy",
        ]
    for p in cands:
        if p and os.path.isfile(p) and os.access(p, os.X_OK):
            return p
    return ""


def _agy_version(path: str) -> str:
    try:
        mtime = os.path.getmtime(path)
    except OSError:
        mtime = 0.0
    key = (path, mtime)
    if key in _AGY_VERSION_CACHE:
        return _AGY_VERSION_CACHE[key]
    ver = ""
    try:
        kw: Dict[str, Any] = {
            "capture_output": True,
            "text": True,
            "encoding": "utf-8",
            "errors": "replace",
            "timeout": 3.0,
        }
        if WINDOWS:
            kw["creationflags"] = 0x08000000
        r = subprocess.run([path, "--version"], **kw)
        if r.returncode == 0:
            for line in (r.stdout or "").splitlines():
                s = line.strip()
                if s:
                    ver = re.sub(r"^agy\s+", "", s, flags=re.I)
                    break
    except (OSError, subprocess.TimeoutExpired):
        pass
    _AGY_VERSION_CACHE[key] = ver
    return ver


def detect_antigravity() -> Dict[str, Any]:
    """Detect Antigravity Desktop (running language server) and Antigravity CLI (`agy`)."""
    override = _test_antigravity_override()
    if override is not None:
        desktop_ov = override.get("desktop") if isinstance(override.get("desktop"), dict) else {}
        cli_ov = override.get("cli") if isinstance(override.get("cli"), dict) else {}
        desktop = {
            "running": bool(desktop_ov.get("running", False)),
            "version": str(desktop_ov.get("version") or ""),
        }
        cli = {
            "installed": bool(cli_ov.get("installed", False)),
            "path": str(cli_ov.get("path") or ""),
            "version": str(cli_ov.get("version") or ""),
        }
        if "default" in override:
            default = override.get("default")
        else:
            default = "desktop" if desktop["running"] else ("cli" if cli["installed"] else None)
        return {"desktop": desktop, "cli": cli, "default": default}

    ls = None
    try:
        ls = compat.language_server(probe=1.0)
    except Exception:
        ls = None
    desktop = {
        "running": ls is not None,
        "version": (ls.version or "") if ls is not None else "",
    }
    agy_path = _find_agy_binary()
    if agy_path:
        cli = {
            "installed": True,
            "path": agy_path,
            "version": _agy_version(agy_path),
        }
    else:
        cli = {"installed": False, "path": "", "version": ""}
    default = "desktop" if desktop["running"] else ("cli" if cli["installed"] else None)
    return {"desktop": desktop, "cli": cli, "default": default}


def _log(msg: str) -> None:
    try:
        os.makedirs(BROWSER_DIR, exist_ok=True)
        ts = dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        with open(HUB_LOG, "a", encoding="utf-8") as f:
            f.write(f"[{ts}] {msg}\n")
    except OSError:
        pass


# --------------------------------------------------------------------------- network helpers


def normalize_ip(ip: str) -> str:
    ip = (ip or "").strip()
    if ip.startswith("::ffff:"):
        ip = ip[7:]
    if "%" in ip:
        ip = ip.split("%", 1)[0]
    return ip


def is_loopback_ip(ip: str) -> bool:
    try:
        return ipaddress.ip_address(normalize_ip(ip)).is_loopback
    except ValueError:
        return False


_host_ips: Set[str] = set()
_host_ips_at = 0.0  # when the last hostname lookup finished; 0 = never
_host_lookup: Optional[threading.Thread] = None
_host_lock = threading.Lock()


def _lookup_hostname_ips() -> None:
    global _host_ips, _host_ips_at
    ips: Set[str] = set()
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None):
            addr = normalize_ip(info[4][0])
            if addr:
                ips.add(addr)
    except (OSError, UnicodeError):
        pass
    with _host_lock:
        _host_ips = ips
        _host_ips_at = time.time()


def hostname_ips(wait: float = HOST_LOOKUP_WAIT) -> Set[str]:
    """This computer's hostname addresses. The lookup can take seconds (macOS asks mDNS about
    `<name>.local` and waits out its timeout), so it runs in a background thread and is kept for
    HOST_IPS_TTL; a stale answer is served while a new one is looked up, and before the first answer
    a caller waits at most `wait` seconds — the hub's lock and HTTP clients never wait on DNS."""
    global _host_lookup
    with _host_lock:
        if not _host_ips_at or time.time() - _host_ips_at >= HOST_IPS_TTL:
            if _host_lookup is None or not _host_lookup.is_alive():
                _host_lookup = threading.Thread(target=_lookup_hostname_ips, name="agp-host-ips", daemon=True)
                _host_lookup.start()
        th, ips, known = _host_lookup, set(_host_ips), bool(_host_ips_at)
    if not known and th is not None and wait > 0:
        th.join(timeout=wait)
        with _host_lock:
            ips = set(_host_ips)
    return ips


def local_host_ips() -> Set[str]:
    """IPs belonging to this computer (loopback, hostname addresses, default-route address)."""
    ips: Set[str] = {"127.0.0.1", "::1"} | hostname_ips()
    for probe in ("8.8.8.8", "192.0.2.1"):
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            try:
                s.connect((probe, 80))
                addr = normalize_ip(s.getsockname()[0])
                if addr and addr != "0.0.0.0":
                    ips.add(addr)
            finally:
                s.close()
        except OSError:
            pass
    return ips


def lan_ipv4_addresses() -> List[str]:
    """Non-loopback IPv4 addresses of this machine for pairing instructions."""
    out: List[str] = []
    for ip in sorted(local_host_ips()):
        try:
            obj = ipaddress.ip_address(ip)
            if obj.version == 4 and not obj.is_loopback and not obj.is_unspecified:
                out.append(ip)
        except ValueError:
            pass
    return out


def is_local_ip(ip: str) -> bool:
    norm = normalize_ip(ip)
    if is_loopback_ip(norm):
        return True
    return norm in local_host_ips()


def _is_localhost_host(host: str) -> bool:
    h = (host or "").strip().lower().rstrip(".")
    return h in ("localhost", "127.0.0.1", "0.0.0.0", "::1") or h.endswith(".localhost")


def _tcp_reachable(host: str, port: int, timeout: float = TCP_PROBE_TIMEOUT) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def _rewrite_localhost_url(url: str, hub_ip: str) -> Tuple[Optional[str], Optional[str], Optional[int]]:
    """If `url` points to localhost, return (rewritten_url, note, port); else (None, None, None)."""
    try:
        parts = urllib.parse.urlsplit(url)
    except ValueError:
        return None, None, None
    if parts.scheme.lower() not in ("http", "https"):
        return None, None, None
    host = parts.hostname or ""
    if not _is_localhost_host(host):
        return None, None, None
    port = parts.port
    eff_port = port if port is not None else (443 if parts.scheme.lower() == "https" else 80)
    target_host = f"[{hub_ip}]" if ":" in hub_ip and not hub_ip.startswith("[") else hub_ip
    userinfo = ""
    if parts.username is not None:
        userinfo = parts.username
        if parts.password is not None:
            userinfo += ":" + parts.password
        userinfo += "@"
    new_netloc = f"{userinfo}{target_host}:{port}" if port is not None else f"{userinfo}{target_host}"
    new_url = urllib.parse.urlunsplit((parts.scheme, new_netloc, parts.path, parts.query, parts.fragment))
    orig_label = f"{host}:{eff_port}" if port is not None else host
    new_label = f"{hub_ip}:{eff_port}" if port is not None else hub_ip
    note = f"{orig_label} → {new_label}: the browser is on another device"
    return new_url, note, eff_port


# --------------------------------------------------------------------------- RFC 6455 WebSocket


class WebSocketError(Exception):
    pass


def _apply_mask(data: bytes, mask: bytes) -> bytes:
    n = len(data)
    if not n:
        return b""
    full_mask = (mask * ((n + 3) // 4))[:n]
    return (int.from_bytes(data, "big") ^ int.from_bytes(full_mask, "big")).to_bytes(n, "big")


def _read_exact(rfile: Any, n: int) -> bytes:
    buf = bytearray()
    while len(buf) < n:
        chunk = rfile.read(n - len(buf))
        if not chunk:
            raise EOFError("WebSocket closed")
        buf.extend(chunk)
    return bytes(buf)


def ws_encode_frame(opcode: int, payload: bytes, mask: bool = False, fin: bool = True) -> bytes:
    b0 = (0x80 if fin else 0x00) | (opcode & 0x0F)
    length = len(payload)
    mask_bit = 0x80 if mask else 0x00
    header = bytearray([b0])
    if length < 126:
        header.append(mask_bit | length)
    elif length < 65536:
        header.append(mask_bit | 126)
        header.extend(struct.pack("!H", length))
    else:
        header.append(mask_bit | 127)
        header.extend(struct.pack("!Q", length))
    if mask:
        key = os.urandom(4)
        header.extend(key)
        return bytes(header) + _apply_mask(payload, key)
    return bytes(header) + payload


def ws_read_frame(rfile: Any, require_mask: bool = True, max_size: int = MAX_WS_FRAME) -> Tuple[bool, int, bytes]:
    hdr = _read_exact(rfile, 2)
    fin = bool(hdr[0] & 0x80)
    opcode = hdr[0] & 0x0F
    masked = bool(hdr[1] & 0x80)
    length = hdr[1] & 0x7F
    if require_mask and not masked:
        raise WebSocketError("Client frame must be masked")
    if length == 126:
        length = struct.unpack("!H", _read_exact(rfile, 2))[0]
    elif length == 127:
        length = struct.unpack("!Q", _read_exact(rfile, 8))[0]
    if opcode >= 0x8 and length > 125:
        raise WebSocketError("Control frame payload too large")
    if length > max_size:
        raise WebSocketError(f"Frame size {length} exceeds limit {max_size}")
    mask_key = _read_exact(rfile, 4) if masked else b""
    payload = _read_exact(rfile, length) if length else b""
    if masked and payload:
        payload = _apply_mask(payload, mask_key)
    return fin, opcode, payload


class WebSocketConn:
    """Thread-safe RFC 6455 WebSocket wrapper over an upgraded HTTP connection."""

    def __init__(self, sock: socket.socket, rfile: Any) -> None:
        self.sock = sock
        self.rfile = rfile
        self._send_lock = threading.Lock()
        self.closed = False

    def send_frame(self, opcode: int, payload: bytes) -> None:
        frame = ws_encode_frame(opcode, payload, mask=False, fin=True)
        with self._send_lock:
            if self.closed:
                raise EOFError("WebSocket closed")
            self.sock.sendall(frame)

    def send_json(self, obj: Dict[str, Any]) -> None:
        raw = json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        self.send_frame(0x1, raw)

    def send_close(self, code: int = 1000, reason: str = "") -> None:
        payload = struct.pack("!H", code) + reason.encode("utf-8")[:120]
        try:
            self.send_frame(0x8, payload)
        except OSError:
            pass
        self.close()

    def close(self) -> None:
        with self._send_lock:
            self.closed = True
        try:
            self.sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        try:
            self.sock.close()
        except OSError:
            pass

    def recv_text(self) -> Optional[str]:
        """Read the next complete text message (handling fragmentation and control frames).
        Returns None on clean close."""
        fragments: List[bytes] = []
        total = 0
        msg_opcode: Optional[int] = None
        while True:
            try:
                fin, opcode, payload = ws_read_frame(self.rfile, require_mask=True, max_size=MAX_WS_FRAME)
            except EOFError:
                return None
            if opcode == 0x8:  # close
                try:
                    self.send_frame(0x8, payload[:2] if len(payload) >= 2 else struct.pack("!H", 1000))
                except OSError:
                    pass
                self.close()
                return None
            if opcode == 0x9:  # ping -> pong
                self.send_frame(0xA, payload)
                continue
            if opcode == 0xA:  # pong
                continue
            if opcode in (0x1, 0x2):
                if msg_opcode is not None:
                    raise WebSocketError("Unexpected new data frame inside fragmented message")
                msg_opcode = opcode
                total = len(payload)
                if total > MAX_WS_FRAME:
                    raise WebSocketError("Message exceeds max size")
                if fin:
                    return payload.decode("utf-8", errors="replace")
                fragments = [payload]
            elif opcode == 0x0:
                if msg_opcode is None:
                    raise WebSocketError("Unexpected continuation frame")
                total += len(payload)
                if total > MAX_WS_FRAME:
                    raise WebSocketError("Fragmented message exceeds max size")
                fragments.append(payload)
                if fin:
                    return b"".join(fragments).decode("utf-8", errors="replace")
            else:
                raise WebSocketError(f"Unsupported opcode {opcode}")


# --------------------------------------------------------------------------- Hub state & server


class BrowserSession:
    """One live WebSocket connection from a paired Chrome extension."""

    def __init__(
        self,
        browser_id: str,
        bid: str,
        name: str,
        where: str,
        ip: str,
        hub_ip: str,
        ua: str,
        platform: str,
        version: str,
        ws: WebSocketConn,
    ) -> None:
        self.browser_id = browser_id
        self.id = bid
        self.name = name
        self.where = where
        self.ip = ip
        self.hub_ip = hub_ip
        self.ua = ua
        self.platform = platform
        self.version = version
        self.ws = ws
        self.connected_at = time.time()
        self.last_seen = time.time()
        self.state: Dict[str, Any] = {
            "allowed": True,
            "tab_access": "agent",
            "allowed_tabs": [],
            "all_tabs": False,
            "allow_js": False,
        }
        self._lock = threading.Lock()
        self._next_cmd = 1
        self._pending: Dict[int, Tuple[threading.Event, List[Dict[str, Any]]]] = {}

    def call(self, op: str, args: Dict[str, Any], timeout: float = DEFAULT_CALL_TIMEOUT,
             owner: str = "", parent: str = "") -> Dict[str, Any]:
        """`owner`: the agent that sent the command (its conversation / session id, "" unknown) — the extension keeps
        each agent in its own tab and runs commands on different tabs side by side; `parent`: for a subagent, its
        parent agent's id (it may go on in the parent's tab)."""
        ev = threading.Event()
        box: List[Dict[str, Any]] = []
        with self._lock:
            cmd_id = self._next_cmd
            self._next_cmd += 1
            self._pending[cmd_id] = (ev, box)
        try:
            # timeout_ms: the extension gives up a little earlier and says why (a dialog, a page that doesn't answer)
            msg: Dict[str, Any] = {"type": "cmd", "id": cmd_id, "op": op, "args": args, "timeout_ms": int(timeout * 1000)}
            if owner:
                msg["owner"] = owner
                if parent and parent != owner:
                    msg["parent"] = parent
            self.ws.send_json(msg)
        except OSError as e:
            with self._lock:
                self._pending.pop(cmd_id, None)
            return {"ok": False, "code": "failed", "error": f"Browser disconnected: {e}"}
        if not ev.wait(timeout=timeout):
            with self._lock:
                self._pending.pop(cmd_id, None)
            return {"ok": False, "code": "timeout",
                    "error": f"Timed out after {timeout:.1f}s waiting for {op}: the browser sent no answer (Chrome busy, "
                             "or an extension older than the hub — reload it on chrome://extensions)"}
        return box[0] if box else {"ok": False, "code": "failed", "error": "Browser disconnected"}

    def resolve(self, cmd_id: int, msg: Dict[str, Any]) -> None:
        with self._lock:
            entry = self._pending.pop(cmd_id, None)
        if entry:
            ev, box = entry
            box.append(msg)
            ev.set()

    def fail_all(self, reason: str = "Browser disconnected") -> None:
        with self._lock:
            pending = list(self._pending.values())
            self._pending.clear()
        for ev, box in pending:
            box.append({"ok": False, "code": "failed", "error": reason})
            ev.set()


class BrowserHub:
    """In-memory state + persistence for the Antigravity Plus browser hub."""

    def __init__(self, bind: str, port: int, lan: bool) -> None:
        # The version of the code this hub runs, read now: read on the first request instead, a hub started before an
        # update answered with the version the update had just written, and the installer left it running old code.
        _plugin_version()
        self.bind = bind
        self.port = port
        self.lan = lan
        self.started = time.time()
        self.api_token = secrets.token_urlsafe(32)
        self.name = os.environ.get("AGP_BROWSER_HUB_NAME") or socket.gethostname() or "Antigravity Hub"
        self.lock = threading.RLock()
        self.sessions: Dict[str, BrowserSession] = {}  # bid -> BrowserSession
        self.pair_codes: Dict[str, float] = {}          # code -> expires_at
        self.pair_failures: Dict[str, List[float]] = {} # ip -> [timestamps]
        self.server: Optional[http.server.ThreadingHTTPServer] = None
        self.antigravity: Dict[str, Any] = detect_antigravity()
        import agchat  # the side-panel chat: the hub's alone — a client command (page, act) doesn't load it
        self.chat = agchat.ChatManager(antigravity_fn=self.get_antigravity)
        self._monitor_stop = threading.Event()
        self._monitor_thread: Optional[threading.Thread] = None

        paired_data = self._load_paired_unlocked()
        self.hub_id: str = paired_data["hub_id"]
        self._paired_next: int = paired_data["next_id"]
        self.paired: Dict[str, Dict[str, Any]] = {b["id"]: b for b in paired_data["browsers"]}
        self._save_paired_unlocked()
        hostname_ips(wait=0)  # start the slow hostname lookup now, before the first remote browser

    def _load_paired_unlocked(self) -> Dict[str, Any]:
        raw = _read_json(PAIRED_JSON)
        hub_id = ""
        next_id = 1
        browsers: List[Dict[str, Any]] = []
        if isinstance(raw, dict):
            if isinstance(raw.get("hub_id"), str) and raw["hub_id"]:
                hub_id = raw["hub_id"]
            if isinstance(raw.get("next_id"), int) and raw["next_id"] >= 1:
                next_id = raw["next_id"]
            if isinstance(raw.get("browsers"), list):
                browsers = [b for b in raw["browsers"] if isinstance(b, dict) and isinstance(b.get("id"), str)]
        elif isinstance(raw, list):
            browsers = [b for b in raw if isinstance(b, dict) and isinstance(b.get("id"), str)]
        if not hub_id:
            old_hub = _read_json(HUB_JSON)
            if isinstance(old_hub, dict) and isinstance(old_hub.get("hub_id"), str) and old_hub["hub_id"]:
                hub_id = old_hub["hub_id"]
            else:
                hub_id = secrets.token_hex(8)
        for b in browsers:
            m = re.match(r"^b(\d+)$", b["id"])
            if m:
                next_id = max(next_id, int(m.group(1)) + 1)
        return {"hub_id": hub_id, "next_id": next_id, "browsers": browsers}

    def _save_paired_unlocked(self) -> None:
        data = {
            "hub_id": self.hub_id,
            "next_id": self._paired_next,
            "browsers": list(self.paired.values()),
        }
        _atomic_write_json(PAIRED_JSON, data, mode=0o600)

    def write_hub_json(self) -> None:
        data = {
            "pid": os.getpid(),
            "port": self.port,
            "bind": self.bind,
            "started": self.started,
            "api_token": self.api_token,
            "hub_id": self.hub_id,
            "name": self.name,
        }
        _atomic_write_json(HUB_JSON, data, mode=0o600)

    def remove_hub_json(self) -> None:
        cur = _read_json(HUB_JSON)
        if isinstance(cur, dict) and cur.get("pid") == os.getpid():
            try:
                os.remove(HUB_JSON)
            except OSError:
                pass

    def pair_ttl(self) -> float:
        try:
            v = float(os.environ.get("AGP_BROWSER_PAIR_TTL") or PAIR_CODE_TTL)
            return v if v > 0 else PAIR_CODE_TTL
        except ValueError:
            return PAIR_CODE_TTL

    def create_pair_code(self) -> Tuple[str, float]:
        now = time.time()
        ttl = self.pair_ttl()
        with self.lock:
            self._prune_codes_unlocked(now)
            code = f"{secrets.randbelow(1_000_000):06d}"
            while code in self.pair_codes:
                code = f"{secrets.randbelow(1_000_000):06d}"
            self.pair_codes[code] = now + ttl
        return code, ttl

    def _prune_codes_unlocked(self, now: float) -> None:
        expired = [c for c, exp in self.pair_codes.items() if exp <= now]
        for c in expired:
            del self.pair_codes[c]

    def _ag_poll_interval(self) -> float:
        try:
            v = float(os.environ.get("AGP_BROWSER_AG_POLL_INTERVAL") or AG_POLL_INTERVAL)
            return v if v > 0 else AG_POLL_INTERVAL
        except ValueError:
            return AG_POLL_INTERVAL

    def get_antigravity(self) -> Dict[str, Any]:
        with self.lock:
            return json.loads(json.dumps(self.antigravity))

    def refresh_antigravity(self) -> Dict[str, Any]:
        new = detect_antigravity()
        sessions: List[BrowserSession] = []
        changed = False
        with self.lock:
            if new != self.antigravity:
                self.antigravity = new
                changed = True
                sessions = list(self.sessions.values())
        if changed and sessions:
            msg = {"type": "hub_state", "antigravity": new}
            for sess in sessions:
                try:
                    sess.ws.send_json(msg)
                except (OSError, EOFError):
                    pass
        return json.loads(json.dumps(new))

    def start_monitor(self) -> None:
        if self._monitor_thread is not None and self._monitor_thread.is_alive():
            return
        self._monitor_stop.clear()

        def _loop() -> None:
            while not self._monitor_stop.wait(timeout=self._ag_poll_interval()):
                try:
                    self.refresh_antigravity()
                except Exception as e:
                    _log(f"antigravity monitor error: {e}")

        self._monitor_thread = threading.Thread(target=_loop, name="agp-ag-monitor", daemon=True)
        self._monitor_thread.start()

    def stop_monitor(self) -> None:
        self._monitor_stop.set()
        th = self._monitor_thread
        if th is not None and th.is_alive():
            th.join(timeout=2.0)
        self._monitor_thread = None

    def redeem_pair(self, peer_ip: str, body: Dict[str, Any], origin: str = "") -> Tuple[int, Dict[str, Any]]:
        now = time.time()
        code = str(body.get("code") or "").strip()
        browser_id = str(body.get("browser_id") or "").strip()
        name = str(body.get("name") or "").strip() or "Chrome"
        ua = str(body.get("ua") or "").strip()
        expected_origin = f"chrome-extension://{extension_id()}"
        auto_pair = (not code) and is_loopback_ip(peer_ip) and (origin == expected_origin)
        where = "local" if is_local_ip(peer_ip) else "remote"  # before the lock: it may look up this computer's name

        with self.lock:
            if not auto_pair:
                fails = [t for t in self.pair_failures.get(peer_ip, []) if now - t < PAIR_RATE_WINDOW]
                self.pair_failures[peer_ip] = fails
                if len(fails) >= PAIR_RATE_LIMIT:
                    return 429, {"error": "rate_limited", "message": "Too many failed pairing attempts; try again later"}

                self._prune_codes_unlocked(now)
                if not code or code not in self.pair_codes:
                    fails.append(now)
                    self.pair_failures[peer_ip] = fails
                    return 403, {"error": "invalid_code", "message": "Invalid or expired pairing code"}

                if not browser_id:
                    return 400, {"error": "bad_request", "message": "browser_id is required"}

                # Consume one-time code
                del self.pair_codes[code]
            else:
                if not browser_id:
                    return 400, {"error": "bad_request", "message": "browser_id is required"}

            token = secrets.token_urlsafe(32)
            token_sha = hashlib.sha256(token.encode("utf-8")).hexdigest()

            existing = None
            for entry in self.paired.values():
                if entry.get("browser_id") == browser_id:
                    existing = entry
                    break

            if existing is not None:
                bid = existing["id"]
                existing["name"] = name
                existing["token_sha256"] = token_sha
                existing["paired_at"] = now
                existing["last_ip"] = peer_ip
                existing["where"] = where
                existing["last_seen"] = now
                existing["ua"] = ua
            else:
                bid = f"b{self._paired_next}"
                self._paired_next += 1
                self.paired[bid] = {
                    "id": bid,
                    "browser_id": browser_id,
                    "name": name,
                    "token_sha256": token_sha,
                    "paired_at": now,
                    "last_ip": peer_ip,
                    "where": where,
                    "last_seen": now,
                    "ua": ua,
                }
            self._save_paired_unlocked()

        resp: Dict[str, Any] = {
            "token": token,
            "hub": {"id": self.hub_id, "name": self.name},
            "browser": {"id": bid},
        }
        if auto_pair:
            resp["auto"] = True
        return 200, resp

    def authenticate_ws(
        self,
        hello: Dict[str, Any],
        peer_ip: str,
        hub_ip: str,
        ws: WebSocketConn,
    ) -> Tuple[Optional[BrowserSession], Optional[Dict[str, Any]]]:
        if not isinstance(hello, dict) or hello.get("type") != "hello":
            return None, {"type": "error", "code": "bad_hello", "message": "First message must be type=hello"}
        token = hello.get("token")
        browser_id = hello.get("browser_id")
        if not isinstance(token, str) or not token or not isinstance(browser_id, str) or not browser_id:
            return None, {"type": "error", "code": "bad_hello", "message": "hello requires token and browser_id"}

        token_sha = hashlib.sha256(token.encode("utf-8")).hexdigest()
        now = time.time()
        where = "local" if is_local_ip(peer_ip) else "remote"

        with self.lock:
            matched = None
            for entry in self.paired.values():
                if entry.get("browser_id") == browser_id:
                    matched = entry
                    break
            if matched is None or not hmac.compare_digest(token_sha, str(matched.get("token_sha256") or "")):
                return None, {"type": "error", "code": "unpaired", "message": "Unknown browser or invalid token"}

            bid = matched["id"]
            name = str(hello.get("name") or matched.get("name") or "Chrome").strip() or "Chrome"
            ua = str(hello.get("ua") or matched.get("ua") or "")
            platform = str(hello.get("platform") or "")
            version = str(hello.get("version") or "")
            matched["name"] = name
            matched["ua"] = ua
            matched["last_ip"] = peer_ip
            matched["where"] = where
            matched["last_seen"] = now
            self._save_paired_unlocked()

            old = self.sessions.get(bid)
            sess = BrowserSession(browser_id, bid, name, where, peer_ip, hub_ip, ua, platform, version, ws)
            self.sessions[bid] = sess

        if old is not None:
            old.fail_all("Replaced by a newer connection")
            old.ws.close()

        return sess, None

    def unregister_session(self, sess: BrowserSession) -> None:
        sess.fail_all("Browser disconnected")
        with self.lock:
            if self.sessions.get(sess.id) is sess:
                del self.sessions[sess.id]
            entry = self.paired.get(sess.id)
            if entry is not None:
                entry["last_seen"] = sess.last_seen
                self._save_paired_unlocked()

    def update_state(self, sess: BrowserSession, msg: Dict[str, Any]) -> None:
        sess.last_seen = time.time()
        with self.lock:
            for k in ("allowed", "all_tabs", "allow_js"):
                if isinstance(msg.get(k), bool):
                    sess.state[k] = msg[k]
            if msg.get("tab_access") in ("agent", "all"):
                sess.state["tab_access"] = msg["tab_access"]
                sess.state["all_tabs"] = msg["tab_access"] == "all"
            if isinstance(msg.get("allowed_tabs"), list):
                sess.state["allowed_tabs"] = [int(t) for t in msg["allowed_tabs"] if isinstance(t, int)]
            if isinstance(msg.get("name"), str) and msg["name"].strip():
                sess.name = msg["name"].strip()
                entry = self.paired.get(sess.id)
                if entry is not None:
                    entry["name"] = sess.name
                    entry["last_seen"] = sess.last_seen
                    self._save_paired_unlocked()

    def forget_browser(self, selector: str) -> Dict[str, Any]:
        q = (selector or "").strip()
        if not q:
            return {"ok": False, "error": "Specify a browser id or name"}
        q_low = q.lower()
        sess_to_close: Optional[BrowserSession] = None
        with self.lock:
            target = None
            if q_low in self.paired:
                target = self.paired[q_low]
            else:
                matches = [b for b in self.paired.values() if q_low in str(b.get("name") or "").lower()]
                if len(matches) == 1:
                    target = matches[0]
                elif len(matches) > 1:
                    names = ", ".join(f"{b['id']} ({b['name']})" for b in matches)
                    return {"ok": False, "error": f"Ambiguous browser {q!r}: {names}"}
            if target is None:
                return {"ok": False, "error": f"No paired browser matching {q!r}"}
            bid = target["id"]
            name = target.get("name", "")
            del self.paired[bid]
            self._save_paired_unlocked()
            sess_to_close = self.sessions.pop(bid, None)
        if sess_to_close is not None:
            sess_to_close.fail_all("Browser forgotten")
            sess_to_close.ws.send_close(1000, "forgotten")
        return {"ok": True, "id": bid, "name": name}

    def list_browsers(self) -> List[Dict[str, Any]]:
        with self.lock:
            paired_copy = [dict(b) for b in self.paired.values()]
            active_copy = dict(self.sessions)

        # Fetch tabs concurrently from all connected browsers (3 s timeout each)
        tabs_by_id: Dict[str, List[Dict[str, Any]]] = {}
        threads: List[threading.Thread] = []

        def _fetch_tabs(bid: str, s: BrowserSession) -> None:
            res = s.call("tabs", {}, timeout=TABS_TIMEOUT)
            if res.get("ok") and isinstance(res.get("data"), dict):
                t = res["data"].get("tabs")
                if isinstance(t, list):
                    tabs_by_id[bid] = t

        for bid, sess in active_copy.items():
            th = threading.Thread(target=_fetch_tabs, args=(bid, sess), daemon=True)
            th.start()
            threads.append(th)
        for th in threads:
            th.join(timeout=TABS_TIMEOUT + 0.5)

        out: List[Dict[str, Any]] = []
        for entry in sorted(paired_copy, key=lambda b: b["id"]):
            bid = entry["id"]
            sess = active_copy.get(bid)
            if sess is not None:
                out.append({
                    "id": bid,
                    "name": sess.name,
                    "connected": True,
                    "where": sess.where,
                    "ip": sess.ip,
                    "hub_ip": sess.hub_ip,
                    "ua": sess.ua,
                    "platform": sess.platform,
                    "version": sess.version,
                    "paired_at": entry.get("paired_at"),
                    "last_seen": sess.last_seen,
                    "state": dict(sess.state),
                    "tabs": tabs_by_id.get(bid, []),
                })
            else:
                last_ip = str(entry.get("last_ip") or "")
                out.append({
                    "id": bid,
                    "name": entry.get("name") or "Chrome",
                    "connected": False,
                    "where": "local" if last_ip and is_local_ip(last_ip) else ("remote" if last_ip else "unknown"),
                    "ip": last_ip,
                    "hub_ip": "",
                    "ua": entry.get("ua") or "",
                    "platform": "",
                    "version": "",
                    "paired_at": entry.get("paired_at"),
                    "last_seen": entry.get("last_seen"),
                    "state": {},
                    "tabs": [],
                })
        return out

    def _has_local_paired(self, paired_copy: Dict[str, Dict[str, Any]]) -> bool:
        for b in paired_copy.values():
            last_ip = str(b.get("last_ip") or "")
            if last_ip and is_local_ip(last_ip):
                return True
        return False

    def _lan_pair_hint(self) -> str:
        if self.lan:
            addrs = lan_ipv4_addresses()
            if addrs:
                shown = ", ".join(f"{ip}:{self.port}" for ip in addrs[:3])
                return f"run `browser.py pair` (hub: {shown})"
        return f"run `browser.py lan on` and `browser.py pair` (hub port {self.port})"

    def _no_browser_hint(self, paired_copy: Dict[str, Dict[str, Any]], selector: Optional[str] = None) -> str:
        low = (selector or "").strip().lower()
        if low == "remote":
            return f"No remote browser connected. To pair a LAN device, {self._lan_pair_hint()}."
        local_paired = self._has_local_paired(paired_copy)
        prefix = "No local browser connected." if low == "local" else "No connected browsers."
        if local_paired:
            msg = f"{prefix} Open Chrome (the extension reconnects automatically in ~30 s)."
        else:
            try:
                ext_path, _, _ = ensure_permanent_extension()
            except Exception:
                ext_path = PERM_EXT_DIR
            msg = (
                f"{prefix} Install the Chrome extension: "
                f"chrome://extensions → Developer mode → Load unpacked → {ext_path} "
                "(auto-pairs on this computer)."
            )
        if low != "local":
            msg += f" For a LAN device, {self._lan_pair_hint()}."
        return msg

    def _describe_connected(self, sessions: List[BrowserSession]) -> str:
        if not sessions:
            with self.lock:
                paired_copy = dict(self.paired)
            return self._no_browser_hint(paired_copy)
        lines = ["Connected browsers:"]
        for s in sorted(sessions, key=lambda x: x.id):
            lines.append(f'  {s.id}  {s.where}  "{s.name}"  {s.ip}')
        lines.append('Specify one with --browser <id|name|local|remote> (e.g. --browser b1).')
        return "\n".join(lines)

    def wait_for_local_browser(self, budget: float) -> bool:
        """Right after the hub starts (Antigravity's sidecar, `ensure` at a CLI session's start, an update), a Chrome
        paired on this computer connects within ~30 s: its extension retries on an alarm. A call that comes first
        waits for it (at most `budget` s, and only within RECONNECT_GRACE of the start) instead of answering «no
        browser» to an agent that then gives up. True when some browser is connected."""
        deadline = time.time() + max(0.0, min(budget, self.started + RECONNECT_GRACE - time.time()))
        with self.lock:
            if self.sessions:
                return True
            paired_copy = dict(self.paired)
        # the time first: past the grace the answer is at once; then whether a browser was paired here — once, and
        # outside the lock: it may look up this computer's addresses (slow on some machines)
        if time.time() >= deadline or not self._has_local_paired(paired_copy):
            return False
        while time.time() < deadline:
            time.sleep(0.25)
            with self.lock:
                if self.sessions:
                    return True
        return False

    def resolve_browser(self, selector: Optional[str]) -> Tuple[Optional[BrowserSession], Optional[str], Optional[str]]:
        """Select a connected browser per spec. Returns (session, error_code, error_message)."""
        with self.lock:
            connected = list(self.sessions.values())
            paired_copy = dict(self.paired)

        if not connected:
            return None, "no_browser", self._no_browser_hint(paired_copy, selector)

        sel = (selector or "").strip()
        if not sel:
            if len(connected) == 1:
                return connected[0], None, None
            default_sel = hub_settings().get("default")
            if isinstance(default_sel, str) and default_sel.strip():
                sess, _, _ = self.resolve_browser(default_sel.strip())
                if sess is not None:
                    return sess, None, None
            locals_ = [s for s in connected if s.where == "local"]
            if len(locals_) == 1:
                return locals_[0], None, None
            return None, "ambiguous_browser", "Multiple browsers connected.\n" + self._describe_connected(connected)

        low = sel.lower()
        # 1. Exact id match
        for s in connected:
            if s.id.lower() == low:
                return s, None, None
        # 2. "local" or "remote"
        if low in ("local", "remote"):
            matches = [s for s in connected if s.where == low]
            if len(matches) == 1:
                return matches[0], None, None
            if not matches:
                return None, "no_browser", self._no_browser_hint(paired_copy, low) + "\n" + self._describe_connected(connected)
            return None, "ambiguous_browser", f"Multiple {low} browsers connected.\n" + self._describe_connected(matches)
        # 3. Case-insensitive substring on name
        matches = [s for s in connected if low in s.name.lower()]
        if len(matches) == 1:
            return matches[0], None, None
        if len(matches) > 1:
            return None, "ambiguous_browser", f"Multiple browsers match {sel!r}.\n" + self._describe_connected(matches)

        # Check if it's paired but offline
        for b in paired_copy.values():
            if b["id"].lower() == low or low in str(b.get("name") or "").lower():
                return None, "no_browser", f'Browser {b["id"]} ("{b["name"]}") is paired but not currently connected.'

        return None, "no_browser", f"No connected browser matching {sel!r}.\n" + self._describe_connected(connected)

    def api_call(self, body: Dict[str, Any]) -> Dict[str, Any]:
        selector = body.get("browser")
        op = str(body.get("op") or "").strip()
        args = body.get("args")
        if not isinstance(args, dict):
            args = {}
        else:
            args = dict(args)
        try:
            timeout = float(body.get("timeout") or DEFAULT_CALL_TIMEOUT)
        except (TypeError, ValueError):
            timeout = DEFAULT_CALL_TIMEOUT
        if not op:
            return {"ok": False, "code": "failed", "error": "Missing op"}
        owner, parent = clean_owner(body.get("owner")), clean_owner(body.get("parent"))

        if str(selector or "").strip().lower() != "remote":
            self.wait_for_local_browser(timeout - 5.0)
        sess, err_code, err_msg = self.resolve_browser(selector if isinstance(selector, str) else None)
        if sess is None:
            return {"ok": False, "code": err_code or "no_browser", "error": err_msg or "No browser"}

        browser_info = {"id": sess.id, "name": sess.name, "where": sess.where, "ip": sess.ip}
        note: Optional[str] = None

        # Rewrite localhost for remote browsers on `open`
        if op == "open" and sess.where == "remote" and isinstance(args.get("url"), str):
            force = bool(args.pop("force", False))
            if hub_settings().get("rewriteLocalhost", True):
                rewritten, rw_note, port = _rewrite_localhost_url(args["url"], sess.hub_ip)
                if rewritten is not None and port is not None:
                    if not force and not _tcp_reachable(sess.hub_ip, port):
                        return {
                            "ok": False,
                            "code": "localhost_only",
                            "browser": browser_info,
                            "error": (
                                f"Cannot reach {sess.hub_ip}:{port} (from {args['url']}): the dev server listens on "
                                f"localhost only — start it on 0.0.0.0 (vite --host, next dev -H 0.0.0.0, "
                                f"python -m http.server --bind 0.0.0.0, …) or pass --force to navigate anyway."
                            ),
                        }
                    args["url"] = rewritten
                    note = rw_note
        elif op == "open":
            args.pop("force", None)

        res = sess.call(op, args, timeout=timeout, owner=owner, parent=parent)
        out: Dict[str, Any] = {
            "ok": bool(res.get("ok")),
            "browser": browser_info,
        }
        if note:
            out["note"] = note
        if res.get("ok"):
            out["data"] = res.get("data") if isinstance(res.get("data"), dict) else {}
        else:
            out["code"] = str(res.get("code") or "failed")
            out["error"] = str(res.get("error") or "Operation failed")
        return out

    def handle_chat(self, sess: BrowserSession, msg: Dict[str, Any]) -> None:
        """Handle a WebSocket `chat` message from one browser session and reply only to that session."""
        def _safe_send(payload: Dict[str, Any]) -> None:
            try:
                sess.ws.send_json(payload)
            except (OSError, EOFError):
                pass

        if not hub_settings().get("chat", True):
            _safe_send({
                "type": "chat_event",
                "thread": msg.get("thread"),
                "event": "error",
                "message": (
                    "Browser chat is disabled (browserHub.chat is false). "
                    "Turn it on with: memory.py config browser-chat on "
                    "(or set browserHub.chat to true in ~/.gemini/antigravity-plus/settings.json)."
                ),
            })
            return

        op = str(msg.get("op") or "").strip().lower()
        if op == "meta":
            threading.Thread(target=lambda: _safe_send(self.chat.meta()), daemon=True).start()
            return
        if op == "list":
            _safe_send(self.chat.list_threads())
            return
        if op == "sites":
            threading.Thread(target=lambda: _safe_send(self.chat.list_sites()), daemon=True).start()
            return
        if op == "clear_site":
            site_arg = str(msg.get("site") or "")
            threading.Thread(
                target=lambda: self.chat.clear_site(site_arg, _safe_send),
                daemon=True,
            ).start()
            return
        if op == "clear_sites":
            threading.Thread(
                target=lambda: self.chat.clear_sites(_safe_send),
                daemon=True,
            ).start()
            return
        if op == "history":
            _safe_send(self.chat.history(str(msg.get("thread") or "")))
            return
        if op == "cancel":
            threading.Thread(
                target=lambda: self.chat.cancel(str(msg.get("thread") or ""), _safe_send),
                daemon=True,
            ).start()
            return
        if op == "send":
            browser_info = {"id": sess.id, "name": sess.name, "where": sess.where, "ip": sess.ip}

            def _take_screenshot(tab_id: Optional[int]) -> str:
                args: Dict[str, Any] = {"tabId": tab_id} if tab_id is not None else {}
                res = sess.call("screenshot", args, timeout=15.0)
                if res.get("ok") and isinstance(res.get("data"), dict):
                    b64 = res["data"].get("data") or ""
                    if b64:
                        return _save_screenshot(b64, sess.id, res["data"].get("tabId") or tab_id)
                return ""

            self.chat.send(msg, browser_info, _safe_send, take_screenshot=_take_screenshot)
            return

        _safe_send({
            "type": "chat_event",
            "thread": msg.get("thread"),
            "event": "error",
            "message": f"Unknown chat op: {op!r}",
        })


# --------------------------------------------------------------------------- HTTP + WS handler


def _version_tuple(v: str) -> Tuple[int, ...]:
    return tuple(int(x) for x in re.findall(r"\d+", str(v or "")))


def _extension_version(folder: str) -> str:
    manifest_path = os.path.join(folder, "manifest.json")
    try:
        with open(manifest_path, encoding="utf-8") as f:
            data = json.load(f)
        return str(data.get("version") or "") if isinstance(data, dict) else ""
    except (OSError, ValueError):
        return ""


def extension_dir() -> str:
    """Permanent extension folder when populated, else the plugin's copy."""
    if os.path.isfile(os.path.join(PERM_EXT_DIR, "manifest.json")):
        return PERM_EXT_DIR
    return EXT_DIR


def _sync_extension_dir(src: str, dest: str) -> int:
    """Mirror `src` into `dest` in place without ever removing, renaming or recreating `dest`. manifest.json goes
    last: its new version tells the extension to reload itself, and by then every other file is in place."""
    changed = 0
    os.makedirs(dest, exist_ok=True)
    pairs: List[Tuple[str, str]] = []
    for dp, dns, fns in os.walk(src):
        dns[:] = [d for d in dns if d not in EXT_SKIP]
        target = os.path.join(dest, os.path.relpath(dp, src))
        os.makedirs(target, exist_ok=True)
        for fn in fns:
            if fn in EXT_SKIP or fn.endswith((".pyc", ".pyo")):
                continue
            pairs.append((os.path.join(dp, fn), os.path.join(target, fn)))
    pairs.sort(key=lambda p: os.path.basename(p[1]) == "manifest.json")  # stable: only the manifest moves to the end
    for s, d in pairs:
        if not os.path.exists(d) or not filecmp.cmp(s, d, shallow=False):
            shutil.copy2(s, d)
            changed += 1
    for dp, dns, fns in os.walk(dest, topdown=False):
        rel = os.path.relpath(dp, dest)
        source_dir = os.path.join(src, rel)
        for fn in fns:
            if fn in EXT_SKIP or fn.endswith((".pyc", ".pyo")) or not os.path.exists(os.path.join(source_dir, fn)):
                os.remove(os.path.join(dp, fn))
                changed += 1
        if dp != dest and (os.path.basename(dp) in EXT_SKIP or not os.path.isdir(source_dir)) and not os.listdir(dp):
            os.rmdir(dp)
    return changed


def ensure_permanent_extension() -> Tuple[str, str, bool]:
    """Sync the permanent extension folder from the plugin's copy if missing or older. Returns (path, version, synced)."""
    synced = False
    if os.path.isdir(EXT_DIR):
        perm_manifest = os.path.join(PERM_EXT_DIR, "manifest.json")
        plugin_ver = _extension_version(EXT_DIR)
        perm_ver = _extension_version(PERM_EXT_DIR)
        if not os.path.isfile(perm_manifest) or _version_tuple(perm_ver) < _version_tuple(plugin_ver):
            _sync_extension_dir(EXT_DIR, PERM_EXT_DIR)
            synced = True
    target = extension_dir()
    return target, _extension_version(target), synced


def _build_extension_zip() -> Optional[bytes]:
    src = extension_dir()
    if not os.path.isdir(src):
        return None
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for root, dirs, files in os.walk(src):
            dirs[:] = sorted(d for d in dirs if d not in ("__pycache__", ".git", ".DS_Store"))
            for fname in sorted(files):
                if fname == ".DS_Store":
                    continue
                full = os.path.join(root, fname)
                rel = os.path.relpath(full, src).replace("\\", "/")
                zf.write(full, arcname=f"antigravity-browser-extension/{rel}")
    return buf.getvalue()


def _install_page_html(hub_name: str) -> bytes:
    safe_name = html.escape(hub_name)
    safe_ext = html.escape(extension_dir())
    body = f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>{safe_name} — Antigravity Browser Extension</title>
<style>
  body {{ font-family: system-ui, -apple-system, sans-serif; max-width: 620px; margin: 40px auto; padding: 0 20px; line-height: 1.5; color: #1f2328; }}
  h1 {{ font-size: 1.4rem; }}
  ol {{ padding-left: 1.3rem; }}
  li {{ margin: 0.5rem 0; }}
  .actions {{ display: flex; gap: 10px; flex-wrap: wrap; }}
  a.btn {{ display: inline-block; padding: 10px 16px; background: #0969da; color: #fff; text-decoration: none; border-radius: 6px; font-weight: 600; }}
  a.btn.secondary {{ background: #24292f; }}
  code {{ background: #f6f8fa; padding: 2px 6px; border-radius: 4px; }}
</style>
</head>
<body>
<h1>Antigravity Browser Hub: {safe_name}</h1>
<p class="actions">
  <a class="btn" href="/agp-connect">Connect this browser</a>
  <a class="btn secondary" href="/extension.zip">Download Chrome Extension (.zip)</a>
</p>
<p><strong>On this computer:</strong> load unpacked from <code>{safe_ext}</code> (plugin updates refresh it in place, and the extension reloads itself into the new version when idle).</p>
<ol>
  <li>On another device: download and unzip <code>extension.zip</code>. On this computer: use <code>{safe_ext}</code>.</li>
  <li>Open <code>chrome://extensions</code> in Chrome and turn on <strong>Developer mode</strong>.</li>
  <li>Click <strong>Load unpacked</strong> and select that folder.</li>
  <li>Click <strong>Connect this browser</strong> above (or open the extension settings), enter the 6-digit pairing code shown on the hub computer, and click <strong>Pair</strong>.</li>
</ol>
</body>
</html>
"""
    return body.encode("utf-8")


def _connect_page_html(hub_name: str, hub_id: str, hub_address: str) -> bytes:
    safe_name = html.escape(hub_name, quote=True)
    safe_id = html.escape(hub_id, quote=True)
    safe_addr = html.escape(hub_address, quote=True)
    body = f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="agp-hub-address" content="{safe_addr}">
<meta name="agp-hub-name" content="{safe_name}">
<meta name="agp-hub-id" content="{safe_id}">
<title>Connect to {safe_name} — Antigravity Plus</title>
<style>
  body {{ font-family: system-ui, -apple-system, sans-serif; max-width: 560px; margin: 40px auto; padding: 0 20px; line-height: 1.5; color: #1f2328; }}
  h1 {{ font-size: 1.35rem; }}
  code {{ background: #f6f8fa; padding: 2px 6px; border-radius: 4px; }}
  a.btn {{ display: inline-block; padding: 10px 16px; background: #0969da; color: #fff; text-decoration: none; border-radius: 6px; font-weight: 600; }}
</style>
</head>
<body data-agp-hub-address="{safe_addr}" data-agp-hub-name="{safe_name}" data-agp-hub-id="{safe_id}">
<h1>Connect to Antigravity Hub: {safe_name}</h1>
<p>Hub address: <code id="agp-hub-address">{safe_addr}</code></p>
<p>If the Antigravity Plus Chrome extension is installed, it will open its Settings page with this address filled in — just enter the 6-digit pairing code.</p>
<p>Don't have the extension yet? <a class="btn" href="/extension.zip">Download Extension (.zip)</a> or see <a href="/">setup instructions</a>.</p>
</body>
</html>
"""
    return body.encode("utf-8")


class HubHTTPServer(http.server.ThreadingHTTPServer):
    allow_reuse_address = not WINDOWS
    daemon_threads = True

    def __init__(self, server_address: Tuple[str, int], hub: BrowserHub) -> None:
        self.hub = hub
        super().__init__(server_address, HubRequestHandler)

    def server_bind(self) -> None:
        """http.server's own server_bind asks DNS for the bind address's full name (socket.getfqdn) only to keep it in
        server_name, which nothing here reads — and on a Mac with a slow resolver (GitHub's macOS runners) that held
        the detached hub's start for over 10 s."""
        socketserver.TCPServer.server_bind(self)
        host, port = self.server_address[:2]
        self.server_name, self.server_port = str(host), port


class HubRequestHandler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, format: str, *args: Any) -> None:
        _log(f"{self.address_string()} {format % args}")

    @property
    def hub(self) -> BrowserHub:
        return self.server.hub  # type: ignore[attr-defined]

    def _peer_ip(self) -> str:
        real = normalize_ip(self.client_address[0])
        if os.environ.get("AGP_BROWSER_TEST_SEAM") == "1" and is_loopback_ip(real):
            hdr = self.headers.get("X-AGP-Test-Peer-IP")
            if hdr:
                return normalize_ip(hdr)
            env_ip = os.environ.get("AGP_BROWSER_TEST_PEER_IP")
            if env_ip:
                return normalize_ip(env_ip)
        return real

    def _hub_ip(self) -> str:
        real = normalize_ip(self.client_address[0])
        if os.environ.get("AGP_BROWSER_TEST_SEAM") == "1" and is_loopback_ip(real):
            hdr = self.headers.get("X-AGP-Test-Hub-IP")
            if hdr:
                return normalize_ip(hdr)
        try:
            return normalize_ip(self.connection.getsockname()[0])
        except OSError:
            return "127.0.0.1"

    def _send_bytes(
        self,
        status: int,
        content_type: str,
        data: bytes,
        extra_headers: Optional[Dict[str, str]] = None,
    ) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        for k, v in (extra_headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    def _send_json(
        self,
        status: int,
        obj: Any,
        extra_headers: Optional[Dict[str, str]] = None,
    ) -> None:
        raw = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self._send_bytes(status, "application/json; charset=utf-8", raw, extra_headers=extra_headers)

    def _read_json_body(self) -> Optional[Dict[str, Any]]:
        try:
            length = int(self.headers.get("Content-Length") or "0")
        except ValueError:
            return None
        if length < 0 or length > 4 * 1024 * 1024:
            return None
        raw = self.rfile.read(length) if length else b"{}"
        try:
            obj = json.loads(raw.decode("utf-8", errors="replace"))
        except ValueError:
            return None
        return obj if isinstance(obj, dict) else None

    def _check_api_auth(self) -> bool:
        peer = self._peer_ip()
        if not is_loopback_ip(peer):
            self._send_json(403, {"error": "forbidden", "message": "API is loopback-only"})
            return False
        tok = self.headers.get("X-AGP-Token") or ""
        if not tok or not hmac.compare_digest(tok, self.hub.api_token):
            self._send_json(401, {"error": "unauthorized", "message": "Invalid or missing X-AGP-Token"})
            return False
        return True

    def do_OPTIONS(self) -> None:
        path = urllib.parse.urlsplit(self.path).path
        if path in ("/discover", "/pair"):
            self.send_response(204)
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Content-Type")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        self._send_json(404, {"error": "not_found"})

    def do_GET(self) -> None:
        path = urllib.parse.urlsplit(self.path).path
        if path == "/":
            self._send_bytes(200, "text/html; charset=utf-8", _install_page_html(self.hub.name))
            return
        if path == "/discover":
            self._send_json(
                200,
                {
                    "agp_hub": 1,
                    "hub": {
                        "id": self.hub.hub_id,
                        "name": self.hub.name,
                        "version": _plugin_version(),
                    },
                    "lan": self.hub.lan,
                    "port": self.hub.port,
                    # the extension folder's version, read now: a paired extension reloads itself to it when idle
                    "extension_version": _extension_version(extension_dir()),
                },
                extra_headers={"Access-Control-Allow-Origin": "*"},
            )
            return
        if path == "/connect":
            self.send_response(302)
            self.send_header("Location", "/agp-connect")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        if path == "/agp-connect":
            addr = (self.headers.get("Host") or "").strip() or f"{self._hub_ip()}:{self.hub.port}"
            self._send_bytes(
                200,
                "text/html; charset=utf-8",
                _connect_page_html(self.hub.name, self.hub.hub_id, addr),
            )
            return
        if path == "/extension.zip":
            blob = _build_extension_zip()
            if blob is None:
                self._send_bytes(404, "text/plain; charset=utf-8",
                                 f"Extension folder not found: {extension_dir()}\n".encode("utf-8"))
                return
            self.send_response(200)
            self.send_header("Content-Type", "application/zip")
            self.send_header("Content-Disposition", 'attachment; filename="antigravity-browser-extension.zip"')
            self.send_header("Content-Length", str(len(blob)))
            self.end_headers()
            self.wfile.write(blob)
            return
        if path == "/ext":
            self._handle_ws_upgrade()
            return
        if path == "/api/status":
            if not self._check_api_auth():
                return
            with self.hub.lock:
                connected = len(self.hub.sessions)
                paired = len(self.hub.paired)
            self._send_json(200, {
                "pid": os.getpid(),
                "port": self.hub.port,
                "bind": self.hub.bind,
                "lan": self.hub.lan,
                "started": self.hub.started,
                "hub_id": self.hub.hub_id,
                "name": self.hub.name,
                "connected": connected,
                "paired": paired,
                "version": _plugin_version(),  # the code this hub runs: an installer restarts an older one
                "extension_version": _extension_version(extension_dir()),
            })
            return
        if path == "/api/browsers":
            if not self._check_api_auth():
                return
            self.hub.wait_for_local_browser(25.0)  # just started: the paired Chrome may be a few seconds away
            self._send_json(200, {"browsers": self.hub.list_browsers()})
            return
        if path == "/api/antigravity":
            if not self._check_api_auth():
                return
            self._send_json(200, {"antigravity": self.hub.refresh_antigravity()})
            return
        self._send_json(404, {"error": "not_found"})

    def do_POST(self) -> None:
        path = urllib.parse.urlsplit(self.path).path
        if path == "/pair":
            body = self._read_json_body()
            if body is None:
                self._send_json(400, {"error": "bad_json", "message": "Expected JSON object"})
                return
            origin = (self.headers.get("Origin") or "").strip()
            status, resp = self.hub.redeem_pair(self._peer_ip(), body, origin=origin)
            self._send_json(status, resp)
            return
        if path == "/api/pair-code":
            if not self._check_api_auth():
                return
            code, ttl = self.hub.create_pair_code()
            self._send_json(200, {
                "code": code,
                "expires_in": int(ttl),
                "port": self.hub.port,
                "bind": self.hub.bind,
                "lan": self.hub.lan,
                "hub_name": self.hub.name,
                "addresses": lan_ipv4_addresses() if self.hub.lan else [],
            })
            return
        if path == "/api/call":
            if not self._check_api_auth():
                return
            body = self._read_json_body()
            if body is None:
                self._send_json(400, {"ok": False, "code": "failed", "error": "Expected JSON object"})
                return
            self._send_json(200, self.hub.api_call(body))
            return
        if path == "/api/forget":
            if not self._check_api_auth():
                return
            body = self._read_json_body()
            if body is None:
                self._send_json(400, {"ok": False, "error": "Expected JSON object"})
                return
            self._send_json(200, self.hub.forget_browser(str(body.get("browser") or "")))
            return
        if path == "/api/stop":
            if not self._check_api_auth():
                return
            self._send_json(200, {"ok": True})
            threading.Thread(target=self.server.shutdown, daemon=True).start()
            return
        self._send_json(404, {"error": "not_found"})

    def _handle_ws_upgrade(self) -> None:
        origin = (self.headers.get("Origin") or "").strip()
        if not origin.startswith("chrome-extension://"):
            self._send_json(403, {
                "type": "error",
                "code": "bad_origin",
                "message": "Origin must start with chrome-extension://",
            })
            return
        upgrade = (self.headers.get("Upgrade") or "").lower()
        key = (self.headers.get("Sec-WebSocket-Key") or "").strip()
        if upgrade != "websocket" or not key:
            self._send_json(400, {"type": "error", "code": "bad_hello", "message": "Expected WebSocket upgrade"})
            return

        accept = base64.b64encode(hashlib.sha1((key + WS_GUID).encode("ascii")).digest()).decode("ascii")
        resp = (
            "HTTP/1.1 101 Switching Protocols\r\n"
            "Upgrade: websocket\r\n"
            "Connection: Upgrade\r\n"
            f"Sec-WebSocket-Accept: {accept}\r\n"
            "\r\n"
        ).encode("ascii")
        self.connection.sendall(resp)
        self.close_connection = True

        peer_ip = self._peer_ip()
        hub_ip = self._hub_ip()
        ws = WebSocketConn(self.connection, self.rfile)
        sess: Optional[BrowserSession] = None
        try:
            self.connection.settimeout(HELLO_TIMEOUT)
            first = ws.recv_text()
            if first is None:
                return
            try:
                hello = json.loads(first)
            except ValueError:
                ws.send_json({"type": "error", "code": "bad_hello", "message": "Invalid JSON in hello"})
                ws.send_close(1002, "bad_hello")
                return

            sess, err = self.hub.authenticate_ws(hello, peer_ip, hub_ip, ws)
            if err is not None or sess is None:
                ws.send_json(err or {"type": "error", "code": "unpaired", "message": "Unauthorized"})
                ws.send_close(1008, str((err or {}).get("code") or "unpaired"))
                return

            ws.send_json({
                "type": "welcome",
                "hub": {"id": self.hub.hub_id, "name": self.hub.name, "host": hub_ip},
                "you": {"id": sess.id, "where": sess.where, "ip": peer_ip},
                "settings": {},
                "antigravity": self.hub.get_antigravity(),
                "extension_version": _extension_version(extension_dir()),
            })
            self.connection.settimeout(None)

            while True:
                text = ws.recv_text()
                if text is None:
                    break
                sess.last_seen = time.time()
                try:
                    msg = json.loads(text)
                except ValueError:
                    continue
                if not isinstance(msg, dict):
                    continue
                mtype = msg.get("type")
                if mtype == "ping":
                    ws.send_json({"type": "pong"})
                elif mtype == "state":
                    self.hub.update_state(sess, msg)
                elif mtype == "result":
                    cmd_id = msg.get("id")
                    if isinstance(cmd_id, int):
                        sess.resolve(cmd_id, msg)
                elif mtype == "chat":
                    self.hub.handle_chat(sess, msg)
        except (OSError, WebSocketError) as e:
            _log(f"ws error ({peer_ip}): {e}")
        finally:
            if sess is not None:
                self.hub.unregister_session(sess)
            ws.close()


# --------------------------------------------------------------------------- Hub runner & client API


def _watch_start(after: float = 5.0) -> Any:
    """If the hub isn't serving `after` seconds from now, every thread's stack goes to hub.log: where a start hangs
    (a detached hub has no stderr). Returns the open log for _start_done(), or None."""
    try:
        os.makedirs(BROWSER_DIR, exist_ok=True)
        fh = open(HUB_LOG, "ab", buffering=0)
        faulthandler.dump_traceback_later(after, file=fh)
        return fh
    except (OSError, ValueError, RuntimeError):
        return None


def _start_done(fh: Any) -> None:
    try:
        faulthandler.cancel_dump_traceback_later()
        if fh is not None:
            fh.close()
    except (OSError, ValueError):
        pass


def run_hub_foreground(port: Optional[int] = None, lan: Optional[bool] = None, standby: bool = False) -> int:
    """Serve the hub until stopped. Another hub on the port: exit — or, with `standby` (Antigravity Desktop's sidecar,
    whose restart policy is «always»), wait and take over when it's gone. Exiting there made Antigravity start the
    sidecar again and again while a hub from `ensure` (or a user's own watchdog) served the port; and a hub that dies
    is replaced within seconds instead of after Antigravity's restart delay. A plugin update meanwhile: exit, so
    Antigravity starts the sidecar on the new code instead of this one taking over with the old."""
    _log(f"hub starting pid={os.getpid()}" + (" (standby)" if standby else ""))
    watch = _watch_start()
    os.makedirs(BROWSER_DIR, exist_ok=True)
    version = _plugin_version()
    waiting = False
    serving, asked = 0, 0.0  # standby: the pid of the hub that serves the port, when it last answered /api/status
    while True:
        if waiting and _installed_version() not in ("", version):
            _log(f"hub standby pid={os.getpid()}: the plugin was updated ({version} → {_installed_version()}); "
                 "exiting so Antigravity starts the new code")
            return 0
        if waiting and serving and time.time() - asked < STANDBY_RECHECK:
            info = read_hub_info() or {}
            if info.get("pid") == serving and compat._alive(serving):
                # the same hub still runs: no HTTP call — each one was a line in hub.log every 2 s, for as long as
                # Desktop stays open next to a hub from `ensure`
                time.sleep(STANDBY_POLL)
                continue
        cfg = hub_settings()  # read again after a wait: `lan on|off` may have changed it meanwhile
        use_lan = cfg["lan"] if lan is None else lan
        use_port = cfg["port"] if port is None else port
        bind = "0.0.0.0" if use_lan else "127.0.0.1"
        busy = ""
        if use_port != 0:
            existing = hub_status_live(timeout=1.0)
            if existing is not None and existing.get("port") == use_port:
                busy = f"Browser hub already running (pid {existing.get('pid')}) on port {use_port}"
                pid = existing.get("pid")
                serving, asked = (pid if isinstance(pid, int) and pid > 0 else 0), time.time()
        srv = None
        if not busy:
            if watch is None:  # back from a standby wait: a hang from here on is a start that hangs
                watch = _watch_start()
            hub = BrowserHub(bind=bind, port=use_port, lan=use_lan)
            try:
                srv = HubHTTPServer((bind, use_port), hub)
            except OSError as e:
                if not (e.errno in (errno.EADDRINUSE, getattr(errno, "WSAEADDRINUSE", 10048))
                        or getattr(e, "winerror", 0) in (10048, 10013)):
                    raise
                busy = f"Port {use_port} is already in use (another hub may be running)"
                _log(f"hub run: port {bind}:{use_port} already in use ({e})")
        if srv is not None:
            break
        if not standby:
            print(f"{busy}; exiting.")
            _log(f"hub run skipped: {busy}; exiting.")
            return 0
        if watch is not None:  # waiting isn't a start that hangs: no stacks in hub.log
            _start_done(watch)
            watch = None
        if not waiting:
            waiting = True
            _log(f"hub standby pid={os.getpid()}: {busy}; taking over when it's gone")
            continue  # the update check above, then the wait
        time.sleep(STANDBY_POLL)
    hub.port = int(srv.server_address[1])
    hub.server = srv
    hub.write_hub_json()
    hub.start_monitor()
    _log(f"hub started pid={os.getpid()} bind={bind}:{hub.port} lan={use_lan}")
    _start_done(watch)

    def _handle_sig(_signum: int, _frame: Any) -> None:
        threading.Thread(target=srv.shutdown, daemon=True).start()

    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            signal.signal(sig, _handle_sig)
        except (OSError, ValueError):
            pass

    try:
        srv.serve_forever(poll_interval=0.2)
    finally:
        hub.stop_monitor()
        with hub.lock:
            sessions = list(hub.sessions.values())
        for s in sessions:
            s.fail_all("Hub shutting down")
            s.ws.close()
        srv.server_close()
        hub.remove_hub_json()
        _log(f"hub stopped pid={os.getpid()}")
    return 0


def _api_opener() -> urllib.request.OpenerDirector:
    return urllib.request.build_opener(urllib.request.ProxyHandler({}))


def read_hub_info() -> Optional[Dict[str, Any]]:
    data = _read_json(HUB_JSON)
    if not isinstance(data, dict):
        return None
    if not isinstance(data.get("port"), int) or not isinstance(data.get("api_token"), str):
        return None
    return data


def api_request(
    method: str,
    path: str,
    body: Optional[Dict[str, Any]] = None,
    timeout: float = 10.0,
    info: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    info = info or read_hub_info()
    if info is None:
        raise ConnectionError("Hub is not running")
    url = f"http://127.0.0.1:{info['port']}{path}"
    data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
    headers = {"X-AGP-Token": info["api_token"]}
    if data is not None:
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with _api_opener().open(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            return json.loads(raw) if raw else {}
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", errors="replace")
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, dict):
                return parsed
        except ValueError:
            pass
        raise ConnectionError(f"HTTP {e.code}: {raw.strip()}") from e
    except (urllib.error.URLError, OSError) as e:
        raise ConnectionError(str(e)) from e


def hub_status_live(timeout: float = 1.5) -> Optional[Dict[str, Any]]:
    info = read_hub_info()
    if info is None:
        return None
    pid = info.get("pid")
    if isinstance(pid, int) and not compat._alive(pid):
        return None
    try:
        return api_request("GET", "/api/status", timeout=timeout, info=info)
    except Exception:
        return None


def spawn_hub(port: Optional[int] = None, lan: Optional[bool] = None) -> subprocess.Popen:
    os.makedirs(BROWSER_DIR, exist_ok=True)
    cmd = [sys.executable, os.path.abspath(__file__), "hub", "run"]
    if port is not None:
        cmd.extend(["--port", str(port)])
    if lan is True:
        cmd.append("--lan")
    elif lan is False:
        cmd.append("--no-lan")
    kw: Dict[str, Any] = {
        "cwd": BROWSER_DIR,
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
        "close_fds": True,
    }
    if WINDOWS:
        # a hidden console of its own (not DETACHED_PROCESS, which makes Windows ignore CREATE_NO_WINDOW): the
        # PowerShell, netstat and git it starts inherit it instead of each opening a window
        kw["creationflags"] = 0x00000200 | 0x08000000  # CREATE_NEW_PROCESS_GROUP | CREATE_NO_WINDOW
    else:
        kw["start_new_session"] = True
    return subprocess.Popen(cmd, **kw)


def _log_tail(offset: int, lines: int = 40) -> str:
    """The last `lines` lines hub.log got after `offset`, as text to append to an error ("" when none)."""
    try:
        with open(HUB_LOG, "rb") as f:
            f.seek(offset)
            got = f.read().decode("utf-8", errors="replace").strip().splitlines()
    except OSError:
        return ""
    return ("\n" + "\n".join(got[-lines:])) if got else ""


def ensure_hub(port: Optional[int] = None, lan: Optional[bool] = None) -> Dict[str, Any]:
    """Ensure the background hub is running; return its live /api/status dict."""
    os.makedirs(BROWSER_DIR, exist_ok=True)
    with open(HUB_LOCK, "w", encoding="utf-8") as lock_fh:
        compat.lock(lock_fh)
        try:
            st = hub_status_live()
            if st is not None:
                return st
            # Clean stale hub.json if dead
            if os.path.exists(HUB_JSON):
                try:
                    os.remove(HUB_JSON)
                except OSError:
                    pass
            try:
                log_from = os.path.getsize(HUB_LOG)
            except OSError:
                log_from = 0
            proc = spawn_hub(port=port, lan=lan)
            deadline = time.time() + 10.0
            while time.time() < deadline:
                st = hub_status_live(timeout=0.5)
                if st is not None:
                    return st
                if proc.poll() is not None:
                    break
                time.sleep(0.05)
            why = f"it exited with code {proc.returncode}" if proc.poll() is not None else "no answer in 10 s"
            raise RuntimeError(f"Browser hub failed to start: {why} (log: {HUB_LOG})" + _log_tail(log_from))
        finally:
            compat.unlock(lock_fh)


def stop_hub() -> bool:
    """Stop the running hub if any. Returns True if a hub was stopped."""
    os.makedirs(BROWSER_DIR, exist_ok=True)
    with open(HUB_LOCK, "w", encoding="utf-8") as lock_fh:
        compat.lock(lock_fh)
        try:
            info = read_hub_info()
            if info is None:
                return False
            pid = info.get("pid") if isinstance(info.get("pid"), int) else 0
            was_alive = False
            try:
                api_request("POST", "/api/stop", {}, timeout=2.0, info=info)
                was_alive = True
            except Exception:
                pass
            if was_alive:
                deadline = time.time() + 5.0
                while time.time() < deadline:
                    if hub_status_live(timeout=0.3) is None:
                        break
                    time.sleep(0.05)
            if pid > 0 and hub_status_live(timeout=0.3) is not None:
                compat.kill_tree(pid)
            elif pid > 0 and not WINDOWS and compat._alive(pid):
                compat.kill_tree(pid)
            try:
                os.remove(HUB_JSON)
            except OSError:
                pass
            return was_alive or bool(pid)
        finally:
            compat.unlock(lock_fh)


# --------------------------------------------------------------------------- CLI formatting


def _ago(ts: Optional[float]) -> str:
    if not ts:
        return "never"
    sec = max(0, int(time.time() - ts))
    if sec < 60:
        return f"{sec} s ago"
    if sec < 3600:
        return f"{sec // 60} m ago"
    if sec < 86400:
        return f"{sec // 3600} h ago"
    return f"{sec // 86400} d ago"


def _short_ua(ua: str, platform: str = "", version: str = "") -> str:
    browser = ""
    m = re.search(r"(Chrome|Edg|Brave|Chromium)/(\d+)", ua or "")
    if m:
        name = "Edge" if m.group(1) == "Edg" else m.group(1)
        browser = f"{name} {m.group(2)}"
    elif version:
        browser = f"Chrome {version}"
    os_name = platform
    if not os_name and ua:
        if "Macintosh" in ua or "Mac OS" in ua:
            os_name = "macOS"
        elif "Windows" in ua:
            os_name = "Windows"
        elif "Linux" in ua:
            os_name = "Linux"
    parts = [p for p in (browser, os_name) if p]
    return " · ".join(parts) if parts else "Chrome"


def _header_line(browser: Dict[str, Any], tab_id: Optional[int] = None,
                 url: str = "", title: str = "") -> str:
    bid = browser.get("id", "?")
    where = browser.get("where", "?")
    name = browser.get("name", "")
    ip = browser.get("ip", "")
    parts = [f'{bid} {where} "{name}" {ip}'.strip()]
    if tab_id is not None:
        parts.append(f"tab {tab_id}")
    if url:
        parts.append(url)
    if title:
        parts.append(f'"{title}"')
    return " · ".join(parts)


def _exit_code_for(code: str) -> int:
    if code in ("timeout", "page_busy"):
        return EXIT_TIMEOUT
    if code in USER_ERROR_CODES:
        return EXIT_USER
    return EXIT_ERR


def _save_screenshot(b64_data: str, bid: str, tab_id: Optional[int]) -> str:
    os.makedirs(SHOTS_DIR, exist_ok=True)
    ts = dt.datetime.now().strftime("%Y%m%d-%H%M%S-%f")[:19]
    tab_part = str(tab_id) if tab_id is not None else "tab"
    safe_bid = re.sub(r"[^A-Za-z0-9_-]", "_", bid or "b")
    path = os.path.join(SHOTS_DIR, f"{ts}-{safe_bid}-{tab_part}.jpg")
    raw = base64.b64decode(b64_data)
    with open(path, "wb") as f:
        f.write(raw)
    return path


# A run inside another process (run_json: the MCP server, several calls at once on its threads): this thread's output
# and the agent it runs for.
_LOCAL = threading.local()


def _emit_json(obj: Any) -> None:
    text = json.dumps(obj, ensure_ascii=False)
    sink = getattr(_LOCAL, "sink", None)
    if sink is not None:
        sink.append(text)
    else:
        print(text)


def run_json(argv: List[str], owner: str = "", parent: str = "") -> Tuple[int, str, str]:
    """`browser.py --json <argv>` inside the calling process — the MCP server runs every browser_* call this way, so an
    agent's browser action doesn't start a new Python (~0.1 s each, more on Windows). Thread-safe: the output and the
    caller (`owner`, `parent`, else this process's environment) are this thread's own. (exit code, JSON, error)."""
    _LOCAL.sink, _LOCAL.owner, _LOCAL.parent = [], clean_owner(owner), clean_owner(parent)
    err = ""
    try:
        code = main(["--json", *argv])
    except SystemExit as e:  # argparse refused the arguments (it told stderr why)
        code = e.code if isinstance(e.code, int) else EXIT_USER
        err = f"browser.py: bad arguments: {' '.join(argv)}"
    except Exception as e:  # a bug here must not take the caller down
        code, err = EXIT_ERR, f"browser.py failed: {e!r}"
    finally:
        out = "\n".join(_LOCAL.sink)
        _LOCAL.sink = None
        _LOCAL.owner = _LOCAL.parent = ""
    return int(code or 0), out, err


# --------------------------------------------------------------------------- CLI command handlers


def cmd_hub(args: argparse.Namespace) -> int:
    sub = args.hub_cmd
    if sub == "run":
        lan: Optional[bool] = True if args.lan else (False if args.no_lan else None)
        try:
            return run_hub_foreground(port=args.port, lan=lan, standby=bool(getattr(args, "standby", False)))
        except Exception:  # a detached hub's stderr goes nowhere: hub.log is the only place the reason can be read
            _log("hub crashed:\n" + traceback.format_exc().rstrip())
            raise
    if sub == "start":
        lan = True if args.lan else (False if args.no_lan else None)
        try:
            st = ensure_hub(port=args.port, lan=lan)
        except Exception as e:
            if args.json:
                _emit_json({"ok": False, "error": str(e)})
            else:
                print(f"Error: {e}", file=sys.stderr)
            return EXIT_ERR
        if args.json:
            _emit_json({"ok": True, **st})
        else:
            mode = "LAN" if st.get("lan") else "local"
            print(f"Hub running (pid {st['pid']}) on {st['bind']}:{st['port']} ({mode})")
        return EXIT_OK
    if sub == "stop":
        stopped = stop_hub()
        if args.json:
            _emit_json({"ok": True, "stopped": stopped})
        else:
            print("Hub stopped." if stopped else "Hub was not running.")
        return EXIT_OK
    if sub == "status":
        st = hub_status_live()
        if st is None:
            if args.json:
                _emit_json({"running": False})
            else:
                print("Hub is not running.")
            return EXIT_OK
        if args.json:
            _emit_json({"running": True, **st})
        else:
            mode = "LAN" if st.get("lan") else "local"
            print(
                f"Hub running (pid {st['pid']}) on {st['bind']}:{st['port']} ({mode}) · "
                f"{st.get('connected', 0)} connected, {st.get('paired', 0)} paired"
            )
        return EXIT_OK
    return EXIT_ERR


def cmd_ensure(args: argparse.Namespace) -> int:
    try:
        st = ensure_hub()
    except Exception as e:
        if args.json:
            _emit_json({"ok": False, "error": str(e)})
        else:
            print(f"Error: {e}", file=sys.stderr)
        return EXIT_ERR
    if args.json:
        _emit_json({"ok": True, **st})
    return EXIT_OK


def cmd_lan(args: argparse.Namespace) -> int:
    want = args.state == "on"
    save_hub_settings(lan=want)
    restarted = False
    if hub_status_live() is not None:
        stop_hub()
        ensure_hub()
        restarted = True
    if args.json:
        _emit_json({"ok": True, "lan": want, "restarted": restarted})
    else:
        state_str = "ON (0.0.0.0)" if want else "OFF (127.0.0.1)"
        extra = " Hub restarted." if restarted else ""
        print(f"LAN mode: {state_str}.{extra}")
    return EXIT_OK


def cmd_extension(args: argparse.Namespace) -> int:
    path, version, synced = ensure_permanent_extension()
    if args.json:
        _emit_json({
            "ok": True,
            "path": path,
            "version": version,
            "synced": synced,
            "source": "permanent" if os.path.abspath(path) == os.path.abspath(PERM_EXT_DIR) else "plugin",
        })
        return EXIT_OK
    print(f"Extension folder: {path}")
    if version:
        print(f"Version: {version}")
    print(f"chrome://extensions → Developer mode → Load unpacked → {path} (once: after an update the extension reloads "
          "itself when idle).")
    return EXIT_OK


def cmd_pair(args: argparse.Namespace) -> int:
    try:
        ensure_hub()
        res = api_request("POST", "/api/pair-code", {})
    except Exception as e:
        if args.json:
            _emit_json({"ok": False, "error": str(e)})
        else:
            print(f"Error: {e}", file=sys.stderr)
        return EXIT_ERR
    ext_path = extension_dir()
    if args.json:
        out = dict(res)
        out["extension_dir"] = ext_path
        out["extension_version"] = _extension_version(ext_path)
        _emit_json(out)
        return EXIT_OK
    code = res["code"]
    port = res["port"]
    lan = bool(res.get("lan"))
    addrs = res.get("addresses") or []
    print(f"Pairing code: {code}  (valid for {res.get('expires_in', 600) // 60} min, single use)")
    print(f"This computer: 127.0.0.1:{port}")
    print(f"Extension folder (this computer): {ext_path}")
    if lan:
        for ip in addrs:
            print(f"LAN address:   {ip}:{port}  (install extension: http://{ip}:{port}/)")
            print(f"Extension zip: http://{ip}:{port}/extension.zip")
    else:
        print("LAN mode is off (local browsers only). To pair another device on your network, run: browser.py lan on")
    return EXIT_OK


def cmd_list(args: argparse.Namespace) -> int:
    try:
        ensure_hub()
        res = api_request("GET", "/api/browsers", timeout=35.0)
    except Exception as e:
        if args.json:
            _emit_json({"ok": False, "error": str(e)})
        else:
            print(f"Error: {e}", file=sys.stderr)
        return EXIT_ERR
    browsers = res.get("browsers") or []
    if args.json:
        _emit_json({"browsers": browsers})
        return EXIT_OK
    if not browsers:
        print("No paired browsers. Run `browser.py pair` to connect Chrome.")
        return EXIT_OK
    for b in browsers:
        bid = b.get("id", "?")
        where = b.get("where", "?")
        name = b.get("name", "Chrome")
        ip = b.get("ip") or "-"
        ua_short = _short_ua(b.get("ua", ""), b.get("platform", ""), b.get("version", ""))
        if b.get("connected"):
            tabs = b.get("tabs") or []
            agent_tabs = sum(1 for t in tabs if t.get("agent"))
            tab_label = f"{agent_tabs} agent tab{'s' if agent_tabs != 1 else ''}"
            seen = f"seen {_ago(b.get('last_seen'))}"
            print(f'{bid}  {where}  "{name}"  {ip}  {ua_short}  {tab_label}  {seen}')
        else:
            seen = f"last seen {_ago(b.get('last_seen'))}"
            print(f'{bid}  {where}  "{name}"  {ip}  {ua_short}  offline  {seen}')
    return EXIT_OK


def cmd_forget(args: argparse.Namespace) -> int:
    try:
        ensure_hub()
        res = api_request("POST", "/api/forget", {"browser": args.browser})
    except Exception as e:
        if args.json:
            _emit_json({"ok": False, "error": str(e)})
        else:
            print(f"Error: {e}", file=sys.stderr)
        return EXIT_ERR
    if args.json:
        _emit_json(res)
        return EXIT_OK if res.get("ok") else EXIT_USER
    if res.get("ok"):
        print(f'Forgot {res.get("id")} ("{res.get("name")}").')
        return EXIT_OK
    print(f"Error: {res.get('error')}", file=sys.stderr)
    return EXIT_USER


def clean_owner(raw: Any) -> str:
    """An owner id as the extension takes it: a short single-line string, "" for anything else."""
    if not isinstance(raw, str):
        return ""
    return " ".join(raw.split())[:200]


def caller_owner() -> str:
    """Who is calling, so the extension keeps each agent in its own tab: AGP_BROWSER_OWNER (set by whoever knows
    better: the MCP server, from the plugin's hook), else the Antigravity conversation of the agent's terminal, else
    the Claude Code session; "" when none is known (the extension then shares one «last agent tab» among such
    callers)."""
    if getattr(_LOCAL, "owner", ""):
        return _LOCAL.owner
    for var, prefix in (("AGP_BROWSER_OWNER", ""), ("ANTIGRAVITY_CONVERSATION_ID", "ag:"),
                        ("CLAUDE_CODE_SESSION_ID", "cc:")):
        val = clean_owner(os.environ.get(var) or "")
        if val:
            return clean_owner(prefix + val)
    return ""


def _parent_conversation(cid: str) -> str:
    """The parent of an Antigravity subagent's conversation, from Antigravity's own index ("" for a top-level one)."""
    import sqlite3
    for d in compat.data_dirs():
        db = os.path.join(d, "conversation_summaries.db")
        if not os.path.isfile(db):
            continue
        try:
            con = sqlite3.connect(f"file:{db}?immutable=1", uri=True, timeout=1)
            try:
                row = con.execute("SELECT parent_conversation_id FROM conversation_summaries WHERE conversation_id = ?",
                                  (cid,)).fetchone()
            finally:
                con.close()
        except Exception:
            continue
        if row and isinstance(row[0], str) and row[0].strip():
            return row[0].strip()
    return ""


def caller_parent() -> str:
    """The calling subagent's parent agent (it may go on in the parent's tab): AGP_BROWSER_PARENT next to
    AGP_BROWSER_OWNER, else — in an Antigravity subagent's terminal — its parent conversation; "" otherwise."""
    if getattr(_LOCAL, "owner", ""):
        return getattr(_LOCAL, "parent", "")
    if clean_owner(os.environ.get("AGP_BROWSER_OWNER") or ""):
        return clean_owner(os.environ.get("AGP_BROWSER_PARENT") or "")
    cid = clean_owner(os.environ.get("ANTIGRAVITY_CONVERSATION_ID") or "")
    parent = _parent_conversation(cid) if cid else ""
    return clean_owner("ag:" + parent) if parent and parent != cid else ""


def _do_call(
    browser: Optional[str],
    op: str,
    op_args: Dict[str, Any],
    timeout: float = DEFAULT_CALL_TIMEOUT,
) -> Dict[str, Any]:
    ensure_hub()
    body: Dict[str, Any] = {"browser": browser, "op": op, "args": op_args, "timeout": timeout}
    owner = caller_owner()
    if owner:
        body["owner"] = owner
        parent = caller_parent()
        if parent and parent != owner:
            body["parent"] = parent
    return api_request("POST", "/api/call", body, timeout=timeout + 5.0)


def cmd_page(args: argparse.Namespace) -> int:
    op = ""
    op_args: Dict[str, Any] = {}
    if args.tab is not None:
        op_args["tabId"] = args.tab

    if args.tree:
        op = "snapshot"
        op_args["mode"] = "tree"
        if args.all:
            op_args["all"] = True
    elif args.text:
        op = "snapshot"
        op_args["mode"] = "text"
    elif args.find is not None:
        op = "snapshot"
        op_args["mode"] = "tree"
        op_args["find"] = args.find
    elif args.shot:
        op = "screenshot"
        if args.full:
            op_args["full"] = True
    elif args.console:
        op = "console"
        if args.errors:
            op_args["errors"] = True
    elif args.network:
        op = "network"
    elif args.tabs:
        op = "tabs"
        op_args.pop("tabId", None)
    else:
        print("Specify one of: --tree, --text, --find, --shot, --console, --network, --tabs", file=sys.stderr)
        return EXIT_USER

    try:
        res = _do_call(args.browser, op, op_args, timeout=args.timeout)
    except Exception as e:
        if args.json:
            _emit_json({"ok": False, "error": str(e)})
        else:
            print(f"Error: {e}", file=sys.stderr)
        return EXIT_ERR

    if not res.get("ok"):
        if args.json:
            _emit_json(res)
        else:
            print(f"Error: {res.get('error')}", file=sys.stderr)
        return _exit_code_for(str(res.get("code") or "failed"))

    binfo = res.get("browser") or {}
    data = res.get("data") or {}
    tab_id = data.get("tabId") if data.get("tabId") is not None else args.tab
    url = str(data.get("url") or "")
    title = str(data.get("title") or "")
    header = _header_line(binfo, tab_id=tab_id, url=url, title=title)

    notes = []
    for n in (res.get("note"), data.get("note")):
        if n and n not in notes:
            notes.append(str(n))

    if op == "screenshot":
        b64 = data.get("data") or ""
        shot_path = _save_screenshot(b64, binfo.get("id", "b"), tab_id) if b64 else ""
        if args.json:
            shot_out: Dict[str, Any] = {
                "ok": True,
                "header": header,
                "browser": binfo,
                "path": shot_path,
                "width": data.get("width"),
                "height": data.get("height"),
                "tabId": tab_id,
                "url": url,
                "title": title,
            }
            if notes:
                shot_out["note"] = notes[-1]
            _emit_json(shot_out)
        else:
            print(header)
            for n in notes:
                print(n)
            dims = f" ({data.get('width')}x{data.get('height')})" if data.get("width") and data.get("height") else ""
            print(f"Screenshot saved: {shot_path}{dims}")
        return EXIT_OK

    if args.json:
        _emit_json({"ok": True, "header": header, "browser": binfo, "data": data})
        return EXIT_OK

    print(header)
    for n in notes:
        print(n)
    if op == "snapshot":
        print(data.get("text") or "")
    elif op == "tabs":
        for t in data.get("tabs") or []:
            mark = "*" if t.get("active") else " "
            grp = " [agent]" if t.get("agent") else ""
            whose = " [yours]" if t.get("mine") else (" [another agent's]" if t.get("otherAgent") else "")
            print(f'{mark} {t.get("tabId")}  {t.get("url", "")}  "{t.get("title", "")}"{grp}{whose}')
    elif op == "console":
        for e in data.get("entries") or []:
            loc = f" ({e['url']}:{e['line']})" if e.get("url") else ""
            print(f"[{e.get('level', 'log')}] {e.get('text', '')}{loc}")
    elif op == "network":
        for e in data.get("entries") or []:
            st = "FAILED" if e.get("failed") else str(e.get("status", ""))
            print(f"{e.get('method', 'GET')} {st} {e.get('type', '')} {e.get('url', '')}")
    return EXIT_OK


def _parse_click_target(target: str) -> Dict[str, Any]:
    m = re.match(r"^\s*(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)\s*$", target)
    if m:
        return {"x": float(m.group(1)), "y": float(m.group(2))}
    return {"ref": target}


def cmd_act(args: argparse.Namespace) -> int:
    op = args.act_cmd
    op_args: Dict[str, Any] = {}
    if args.tab is not None:
        op_args["tabId"] = args.tab

    if op == "open":
        op_args["url"] = args.url
        if args.new:
            op_args["newTab"] = True
        if args.focus:
            op_args["focus"] = True
        if args.force:
            op_args["force"] = True
    elif op == "click":
        op_args.update(_parse_click_target(args.target))
        if args.double:
            op_args["double"] = True
        if args.right:
            op_args["button"] = "right"
        if args.modifiers:
            op_args["modifiers"] = args.modifiers
    elif op == "drag":
        op_args.update(_parse_click_target(args.source))
        if args.target is not None:
            end = _parse_click_target(args.target)
            if "ref" in end:
                op_args["to"] = end["ref"]
            else:
                op_args["toX"], op_args["toY"] = end["x"], end["y"]
        if args.dx is not None or args.dy is not None:
            if args.target is not None:
                print("drag: give either TARGET or --dx/--dy, not both", file=sys.stderr)
                return EXIT_USER
            op_args["dx"] = args.dx or 0.0
            op_args["dy"] = args.dy or 0.0
        if args.path:
            path = [_parse_click_target(w) for w in args.path.replace(";", " ").split()]
            if any("ref" in pt for pt in path):
                print('drag: --path takes points "x,y x,y …"', file=sys.stderr)
                return EXIT_USER
            op_args["path"] = [[pt["x"], pt["y"]] for pt in path]
        if not any(k in op_args for k in ("to", "toX", "dx", "path")):
            print("Usage: browser.py act drag SOURCE TARGET | SOURCE --dx N --dy N | SOURCE --path \"x,y x,y\"",
                  file=sys.stderr)
            return EXIT_USER
        if args.hold:
            op_args["hold"] = args.hold
        if args.steps:
            op_args["steps"] = args.steps
        if args.right:
            op_args["button"] = "right"
        if args.modifiers:
            op_args["modifiers"] = args.modifiers
    elif op == "hold":
        op_args.update(_parse_click_target(args.target))
        if args.ms is not None:
            op_args["ms"] = args.ms
        if args.right:
            op_args["button"] = "right"
        if args.modifiers:
            op_args["modifiers"] = args.modifiers
    elif op == "type":
        if len(args.parts) == 1:
            op_args["text"] = args.parts[0]
        elif len(args.parts) == 2:
            op_args["ref"] = args.parts[0]
            op_args["text"] = args.parts[1]
        else:
            print("Usage: browser.py act type [REF] TEXT [--submit]", file=sys.stderr)
            return EXIT_USER
        if args.submit:
            op_args["submit"] = True
    elif op == "key":
        op_args["keys"] = args.keys
    elif op == "scroll":
        if args.ref:
            op_args["ref"] = args.ref
        if args.up is not None:
            op_args["dy"] = -abs(args.up)
        elif args.down is not None:
            op_args["dy"] = abs(args.down)
        else:
            op_args["dy"] = 500
    elif op == "hover":
        op_args["ref"] = args.ref
    elif op == "select":
        op_args["ref"] = args.ref
        op_args["value"] = args.value
    elif op == "wait":
        if args.ms is not None:
            op_args["ms"] = args.ms
        elif args.text is not None:
            op_args["text"] = args.text
        elif args.gone is not None:
            op_args["gone"] = args.gone
        else:
            print("Specify --ms, --text, or --gone", file=sys.stderr)
            return EXIT_USER
        if args.wait_timeout is not None:
            op_args["timeout"] = args.wait_timeout
    elif op in ("back", "forward", "reload", "close"):
        pass
    elif op == "activate":
        if args.focus:
            op_args["focus"] = True
    elif op == "eval":
        op_args["expression"] = args.js
    elif op == "dialog":
        if args.accept:
            op_args["accept"] = True
        if args.text is not None:
            op_args["text"] = args.text
    else:
        print(f"Unknown act op: {op}", file=sys.stderr)
        return EXIT_USER

    try:
        res = _do_call(args.browser, op, op_args, timeout=args.timeout)
    except Exception as e:
        if args.json:
            _emit_json({"ok": False, "error": str(e)})
        else:
            print(f"Error: {e}", file=sys.stderr)
        return EXIT_ERR

    if not res.get("ok"):
        code = str(res.get("code") or "failed")
        err_msg = str(res.get("error") or "")
        hint = ""
        if op == "eval" and code == "not_allowed":
            hint = (
                'Hint: In the Antigravity Plus extension settings (Permissions -> Allow JavaScript), '
                'add this site to the "Only on these sites" list or switch to "Everywhere".'
            )
        if args.json:
            out_err = dict(res)
            if hint and "hint" not in out_err:
                out_err["hint"] = hint
            _emit_json(out_err)
        else:
            print(f"Error: {err_msg}", file=sys.stderr)
            if hint and "only on these sites" not in err_msg.lower():
                print(hint, file=sys.stderr)
        return _exit_code_for(code)

    binfo = res.get("browser") or {}
    data = res.get("data") or {}
    tab_id = data.get("tabId") if data.get("tabId") is not None else args.tab
    url = str(data.get("url") or "")
    title = str(data.get("title") or "")
    header = _header_line(binfo, tab_id=tab_id, url=url, title=title)

    notes = []
    for n in (res.get("note"), data.get("note")):
        if n and n not in notes:
            notes.append(str(n))

    if args.json:
        out: Dict[str, Any] = {"ok": True, "header": header, "browser": binfo, "data": data}
        if notes:
            out["note"] = notes[0] if len(notes) == 1 else " | ".join(notes)
        _emit_json(out)
        return EXIT_OK

    print(header)
    for n in notes:
        print(n)
    if op == "eval" and "value" in data:
        val = data["value"]
        print(val if isinstance(val, str) else json.dumps(val, ensure_ascii=False))
    elif op == "dialog" and isinstance(data.get("dialog"), dict):
        d = data["dialog"]
        print(f"{'accepted' if data.get('accepted') else 'dismissed'} {d.get('type') or 'the'} dialog"
              + (f": {d['message']}" if d.get("message") else ""))
    elif op == "drag" and isinstance(data.get("to"), dict):
        fr, to = data.get("from") or {}, data["to"]
        kind = "HTML5 drag-and-drop" if data.get("drag") == "html5" else "mouse drag"
        print(f"{kind} from {fr.get('x')},{fr.get('y')} to {to.get('x')},{to.get('y')}"
              + (" (the page scrolled on the way)" if data.get("scrolled") else ""))
    elif op == "hold" and data.get("heldMs") is not None:
        print(f"held {data['heldMs']} ms at {data.get('x')},{data.get('y')}")
    elif data.get("status"):
        print(data["status"])
    return EXIT_OK


# --------------------------------------------------------------------------- Argument parser


def _build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="browser.py", description="Antigravity Plus browser hub & CLI")
    p.add_argument("--json", action="store_true", default=False, help="Output JSON")
    sub = p.add_subparsers(dest="cmd", required=True)

    # hub
    p_hub = sub.add_parser("hub", help="Manage the background browser hub")
    p_hub.add_argument("--json", action="store_true", default=argparse.SUPPRESS)
    hsub = p_hub.add_subparsers(dest="hub_cmd", required=True)
    for name in ("start", "run"):
        sp = hsub.add_parser(name)
        sp.add_argument("--port", type=int, default=None)
        sp.add_argument("--lan", action="store_true", default=False)
        sp.add_argument("--no-lan", action="store_true", default=False)
        if name == "run":
            sp.add_argument("--standby", action="store_true", default=False,
                            help="another hub serves the port: wait and take over when it's gone (Desktop's sidecar)")
        sp.add_argument("--json", action="store_true", default=argparse.SUPPRESS)
    for name in ("stop", "status"):
        sp = hsub.add_parser(name)
        sp.add_argument("--json", action="store_true", default=argparse.SUPPRESS)

    # ensure
    p_ens = sub.add_parser("ensure", help="Start the hub if not already running")
    p_ens.add_argument("--json", action="store_true", default=argparse.SUPPRESS)

    # extension
    p_ext = sub.add_parser("extension", help="Sync and print the permanent Chrome extension folder")
    p_ext.add_argument("--json", action="store_true", default=argparse.SUPPRESS)

    # pair
    p_pair = sub.add_parser("pair", help="Generate a one-time pairing code")
    p_pair.add_argument("--json", action="store_true", default=argparse.SUPPRESS)

    # lan
    p_lan = sub.add_parser("lan", help="Enable or disable LAN listening")
    p_lan.add_argument("state", choices=("on", "off"))
    p_lan.add_argument("--json", action="store_true", default=argparse.SUPPRESS)

    # list
    p_list = sub.add_parser("list", help="List connected and paired browsers")
    p_list.add_argument("--json", action="store_true", default=argparse.SUPPRESS)

    # forget
    p_fgt = sub.add_parser("forget", help="Remove a paired browser")
    p_fgt.add_argument("browser")
    p_fgt.add_argument("--json", action="store_true", default=argparse.SUPPRESS)

    # page
    p_page = sub.add_parser("page", help="Inspect a browser page")
    p_page.add_argument("--browser", "-b", default=None)
    p_page.add_argument("--tab", "-t", type=int, default=None)
    p_page.add_argument("--timeout", type=float, default=DEFAULT_CALL_TIMEOUT)
    p_page.add_argument("--tree", action="store_true")
    p_page.add_argument("--all", action="store_true")
    p_page.add_argument("--text", action="store_true")
    p_page.add_argument("--find", default=None)
    p_page.add_argument("--shot", action="store_true")
    p_page.add_argument("--full", action="store_true")
    p_page.add_argument("--console", action="store_true")
    p_page.add_argument("--errors", action="store_true")
    p_page.add_argument("--network", action="store_true")
    p_page.add_argument("--tabs", action="store_true")
    p_page.add_argument("--json", action="store_true", default=argparse.SUPPRESS)

    # act
    p_act = sub.add_parser("act", help="Act on a browser page")
    p_act.add_argument("--browser", "-b", default=None)
    p_act.add_argument("--tab", "-t", type=int, default=None)
    p_act.add_argument("--timeout", type=float, default=DEFAULT_CALL_TIMEOUT)
    p_act.add_argument("--json", action="store_true", default=argparse.SUPPRESS)
    asub = p_act.add_subparsers(dest="act_cmd", required=True)

    sp_open = asub.add_parser("open")
    sp_open.add_argument("url")
    sp_open.add_argument("--new", action="store_true")
    sp_open.add_argument("--focus", action="store_true")
    sp_open.add_argument("--force", action="store_true")
    sp_open.add_argument("--json", action="store_true", default=argparse.SUPPRESS)

    sp_click = asub.add_parser("click")
    sp_click.add_argument("target")
    sp_click.add_argument("--double", action="store_true")
    sp_click.add_argument("--right", action="store_true")
    sp_click.add_argument("--modifiers", default=None, help="Keys held during the click: shift, alt, ctrl, meta (cmd), "
                                                            "joined with + (shift+alt)")
    sp_click.add_argument("--json", action="store_true", default=argparse.SUPPRESS)

    sp_drag = asub.add_parser(
        "drag", help="Drag with the mouse button down: an element (ref) or a point (x,y) to another one, by an offset "
                     "(--dx/--dy) or along --path; HTML5 drag-and-drop too")
    sp_drag.add_argument("source", help="Element ref (r12) or a point x,y where the drag starts")
    sp_drag.add_argument("target", nargs="?", default=None,
                         help="Element ref or a point x,y to drop on (an element out of view: the page scrolls)")
    sp_drag.add_argument("--dx", type=float, default=None, help="Move by this many px right (negative: left)")
    sp_drag.add_argument("--dy", type=float, default=None, help="Move by this many px down (negative: up)")
    sp_drag.add_argument("--path", default=None, help='Points to pass on the way, "x,y x,y …" (the last one is the '
                                                      "end when there's no TARGET or offset)")
    sp_drag.add_argument("--hold", type=int, default=None, help="Hold the button this many ms before moving")
    sp_drag.add_argument("--steps", type=int, default=None, help="Mouse moves on the way (default: by distance)")
    sp_drag.add_argument("--right", action="store_true", help="Drag with the right button")
    sp_drag.add_argument("--modifiers", default=None, help="Keys held during the drag: shift, alt, ctrl, meta (cmd)")
    sp_drag.add_argument("--json", action="store_true", default=argparse.SUPPRESS)

    sp_hold = asub.add_parser("hold", help="Press and hold the mouse button on an element or a point, then let go")
    sp_hold.add_argument("target", help="Element ref (r12) or a point x,y")
    sp_hold.add_argument("--ms", type=int, default=None, help="How long to hold (default 1000)")
    sp_hold.add_argument("--right", action="store_true", help="Hold the right button")
    sp_hold.add_argument("--modifiers", default=None, help="Keys held meanwhile: shift, alt, ctrl, meta (cmd)")
    sp_hold.add_argument("--json", action="store_true", default=argparse.SUPPRESS)

    sp_type = asub.add_parser("type")
    sp_type.add_argument("parts", nargs="+")
    sp_type.add_argument("--submit", action="store_true")
    sp_type.add_argument("--json", action="store_true", default=argparse.SUPPRESS)

    sp_key = asub.add_parser("key")
    sp_key.add_argument("keys")
    sp_key.add_argument("--json", action="store_true", default=argparse.SUPPRESS)

    sp_scroll = asub.add_parser("scroll")
    sp_scroll.add_argument("ref", nargs="?", default=None)
    sp_scroll.add_argument("--down", type=int, default=None)
    sp_scroll.add_argument("--up", type=int, default=None)
    sp_scroll.add_argument("--json", action="store_true", default=argparse.SUPPRESS)

    sp_hover = asub.add_parser("hover")
    sp_hover.add_argument("ref")
    sp_hover.add_argument("--json", action="store_true", default=argparse.SUPPRESS)

    sp_sel = asub.add_parser("select")
    sp_sel.add_argument("ref")
    sp_sel.add_argument("value")
    sp_sel.add_argument("--json", action="store_true", default=argparse.SUPPRESS)

    sp_wait = asub.add_parser("wait")
    sp_wait.add_argument("--ms", type=int, default=None)
    sp_wait.add_argument("--text", default=None)
    sp_wait.add_argument("--gone", default=None)
    sp_wait.add_argument("--timeout", dest="wait_timeout", type=float, default=None)
    sp_wait.add_argument("--json", action="store_true", default=argparse.SUPPRESS)

    for simple in ("back", "forward", "reload", "close"):
        sp_s = asub.add_parser(simple)
        sp_s.add_argument("--json", action="store_true", default=argparse.SUPPRESS)

    sp_act = asub.add_parser("activate", help="Show the tab in its window (switches the user's tab: only when asked)")
    sp_act.add_argument("--focus", action="store_true", help="Also bring Chrome's window to the front")
    sp_act.add_argument("--json", action="store_true", default=argparse.SUPPRESS)

    sp_dlg = asub.add_parser("dialog", help="Answer the tab's alert/confirm/prompt/«Leave site?»: dismiss unless --accept")
    sp_dlg.add_argument("--accept", action="store_true")
    sp_dlg.add_argument("--text", default=None, help="Text for a prompt dialog")
    sp_dlg.add_argument("--json", action="store_true", default=argparse.SUPPRESS)

    sp_eval = asub.add_parser("eval")
    sp_eval.add_argument("js")
    sp_eval.add_argument("--json", action="store_true", default=argparse.SUPPRESS)

    return p


def main(argv: Optional[List[str]] = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    if args.cmd == "hub":
        return cmd_hub(args)
    if args.cmd == "ensure":
        return cmd_ensure(args)
    if args.cmd == "extension":
        return cmd_extension(args)
    if args.cmd == "pair":
        return cmd_pair(args)
    if args.cmd == "lan":
        return cmd_lan(args)
    if args.cmd == "list":
        return cmd_list(args)
    if args.cmd == "forget":
        return cmd_forget(args)
    if args.cmd == "page":
        return cmd_page(args)
    if args.cmd == "act":
        return cmd_act(args)
    return EXIT_ERR


if __name__ == "__main__":
    sys.exit(main())
