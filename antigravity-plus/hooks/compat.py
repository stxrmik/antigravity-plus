#!/usr/bin/env python3
"""Antigravity Plus — what differs between macOS, Linux and Windows, in one place.

  * file locks (fcntl / msvcrt) and an os.replace that waits out Windows' file sharing;
  * paths for the regex checks (forward slashes on Windows);
  * the command that starts Python here: the installer writes it into hooks.json (Antigravity runs hook commands
    with `sh -c` on macOS/Linux and `cmd /c` on Windows, where `python3` often doesn't exist);
  * Antigravity's own executable, which runs as Node with ELECTRON_RUN_AS_NODE=1;
  * Chromium-based browsers for /ui-check;
  * processes with their command lines, and the ports they listen on; the whole process table with parents
    (process_table(), descendants(), ancestor_named());
  * the running Antigravity language server — its address and CSRF token (language_server()).

Stdlib only, Python 3.8+.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import time
from typing import Dict, List, NamedTuple, Optional, Tuple

WINDOWS = os.name == "nt"
MAC = sys.platform == "darwin"
LINUX = sys.platform.startswith("linux")
PLUGIN = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

if WINDOWS:
    import msvcrt
    # Antigravity talks to hooks in UTF-8 JSON; Windows pipes default to the ANSI code page, which can't even encode
    # the 🛡️ in the guard's answers — and a hook that crashes answers nothing, which PreToolUse treats as deny.
    for _stream in (sys.stdin, sys.stdout, sys.stderr):
        try:
            _stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
else:
    import fcntl


def lock(fh, exclusive: bool = True) -> None:
    """Wait until `fh` (a lock file opened for writing) is locked. Windows only has exclusive locks."""
    if not WINDOWS:
        fcntl.flock(fh, fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH)
        return
    while True:
        try:
            fh.seek(0)
            msvcrt.locking(fh.fileno(), msvcrt.LK_LOCK, 1)
            return
        except OSError:  # LK_LOCK gives up after ten one-second retries; keep waiting
            time.sleep(0.05)


def unlock(fh) -> None:
    if not WINDOWS:
        fcntl.flock(fh, fcntl.LOCK_UN)
        return
    try:
        fh.seek(0)
        msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
    except OSError:
        pass


def replace(tmp: str, path: str) -> None:
    """os.replace that retries while another process briefly holds `path` open (Windows refuses then)."""
    for attempt in range(40):
        try:
            os.replace(tmp, path)
            return
        except PermissionError:
            if not WINDOWS or attempt == 39:
                raise
            time.sleep(0.05)


def slashes(path: str) -> str:
    """Forward slashes for the regex checks on paths: C:\\proj\\.git\\config → C:/proj/.git/config."""
    return path.replace("\\", "/") if WINDOWS else path


def python_cmd() -> str:
    """How to start Python here, as the installer wrote it into hooks.json: "python3" on macOS and Linux, often
    "py -3" or "python" on Windows. Use it in the commands the hooks suggest to the agent."""
    try:
        with open(os.path.join(PLUGIN, "hooks.json"), encoding="utf-8") as f:
            m = re.search(r'"command"\s*:\s*"([^"]+?)\s+hooks/\w+\.py"', f.read())
        if m:
            return m.group(1)
    except OSError:
        pass
    return "python -X utf8" if WINDOWS else "python3"


def antigravity_node() -> Optional[str]:
    """Antigravity's own executable: with ELECTRON_RUN_AS_NODE=1 it is a Node 24 (used when there's no node)."""
    if MAC:
        helper = "Antigravity.app/Contents/Frameworks/Antigravity Helper.app/Contents/MacOS/Antigravity Helper"
        cands = [os.path.join("/Applications", helper), os.path.expanduser(os.path.join("~/Applications", helper))]
    elif WINDOWS:
        roots = [os.environ.get(v, "") for v in ("LOCALAPPDATA", "ProgramFiles", "ProgramFiles(x86)")]
        cands = [os.path.join(r, *p) for r in roots if r
                 for p in (("Programs", "Antigravity", "Antigravity.exe"), ("Antigravity", "Antigravity.exe"))]
    else:
        cands = ["/usr/share/antigravity/antigravity", "/opt/Antigravity/antigravity", "/opt/antigravity/antigravity",
                 "/usr/lib/antigravity/antigravity"]
    return next((c for c in cands if os.path.isfile(c) and os.access(c, os.X_OK)), None)


def browsers() -> List[str]:
    """Chromium-based browsers that can take headless screenshots: absolute paths first, then names on PATH."""
    if MAC:
        apps = ["Google Chrome", "Chromium", "Brave Browser", "Microsoft Edge"]
        paths = [f"/Applications/{a}.app/Contents/MacOS/{a}" for a in apps]
    elif WINDOWS:
        roots = [os.environ.get(v, "") for v in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA")]
        rels = [("Google", "Chrome", "Application", "chrome.exe"), ("Chromium", "Application", "chrome.exe"),
                ("BraveSoftware", "Brave-Browser", "Application", "brave.exe"),
                ("Microsoft", "Edge", "Application", "msedge.exe")]
        paths = [os.path.join(r, *rel) for rel in rels for r in roots if r]
    else:
        paths = []
    return paths + ["google-chrome", "google-chrome-stable", "chromium", "chromium-browser", "brave-browser",
                    "microsoft-edge", "microsoft-edge-stable", "chrome", "msedge"]


CREATE_NO_WINDOW = 0x08000000
DETACHED_PROCESS = 0x00000008
NO_WINDOW = {"creationflags": CREATE_NO_WINDOW} if WINDOWS else {}


def no_window(flags: int = 0) -> dict:
    """Subprocess kwargs that hide the console window on Windows (CREATE_NO_WINDOW = 0x08000000), merged with
    other creationflags (CREATE_NEW_PROCESS_GROUP, …). DETACHED_PROCESS is dropped: with it Windows ignores
    CREATE_NO_WINDOW, and every console program the process starts (PowerShell, git) opens a window of its own."""
    if WINDOWS:
        return {"creationflags": (int(flags) & ~DETACHED_PROCESS) | CREATE_NO_WINDOW}
    return {}  # creationflags is Windows-only: anything but 0 makes subprocess raise ValueError elsewhere


def run(cmd: List[str], timeout: float = 10) -> str:
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout,
                           **no_window())
        return r.stdout if r.returncode == 0 else ""
    except (OSError, subprocess.TimeoutExpired):
        return ""


def processes(name: str) -> List[Tuple[int, str]]:
    """(pid, full command line) of running processes whose command line contains `name`."""
    out: List[Tuple[int, str]] = []
    if WINDOWS:
        ps = shutil.which("powershell") or shutil.which("pwsh")
        if ps:
            query = (f"Get-CimInstance Win32_Process -Filter \"CommandLine LIKE '%{name}%'\" | "
                     "ForEach-Object { \"$($_.ProcessId)`t$($_.CommandLine)\" }")
            for line in run([ps, "-NoProfile", "-Command", query], timeout=20).splitlines():
                pid, _, cmd = line.partition("\t")
                if pid.strip().isdigit():
                    out.append((int(pid), cmd.strip()))
        return out
    if LINUX and os.path.isdir("/proc"):
        for pid in os.listdir("/proc"):
            if not pid.isdigit():
                continue
            try:
                with open(f"/proc/{pid}/cmdline", "rb") as f:
                    cmd = f.read().replace(b"\0", b" ").decode("utf-8", errors="replace").strip()
            except OSError:
                continue
            if name in cmd:
                out.append((int(pid), cmd))
        return out
    for line in run(["ps", "-axww", "-o", "pid=,args="]).splitlines():  # macOS: -ww or long lines get cut
        pid, _, cmd = line.strip().partition(" ")
        if pid.isdigit() and name in cmd:
            out.append((int(pid), cmd.strip()))
    return out


class Proc(NamedTuple):
    """One running process, as process_table() saw it."""
    pid: int
    ppid: int
    name: str          # the executable's file name, lower-case: "powershell.exe", "ffmpeg", "python3.12"
    cmdline: str = ""  # its full command line — only when process_table(cmdlines=True) could read it


def _win_snapshot() -> Dict[int, Proc]:
    """Windows: every process with its parent and executable name, from a Toolhelp snapshot (milliseconds — no
    PowerShell); no command lines."""
    import ctypes
    from ctypes import wintypes

    class Entry(ctypes.Structure):
        _fields_ = [("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD), ("th32ProcessID", wintypes.DWORD),
                    ("th32DefaultHeapID", ctypes.c_size_t), ("th32ModuleID", wintypes.DWORD),
                    ("cntThreads", wintypes.DWORD), ("th32ParentProcessID", wintypes.DWORD),
                    ("pcPriClassBase", ctypes.c_long), ("dwFlags", wintypes.DWORD), ("szExeFile", ctypes.c_wchar * 260)]

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    k32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
    k32.Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.POINTER(Entry)]
    k32.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(Entry)]
    k32.CloseHandle.argtypes = [wintypes.HANDLE]
    snap = k32.CreateToolhelp32Snapshot(0x00000002, 0)  # TH32CS_SNAPPROCESS
    if not snap or snap == ctypes.c_void_p(-1).value:
        return {}
    out: Dict[int, Proc] = {}
    try:
        entry = Entry()
        entry.dwSize = ctypes.sizeof(Entry)
        more = k32.Process32FirstW(snap, ctypes.byref(entry))
        while more:
            out[int(entry.th32ProcessID)] = Proc(int(entry.th32ProcessID), int(entry.th32ParentProcessID),
                                                 entry.szExeFile.lower())
            more = k32.Process32NextW(snap, ctypes.byref(entry))
    finally:
        k32.CloseHandle(snap)
    return out


def _win_cmdlines() -> Dict[int, Proc]:
    """Windows: every process with its command line, from CIM (PowerShell: a second or two)."""
    ps = shutil.which("powershell") or shutil.which("pwsh")
    if not ps:
        return {}
    query = ("Get-CimInstance Win32_Process | ForEach-Object { \"$($_.ProcessId)`t$($_.ParentProcessId)`t$($_.Name)`t"
             "$($_.CommandLine -replace '[\\r\\n]+', ' ')\" }")  # one line per process, even for a multi-line command
    out: Dict[int, Proc] = {}
    for line in run([ps, "-NoProfile", "-Command", query], timeout=30).splitlines():
        parts = line.split("\t", 3)
        if len(parts) == 4 and parts[0].strip().isdigit() and parts[1].strip().isdigit():
            pid = int(parts[0])
            out[pid] = Proc(pid, int(parts[1]), parts[2].strip().lower(), parts[3].strip())
    return out


def process_table(cmdlines: bool = False) -> Dict[int, Proc]:
    """Every running process: {pid: Proc(pid, ppid, name, cmdline)}. Command lines only with `cmdlines` (on Windows
    that takes a PowerShell call; without it the table is a quick Toolhelp snapshot). {} when it can't be read."""
    try:
        if WINDOWS:
            table = _win_cmdlines() if cmdlines else {}
            return table or _win_snapshot()
        if LINUX and os.path.isdir("/proc"):
            out: Dict[int, Proc] = {}
            for entry in os.listdir("/proc"):
                if not entry.isdigit():
                    continue
                try:
                    with open(f"/proc/{entry}/stat", encoding="utf-8", errors="replace") as f:
                        stat = f.read()
                    cmd = ""
                    if cmdlines:
                        with open(f"/proc/{entry}/cmdline", "rb") as f:
                            cmd = f.read().replace(b"\0", b" ").decode("utf-8", errors="replace").strip()
                except OSError:
                    continue
                name, _, rest = stat.partition(" (")[2].rpartition(")")  # «pid (comm) state ppid …», comm may hold ")"
                fields = rest.split()
                if len(fields) >= 2 and fields[1].isdigit():
                    out[int(entry)] = Proc(int(entry), int(fields[1]), name.lower(), cmd)
            return out
        out = {}
        for line in run(["ps", "-axww", "-o", "pid=,ppid=,comm="]).splitlines():  # macOS: comm is the executable's path
            parts = line.strip().split(None, 2)
            if len(parts) == 3 and parts[0].isdigit() and parts[1].isdigit():
                out[int(parts[0])] = Proc(int(parts[0]), int(parts[1]), os.path.basename(parts[2]).lower())
        if cmdlines:
            for line in run(["ps", "-axww", "-o", "pid=,args="]).splitlines():
                pid, _, cmd = line.strip().partition(" ")
                if pid.isdigit() and int(pid) in out:
                    out[int(pid)] = out[int(pid)]._replace(cmdline=cmd.strip())
        return out
    except Exception:  # a process listing is a nicety: never fail the caller over it
        return {}


