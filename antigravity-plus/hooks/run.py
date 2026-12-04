#!/usr/bin/env python3
"""Starts a hook from its module: `python3 hooks/run.py guard` runs `guard.main()`.

Python compiles the file it is started with on every run and never caches it, while a module it imports comes from
the bytecode cache. guard.py is ~3,000 lines and runs before every tool call: started as a script, it was compiled
again each time (~15 ms of its ~70). hooks.json starts it through here; `python3 hooks/guard.py …` still works the
same (the user's `--test`, the tests). Only the hooks named below can be started.
"""
import os
import sys

HOOKS = ("guard", "instructions", "stop", "session_start", "check_edit", "memory_sync", "mcp_call")

if __name__ == "__main__":
    name = sys.argv.pop(1) if len(sys.argv) > 1 else ""
    if name not in HOOKS:
        sys.stderr.write(f"run.py: unknown hook {name!r} (one of: {', '.join(HOOKS)})\n")
        sys.exit(2)
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    __import__(name).main()
