#!/usr/bin/env python3
"""Run Antigravity Plus's offline tests: python3 tests/run_tests.py [-j N] [test_name …]

Each test runs as its own process in a throw-away home folder, so nothing touches your real ~/.gemini or
~/.claude. No Antigravity needed: the tests feed the hooks the JSON that Antigravity would send. An installed
Antigravity CLI (`agy`) is hidden from them, as on CI.
Works on macOS, Linux and Windows (CI runs all three). Stdlib only, Python 3.8+.

Tests share nothing (own home, own temp folder, ephemeral ports), so they run side by side: -j N at once
(default: the number of CPUs, 2–8; -j 1 = one after another, as before). The slowest start first — their last
times are kept in tests/.durations.json (git-ignored; without it, the biggest files first) — so the run ends
about when its longest test does; on Windows ALONE_ON_WINDOWS run one at a time after the rest. Results print as
tests finish; a failure's output follows its line.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Dict, List, Tuple

HERE = os.path.dirname(os.path.abspath(__file__))
PLUGIN = os.path.join(os.path.dirname(HERE), "antigravity-plus")
DURATIONS = os.path.join(HERE, ".durations.json")
# Run one at a time after the rest: side by side with other tests, these failed on Windows CI (a stdio MCP server's
# exit code on EOF, an idle language server's stop) while they pass there alone and side by side on macOS and Linux
ALONE_ON_WINDOWS = {"test_mcp", "test_lsp"}
AGY_FILES = ("agy", "agy.exe", "agy.cmd", "agy.bat")


def path_without_agy(path: str, shadows: str) -> str:
    """`path` (a PATH value) with the Antigravity CLI hidden. The real `agy` would run in a test's throw-away home and
    write there (`agy models` adds a «CLI Project» to ~/.gemini/config/projects), and CI has none: a test that needs
    the CLI brings tests/probe/fake_agy.py. A folder that holds `agy` next to other tools (~/.local/bin) gives way to
    a folder in `shadows` with links to everything else in it; where no link can be made (Windows without the
    right to), the folder is left out: there the CLI's installer gives agy a folder of its own (and run_one() moves
    %LOCALAPPDATA%, where compat.agy() finds that folder off PATH, into the test's home)."""
    out, made = [], {}
    for folder in path.split(os.pathsep):
        if not folder or not any(os.path.isfile(os.path.join(folder, n)) for n in AGY_FILES):
            out.append(folder)
            continue
        if folder not in made:
            shadow = os.path.join(shadows, str(len(made)))
            try:
                os.makedirs(shadow)
                for name in os.listdir(folder):
                    if name not in AGY_FILES:
                        src = os.path.join(folder, name)
                        os.symlink(src, os.path.join(shadow, name), target_is_directory=os.path.isdir(src))
            except (OSError, NotImplementedError):
                shadow = ""
            made[folder] = shadow
        if made[folder]:
            out.append(made[folder])
    return os.pathsep.join(out)