def descendants(table: Dict[int, Proc], root: int) -> List[int]:
    """The pids of `root`'s children, their children and so on (not `root` itself), parents before children."""
    kids: Dict[int, List[int]] = {}
    for p in table.values():
        if p.pid != p.ppid:
            kids.setdefault(p.ppid, []).append(p.pid)
    out, todo, seen = [], [root], {root}
    while todo:
        for child in sorted(kids.get(todo.pop(0), [])):
            if child not in seen:
                seen.add(child)
                out.append(child)
                todo.append(child)
    return out


def ancestor_named(table: Dict[int, Proc], pid: int, prefix: str) -> int:
    """The nearest ancestor of `pid` whose executable name starts with `prefix` ("language_server"), 0 if none."""
    seen = set()
    cur = table.get(pid)
    while cur and cur.ppid and cur.ppid not in seen:
        seen.add(cur.ppid)
        cur = table.get(cur.ppid)
        if cur and cur.name.startswith(prefix):
            return cur.pid
    return 0


def listening_ports(pid: int) -> List[int]:
    """TCP ports on 127.0.0.1 the process listens on."""
    if WINDOWS:
        ports = []
        for line in run(["netstat", "-ano", "-p", "TCP"]).splitlines():
            parts = line.split()
            if len(parts) >= 5 and parts[3].upper() == "LISTENING" and parts[4] == str(pid) \
                    and parts[1].startswith("127.0.0.1:"):
                ports.append(int(parts[1].rsplit(":", 1)[1]))
        return ports
    if LINUX and os.path.isdir(f"/proc/{pid}/fd"):
        inodes = set()
        for fd in os.listdir(f"/proc/{pid}/fd"):
            try:
                link = os.readlink(f"/proc/{pid}/fd/{fd}")
            except OSError:
                continue
            if link.startswith("socket:["):
                inodes.add(link[8:-1])
        ports = []
        try:
            with open("/proc/net/tcp", encoding="ascii") as f:
                for line in f.readlines()[1:]:
                    p = line.split()
                    if len(p) > 9 and p[3] == "0A" and p[9] in inodes and p[1].startswith("0100007F:"):
                        ports.append(int(p[1].split(":")[1], 16))
        except OSError:
            pass
        return ports
    out = run(["lsof", "-nP", "-a", "-p", str(pid), "-iTCP", "-sTCP:LISTEN"])
    return [int(p) for p in re.findall(r"127\.0\.0\.1:(\d+) \(LISTEN\)", out)]


class LanguageServer(NamedTuple):
    """Antigravity's running language server, as language_server() found it."""
    addr: str          # host:port of its plain-HTTP Connect API ("127.0.0.1:59128")
    token: str         # its CSRF token, sent as the x-codeium-csrf-token header
    source: str        # how it was found: "env", "daemon" or "process"
    pid: int = 0       # its process id, 0 when unknown
    version: str = ""  # Antigravity's version ("2.34.0"), "" when unknown
    written: float = 0.0  # "daemon": when it wrote its hub_<port>.json (Unix time); 0 otherwise


def daemon_dir() -> str:
    """Where the language server describes itself: ~/.gemini/antigravity/daemon/hub_<httpPort>.json."""
    return os.path.join(os.path.expanduser("~"), ".gemini", "antigravity", "daemon")


class LazyPattern:
    """re.compile(pattern, flags) on first use — for the regexes a module defines at the top. Hooks start as a new
    process before every model and tool call, and compiling every module's regexes on import (several hundred) took a
    good part of that, though one call uses a few. `.pattern` is there without compiling (other regexes are built from
    it); everything else (search, match, sub, finditer, groups…) compiles once and is then a plain attribute."""

    def __init__(self, pattern, flags: int = 0) -> None:
        self.pattern = pattern
        self._flags = flags
        self._rx = None

    def compiled(self):
        if self._rx is None:
            self._rx = re.compile(self.pattern, self._flags)
        return self._rx

    def __getattr__(self, name: str):
        if name.startswith("__"):
            raise AttributeError(name)
        value = getattr(self.compiled(), name)
        if callable(value):
            self.__dict__[name] = value  # next time found without __getattr__
        return value

    def __repr__(self) -> str:
        return f"lazy_re({self.pattern!r})"