def run_one(name: str, path: str) -> Tuple[str, bool, float, str]:
    """One test as its own process in a throw-away home, with `path` as PATH: (name, passed, seconds, output)."""
    scratch = tempfile.mkdtemp(prefix=f"agp-{name}-")
    home = os.path.join(scratch, "home")  # each test gets its own empty home folder
    os.makedirs(os.path.join(home, ".gemini", "antigravity-plus", "state"))
    env = dict(os.environ, HOME=home, USERPROFILE=home, PATH=path, PYTHONUTF8="1", PYTHONIOENCODING="utf-8",
               PYTHONDONTWRITEBYTECODE="1", GIT_AUTHOR_NAME="Test", GIT_AUTHOR_EMAIL="test@example.com",
               GIT_COMMITTER_NAME="Test", GIT_COMMITTER_EMAIL="test@example.com", GIT_CONFIG_NOSYSTEM="1",
               AGP_UPDATE_CHECK="off", AGP_UPDATE_PANEL="off",  # no update check (network), no panel restart
               AGP_BROWSER_NO_ENSURE="1",  # no background browser hub
               AGP_CLIENT_REFRESH="off",  # no background refresh of the client snapshot (language server)
               AGP_CLIENT_CACHE=os.path.join(home, ".gemini", "antigravity-plus", "client.json"))
    if os.name == "nt":  # the rest of the home: the CLI's installer puts agy in %LOCALAPPDATA%\agy\bin, where
        env["LOCALAPPDATA"] = os.path.join(home, "AppData", "Local")  # compat.agy() also looks — hidden, as on CI
        os.makedirs(env["LOCALAPPDATA"])
    for var in ("ANTIGRAVITY_LS_ADDRESS", "ANTIGRAVITY_CSRF_TOKEN", "ANTIGRAVITY_CONVERSATION_ID", "CLAUDE_CODE_SESSION_ID",
                "ANTIGRAVITY_LS_VERSION", "ANTIGRAVITY_AGENT",  # run by an Antigravity agent: tests set what they need
                "AGP_AGY"):  # AGP_AGY: another agy for the bridge — a test that wants one sets its fake
        env.pop(var, None)
    started = time.time()
    try:
        r = subprocess.run([sys.executable, os.path.join(HERE, name + ".py"), PLUGIN, scratch], env=env,
                           capture_output=True, text=True, encoding="utf-8", errors="replace")
        return name, r.returncode == 0, time.time() - started, (r.stdout + r.stderr).strip()
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


def load_durations() -> Dict[str, float]:
    try:
        with open(DURATIONS, encoding="utf-8") as f:
            data = json.load(f)
        return {k: float(v) for k, v in data.items()} if isinstance(data, dict) else {}
    except (OSError, ValueError, TypeError):
        return {}


def save_durations(took: Dict[str, float]) -> None:
    data = load_durations()
    data.update({k: round(v, 1) for k, v in took.items()})
    try:
        tmp = DURATIONS + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(dict(sorted(data.items())), f, indent=0)
        os.replace(tmp, DURATIONS)
    except OSError:
        pass


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    ap = argparse.ArgumentParser(description="Run Antigravity Plus's offline tests.")
    ap.add_argument("-j", "--jobs", type=int, default=min(8, max(2, os.cpu_count() or 2)),
                    help="tests at once (default: the number of CPUs, 2–8; 1 = one after another)")
    ap.add_argument("names", nargs="*", help="tests to run (default: all tests/test_*.py)")
    a = ap.parse_args()
    names: List[str] = a.names or sorted(f[:-3] for f in os.listdir(HERE) if f.startswith("test_") and f.endswith(".py"))
    known = load_durations()
    size = lambda n: os.path.getsize(os.path.join(HERE, n + ".py")) if os.path.isfile(os.path.join(HERE, n + ".py")) else 0
    order = sorted(names, key=lambda n: (-known.get(n, 0.0), -size(n)))  # longest first
    jobs = max(1, a.jobs)
    failed: List[str] = []
    took: Dict[str, float] = {}
    out_lock = threading.Lock()
    started = time.time()

    def report(name: str, good: bool, secs: float, output: str) -> None:
        with out_lock:
            took[name] = secs
            print(f"{'PASS' if good else 'FAIL'}  {name}  ({secs:.1f} s)", flush=True)
            if not good:
                failed.append(name)
                print("  " + output.replace("\n", "\n  "), flush=True)

    alone = [n for n in order if os.name == "nt" and n in ALONE_ON_WINDOWS] if jobs > 1 else []
    together = [n for n in order if n not in alone]
    shadows = tempfile.mkdtemp(prefix="agp-path-")
    try:
        path = path_without_agy(os.environ.get("PATH", ""), shadows)
        if jobs == 1:
            for name in together:
                report(*run_one(name, path))
        else:
            with ThreadPoolExecutor(max_workers=jobs) as pool:
                for fut in as_completed([pool.submit(run_one, n, path) for n in together]):
                    report(*fut.result())
        for name in alone:
            report(*run_one(name, path))
    finally:
        shutil.rmtree(shadows, ignore_errors=True)
    save_durations(took)
    wall = time.time() - started
    print(f"\n{len(names) - len(failed)} of {len(names)} passed in {wall:.0f} s ({jobs} at once)"
          + (f"; failed: {', '.join(sorted(failed))}" if failed else ""))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