def lazy_re(pattern, flags: int = 0) -> LazyPattern:
    return LazyPattern(pattern, flags)


class LazyModule:
    """A module imported on its first use: `name.attr` imports it, and the object is false when the module can't be
    imported (so `x.f() if x else None` keeps working for optional modules). Hooks run as a new process before every
    model or tool call, and importing what a given call doesn't need — regexes compiled at import, ast, … — was most
    of their time."""

    def __init__(self, name: str) -> None:
        self._name = name
        self._mod: object = False  # False: not tried yet; None: can't be imported

    def _load(self):
        if self._mod is False:
            try:
                import importlib
                self._mod = importlib.import_module(self._name)
            except Exception:
                self._mod = None
        return self._mod

    def __getattr__(self, attr: str):
        if attr.startswith("__"):
            raise AttributeError(attr)
        mod = self._load()
        if mod is None:
            raise AttributeError(f"{self._name} can't be imported ({attr})")
        return getattr(mod, attr)

    def __bool__(self) -> bool:
        return self._load() is not None


_LS_OPENER = None


def ls_opener():
    """A urllib opener for the language server: no proxy (it is local; a dead HTTP_PROXY must not catch it, and the
    proxy lookup is slow), built on first use — urllib.request brings http.client, email and ssl (~40–60 ms), and
    hooks import modules that only now and then talk to the server."""
    global _LS_OPENER
    if _LS_OPENER is None:
        import urllib.request
        _LS_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    return _LS_OPENER


def ls_healthy(addr: str, timeout: float = 1.5) -> bool:
    """True when http://<addr>/healthz answers {"status": "ok"}, as Antigravity's language server does."""
    base = addr.strip().rstrip("/")
    base = base if re.match(r"^https?://", base) else "http://" + base
    try:
        with ls_opener().open(base + "/healthz", timeout=timeout) as r:
            data = json.loads(r.read().decode("utf-8", errors="replace") or "{}")
        return isinstance(data, dict) and data.get("status") == "ok"
    except Exception:
        return False


def _win_created(pid: int) -> Optional[float]:
    """Windows: when process `pid` started (Unix time); None when no such process runs; 0.0 when it runs but can't be
    asked (another account's, a protected one). Asks the process itself (OpenProcess + GetExitCodeProcess +
    GetProcessTimes): os.kill(pid, 0) would terminate it."""
    import ctypes
    from ctypes import wintypes
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.OpenProcess.restype = wintypes.HANDLE
    k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    k32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
    k32.GetProcessTimes.argtypes = [wintypes.HANDLE] + [ctypes.POINTER(wintypes.FILETIME)] * 4
    k32.CloseHandle.argtypes = [wintypes.HANDLE]
    handle = k32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return 0.0 if ctypes.get_last_error() == 5 else None  # ERROR_ACCESS_DENIED: it runs; anything else: it doesn't
    try:
        code = wintypes.DWORD()
        if k32.GetExitCodeProcess(handle, ctypes.byref(code)) and code.value != 259:  # STILL_ACTIVE
            return None  # it has ended; someone still holds a handle to it
        times = [wintypes.FILETIME() for _ in range(4)]
        if not k32.GetProcessTimes(handle, *[ctypes.byref(t) for t in times]):
            return 0.0
        ticks = (times[0].dwHighDateTime << 32) | times[0].dwLowDateTime  # 100 ns since 1601-01-01
        return ticks / 1e7 - 11644473600.0
    finally:
        k32.CloseHandle(handle)


def _alive(pid: int) -> bool:
    """False only when process `pid` surely doesn't exist (POSIX: os.kill(pid, 0); Windows: _win_created())."""
    if pid <= 0:
        return True
    if WINDOWS:
        try:
            return _win_created(pid) is not None
        except Exception:  # no ctypes, an odd Windows: as before, don't rule it out
            return True
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except OSError:  # PermissionError: it exists, under another user
        pass
    return True


PID_REUSE_SLACK = 5.0  # seconds a daemon file may seem older than its process (clocks, file-time rounding)


def ls_alive(ls: LanguageServer) -> bool:
    """Whether the process that wrote this daemon_servers() entry may still run. Antigravity never removes its
    hub_<port>.json files on Windows, and Windows soon gives their pids to other processes (a service, an indexer):
    there a pid counts only if its process started before the file was written and belongs to this account (the
    server runs as the user; a process that can't be asked is someone else's). Each entry that passes costs a /healthz
    probe, and connecting to a closed localhost port takes up to the probe's timeout on Windows — a few dozen old files
    made the browser hub's start miss its 10 s."""
    if not WINDOWS or ls.pid <= 0:
        return _alive(ls.pid)
    try:
        created = _win_created(ls.pid)
    except Exception:
        return True
    if not created:  # None: gone; 0.0: another account's (or protected) process
        return False
    return not ls.written or created <= ls.written + PID_REUSE_SLACK


def daemon_servers() -> List[LanguageServer]:
    """The language servers described in daemon_dir(), newest file first, not checked yet (ls_alive(), then
    ls_healthy()). Antigravity's language server writes hub_<httpPort>.json (mode 0600) when it starts: {pid,
    httpsPort, httpPort, lsVersion, csrfToken}; the files of servers that have ended stay."""
    folder = daemon_dir()
    try:
        names = [n for n in os.listdir(folder) if n.startswith("hub_") and n.endswith(".json")]
    except OSError:
        return []
    found = []
    for name in names:
        path = os.path.join(folder, name)
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
            when = os.path.getmtime(path)
        except (OSError, ValueError):
            continue
        if not isinstance(data, dict):
            continue
        port, token, pid = data.get("httpPort"), data.get("csrfToken"), data.get("pid")
        if not isinstance(token, str) or not token or not isinstance(port, int) or not 0 < port < 65536:
            continue
        found.append((when, LanguageServer(f"127.0.0.1:{port}", token, "daemon", pid if isinstance(pid, int) else 0,
                                           str(data.get("lsVersion") or ""), when)))
    return [ls for _, ls in sorted(found, key=lambda x: x[0], reverse=True)]


def language_server(probe: float = 1.5, conversation: bool = False, payload=None) -> Optional[LanguageServer]:
    """Antigravity's running language server, or None.
    `conversation`: the caller asks about a conversation by its id (GetCascade*, generator metadata…). The Antigravity
    CLI is its own language server (random ports per run, no hub file): a hook of a CLI session (runtime(payload) ==
    "cli", no LS address in its env) would otherwise find the App's server, which doesn't know that conversation —
    so it gets None. An agent command of either keeps the server from its env. Account-wide calls (quotas, models)
    leave `conversation` off and may use the App's server.
    Where it looks:
      1. ANTIGRAVITY_LS_ADDRESS + ANTIGRAVITY_CSRF_TOKEN — agent terminals and sidecars get them (hooks and the
         plugin's MCP server don't);
      2. daemon_servers() whose process is alive and whose /healthz answers — the only way from outside since
         Antigravity 2.34, which hands the token to the server in its environment instead of on its command line;
      3. the --csrf_token on its command line and the port among its own that answers /healthz (Antigravity ≤ 2.33:
         only where daemon_dir() doesn't exist).
    `probe` is the /healthz timeout in seconds."""
    addr, token = os.environ.get("ANTIGRAVITY_LS_ADDRESS"), os.environ.get("ANTIGRAVITY_CSRF_TOKEN")
    if addr and token:
        return LanguageServer(addr, token, "env", 0, os.environ.get("ANTIGRAVITY_LS_VERSION", ""))
    if conversation and runtime(payload) == "cli":
        return None
    for ls in daemon_servers():
        if ls_alive(ls) and ls_healthy(ls.addr, probe):
            return ls
    if os.path.isdir(daemon_dir()):
        # Antigravity 2.34+ made that folder and puts no token on any command line, so a process scan can't find a
        # server: with Desktop closed it only cost a PowerShell run on Windows (the browser hub asked every 30 s)
        return None
    for pid, line in processes("language_server"):
        if "--csrf_token" not in line or "antigravity" not in line.lower():
            continue
        m = re.search(r"--csrf_token[ =]\"?([^\s\"]+)", line)
        if not m:
            continue
        for port in listening_ports(pid):
            if ls_healthy(f"127.0.0.1:{port}", probe):
                return LanguageServer(f"127.0.0.1:{port}", m.group(1), "process", pid, "")
    return None


def ls_executable(pid: int) -> str:
    """The executable of the language server process `pid` (it also runs agentapi), "" when unknown."""
    if pid <= 0:
        return ""
    for p, line in processes("language_server"):
        if p == pid:
            m = re.match(r"\s*\"?(.*?language_server[\w.-]*)", line)
            return m.group(1) if m else ""
    return ""


# ---- Antigravity App (Desktop) vs Antigravity CLI (`agy`) ----
# Everything the plugin knows about the CLI lives here as named constants, so that one live probe
# (tests/live_cli.py) can correct it in one edit. Source: Google's public docs and a live probe of agy 1.5.18 (macOS).
DESKTOP_DATA = "antigravity"        # ~/.gemini/antigravity: brain/, conversations/, daemon/, annotations/ …
CLI_DATA = "antigravity-cli"        # ~/.gemini/antigravity-cli (docs: hooks.md «<app_data_dir> … for Antigravity CLI»)
AGY_NAME = "agy"                    # the CLI's executable, ~/.local/bin/agy (Windows: %LOCALAPPDATA%\agy\bin)
AGY_ENV = ()                        # env variables only the CLI sets for hooks: none (live, agy 1.5.18)
AGY_LS_VERSION_PREFIX = "cli-"      # agent commands get ANTIGRAVITY_LS_VERSION=cli-1.5.18 (live, agy 1.5.18)
# Tool names: the docs' table (and the CLI's stream-json init.tools[]) still list the older names; hooks, steps and
# transcripts say run_command, read_file, write_file, edit_file (live in the CLI 1.5.18 and the App). One canonical
# name for each, so hooks and the transcript parser see one tool whichever spelling comes.
TOOL_ALIASES = {
    "view_file": "read_file",
    "write_to_file": "write_file",
    "create_file": "write_file",
    "replace_file_content": "edit_file",
    "multi_replace_file_content": "edit_file",
    "multi_edit_file": "edit_file",
    "run_terminal_command": "run_command",
}


def _gemini_dir() -> str:
    return os.path.join(os.path.expanduser("~"), ".gemini")


def cli_data_dir() -> str:
    """~/.gemini/antigravity-cli, whether it exists or not."""
    return os.path.join(_gemini_dir(), CLI_DATA)


def desktop_data_dir() -> str:
    """~/.gemini/antigravity, whether it exists or not (the plugin's long-standing default)."""
    return os.path.join(_gemini_dir(), DESKTOP_DATA)


def data_dirs() -> List[str]:
    """The Antigravity data folders that exist here: the App's first, then the CLI's."""
    return [d for d in (desktop_data_dir(), cli_data_dir()) if os.path.isdir(d)]


def data_dir(transcript_path: str = "") -> str:
    """The data folder a transcript belongs to (…/<data>/brain/<cid>/.system_generated/logs/transcript.jsonl);
    without one — or when the path isn't under a brain/ folder — the App's, as before."""
    if isinstance(transcript_path, str) and transcript_path.strip():
        path = os.path.expanduser(transcript_path.strip()).replace("\\", "/")
        i = path.rfind("/brain/")
        if i > 0:
            root = path[:i]
            return os.path.normpath(root) if WINDOWS else root
    return desktop_data_dir()


def runtime(payload=None) -> str:
    """"cli" when a hook runs inside an Antigravity CLI session, else "desktop": by the payload's transcriptPath,
    else AGP_RUNTIME (tests), the CLI's own env variables, or where the payload's conversation lives."""
    p = payload if isinstance(payload, dict) else {}
    tp = p.get("transcriptPath")
    if isinstance(tp, str) and tp.strip():
        parts = os.path.expanduser(tp).replace("\\", "/").split("/")
        return "cli" if CLI_DATA in parts else "desktop"
    forced = os.environ.get("AGP_RUNTIME", "").strip().lower()
    if forced in ("cli", "desktop"):
        return forced
    if any(os.environ.get(k) for k in AGY_ENV) or \
            os.environ.get("ANTIGRAVITY_LS_VERSION", "").startswith(AGY_LS_VERSION_PREFIX):
        return "cli"
    cid = p.get("conversationId") or os.environ.get("ANTIGRAVITY_CONVERSATION_ID") or ""
    if isinstance(cid, str) and re.match(r"^[\w-]{8,}$", cid):
        in_cli = os.path.isdir(os.path.join(cli_data_dir(), "brain", cid))
        if in_cli and not os.path.isdir(os.path.join(desktop_data_dir(), "brain", cid)):
            return "cli"
    return "desktop"


def agy() -> str:
    """The Antigravity CLI executable: PATH, then its installer's folder; "" when not installed."""
    found = shutil.which(AGY_NAME)
    if found:
        return found
    home = os.path.expanduser("~")
    places = [os.path.join(home, ".local", "bin", AGY_NAME)]
    if WINDOWS:
        local = os.environ.get("LOCALAPPDATA") or os.path.join(home, "AppData", "Local")
        places = [os.path.join(local, AGY_NAME, "bin", AGY_NAME + ext) for ext in (".exe", ".cmd")] + places
    for place in places:
        if os.path.isfile(place) and (WINDOWS or os.access(place, os.X_OK)):
            return place
    return ""


_AGY_VERSION: Optional[str] = None


def agy_version() -> str:
    """The CLI's version («1.5.16»), "" when unknown. Runs `agy --version` (≤ 2 s) once per process —
    keep it off the hooks' hot path."""
    global _AGY_VERSION
    if _AGY_VERSION is None:
        _AGY_VERSION = ""
        exe = agy()
        if exe:
            try:
                out = subprocess.run([exe, "--version"], capture_output=True, text=True, timeout=2,
                                     encoding="utf-8", errors="replace", stdin=subprocess.DEVNULL, **no_window())
                m = re.search(r"\d+\.\d+(?:\.\d+)?", (out.stdout or "") + " " + (out.stderr or ""))
                _AGY_VERSION = m.group(0) if m else ""
            except (OSError, subprocess.SubprocessError, ValueError):
                pass
    return _AGY_VERSION


AGY_NO_AUTO_UPDATE = "AGY_CLI_DISABLE_AUTO_UPDATE"  # the CLI reads "true"
AGY_UPDATE_EVERY = 86400.0  # agy_update_daily(): at most this often (s)


def agy_env(env: Optional[Dict[str, str]] = None) -> Dict[str, str]:
    """The environment for an agy the plugin starts where nobody watches (a bridge task's turn, `agy models`, the side
    panel's chat). On Windows the CLI's auto-updater — at an agy start, at most every 15 min — runs its update process
    with a console of its own, however agy itself was started (CREATE_NO_WINDOW, a hidden console, DETACHED alike): a
    Windows Terminal window pops up in front of the user in the middle of background work. There it is turned off
    (AGY_CLI_DISABLE_AUTO_UPDATE=true; a value the user set stays) and agy_update_daily() runs `agy update` instead."""
    out = dict(os.environ if env is None else env)
    if WINDOWS:
        out.setdefault(AGY_NO_AUTO_UPDATE, "true")
    return out


def agy_update_daily(cmd: Optional[List[str]] = None) -> bool:
    """Windows: start `<cmd> update` (`cmd`: how to run agy, default [agy()]) with no window and no wait when the last
    one is AGY_UPDATE_EVERY old — in place of the auto-updater agy_env() turns off. Not when the user turned the CLI's
    auto-update off. True when started."""
    if not WINDOWS or os.environ.get(AGY_NO_AUTO_UPDATE):
        return False
    cmd = list(cmd) if cmd else ([agy()] if agy() else [])
    if not cmd:
        return False
    stamp = os.path.join(os.path.expanduser("~"), ".gemini", "antigravity-plus", "state", "agy-update.json")
    try:
        if time.time() - os.path.getmtime(stamp) < AGY_UPDATE_EVERY:
            return False
    except OSError:
        pass  # never yet
    try:
        os.makedirs(os.path.dirname(stamp), exist_ok=True)
        with open(stamp, "w", encoding="utf-8") as f:  # first: two turns starting together run one update
            json.dump({"at": time.time(), "cmd": cmd}, f)
        return _spawn_hidden(cmd + ["update"])
    except (OSError, ValueError):
        return False


def _spawn_hidden(cmd: List[str]) -> bool:
    """Start `cmd` with no window and don't wait; out of the caller's job where the job allows it, so it may outlive
    the caller."""
    kw = dict(stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, close_fds=True)
    for extra in (0x01000000, 0):  # CREATE_BREAKAWAY_FROM_JOB, then without it
        try:
            subprocess.Popen(cmd, **kw, **no_window(0x00000200 | extra))  # CREATE_NEW_PROCESS_GROUP
            return True
        except OSError:
            continue
    return False


AGY_HEADLESS_FLAGS = ("p", "print", "prompt", "input-format")  # not -i/--prompt-interactive: a person types there
AGY_HEADLESS_COMMANDS = ("acp",)  # `agy acp`: prompts come from an editor's client program (Agent Client Protocol)


def agy_args_headless(args: List[str]) -> bool:
    """True when `agy`'s arguments start it headless. Go's flag parsing: one or two dashes alike, a value after `=`
    (`-p=…`, `-print`, `--p`, `-input-format=stream-json`). Over-cautious on purpose: a stray word in a prompt that
    looks like such a flag also counts (then a switch in it is just not applied)."""
    for a in args:
        if a in AGY_HEADLESS_COMMANDS:
            return True
        if a.startswith("-") and a.strip("-"):
            if a.lstrip("-").split("=", 1)[0].lower() in AGY_HEADLESS_FLAGS:
                return True
    return False


def agy_headless() -> Optional[bool]:
    """Whether this process runs under an `agy` started headless (`agy -p "…"`, `--input-format stream-json`,
    `agy acp`): its prompts come from a program, not from a person typing — like `agentapi`. True / False, or None
    when it can't be told (no process table, no `agy` ancestor, an unreadable command line) — a caller deciding
    something a person must type treats None like True. Reads the process table (tens of ms): call it only when a
    decision needs it. AGP_AGY_HEADLESS=1/0/? overrides (tests)."""
    forced = os.environ.get("AGP_AGY_HEADLESS", "").strip()
    if forced in ("0", "1", "?"):
        return None if forced == "?" else forced == "1"
    try:
        table = process_table(cmdlines=True)
        cur, seen = table.get(os.getpid()), set()
        while cur and cur.ppid and cur.ppid not in seen:
            seen.add(cur.ppid)
            cur = table.get(cur.ppid)
            if cur and cur.name in (AGY_NAME, AGY_NAME + ".exe"):
                line = cur.cmdline.strip()
                if not line:
                    return None
                return agy_args_headless(line.split()[1:])
    except Exception:
        pass
    return None


def tool(name) -> str:
    """The canonical name of an agent tool (`write_to_file` → `write_file`, `view_file` → `read_file`, …);
    an unknown name comes back as it is ("" for a non-string)."""
    if not isinstance(name, str):
        return ""
    return TOOL_ALIASES.get(name.strip(), name.strip())


def tool_names(canonical: str) -> List[str]:
    """The canonical name and every synonym of it — for hooks.json matchers and their tests."""
    return [canonical] + sorted(k for k, v in TOOL_ALIASES.items() if v == canonical)


def kill_tree(pid: int) -> None:
    """Terminate a process together with its child process group / tree."""
    if not pid or pid <= 0:
        return
    if WINDOWS:
        subprocess.run(
            ["taskkill", "/PID", str(pid), "/T", "/F"],
            capture_output=True,
            **no_window(),
        )
        return
    import signal
    for sig in (signal.SIGTERM, signal.SIGKILL):
        try:
            os.killpg(pid, sig)
        except OSError:
            try:
                os.kill(pid, sig)
            except OSError:
                return
        for _ in range(10):
            try:
                os.killpg(pid, 0)
            except OSError:
                try:
                    os.kill(pid, 0)
                except OSError:
                    return
            time.sleep(0.05)
