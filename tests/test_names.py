"""Every script of the plugin: it parses, and no function uses a name that nothing defines (a forgotten import)."""
import ast, builtins, os, re, subprocess, symtable, sys
PLUGIN, SP = sys.argv[1], sys.argv[2]
ROOT = os.path.dirname(PLUGIN)
ok = True
def check(name, cond, detail=""):
    global ok; ok &= bool(cond); print(f"{'✅' if cond else '❌'} {name}" + (f" — {str(detail)[:900]}" if not cond and detail != "" else ""))
def undefined(path):
    """(function, name) for globals a function reads that the module never binds."""
    with open(path, encoding="utf-8") as f:
        src = f.read()
    tree = ast.parse(src, path)
    top = symtable.symtable(src, path, "exec")
    known = {s.get_name() for s in top.get_symbols() if s.is_assigned() or s.is_imported() or s.is_namespace()}
    known |= set(dir(builtins)) | {"__file__", "__name__", "__doc__"}
    known |= {n for node in ast.walk(tree) if isinstance(node, ast.Global) for n in node.names}
    out = []
    def walk(table):
        for child in table.get_children():
            out.extend((child.get_name(), s.get_name()) for s in child.get_symbols()
                       if s.is_global() and s.is_referenced() and s.get_name() not in known)
            walk(child)
    walk(top)
    return out
files = []
for base in (PLUGIN, os.path.join(ROOT, "tests"), os.path.join(ROOT, "claude-code"), ROOT):
    for folder, dirs, names in os.walk(base):
        dirs[:] = [d for d in dirs if d not in ("__pycache__", ".git", "node_modules")] if base != ROOT else []
        files += [os.path.join(folder, n) for n in names if n.endswith(".py")]
files = sorted(set(files))
problems = []
for path in files:
    try:
        problems += [f"{os.path.relpath(path, ROOT)}: {fn}() uses {name!r}, which nothing defines" for fn, name in undefined(path)]
    except SyntaxError as e:
        problems.append(f"{os.path.relpath(path, ROOT)}: {e}")
check(f"{len(files)} scripts parse and every name they use is defined", len(files) > 40 and not problems, "\n".join(problems))
probe = os.path.join(SP, "probe.py")
with open(probe, "w", encoding="utf-8") as f:
    f.write("import os\nX = 1\ndef good():\n    return os.sep, X, len('a')\ndef bad():\n    return compat.python_cmd()\n")
check("the check itself catches a forgotten import", undefined(probe) == [("bad", "compat")], undefined(probe))
# A backslash a string doesn't mean («C:\Windows» in a docstring): a warning on Python 3.12+ that ends up in the output of
# whatever runs the script (/doctor's checks failed on Windows with Python 3.14), an error in a future Python.
import warnings
noisy = []
for path in files:
    with open(path, encoding="utf-8") as f:
        src = f.read()
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        try:
            compile(src, path, "exec")
        except (SyntaxError, SyntaxWarning, DeprecationWarning) as e:
            noisy.append(f"{os.path.relpath(path, ROOT)}: {e}")
check("no script has an escape sequence Python warns about", not noisy, "\n".join(noisy))
# A pipe decoded without an encoding uses the system's code page: cp1251 on a Russian Windows can't read the UTF-8 the
# hooks print (/doctor crashed reading the guard's 🛡️). Every subprocess call that decodes text names its encoding.
def label(path):
    """A path for the report: relative to the repository when it can be (on Windows they may be on two drives)."""
    try:
        return os.path.relpath(path, ROOT)
    except ValueError:
        return path
def locale_pipes(path):
    with open(path, encoding="utf-8") as f:
        tree = ast.parse(f.read(), path)
    out = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
            continue
        if not (isinstance(node.func.value, ast.Name) and node.func.value.id == "subprocess"):
            continue
        kw = {k.arg: k.value for k in node.keywords if k.arg}
        decodes = any(isinstance(kw.get(k), ast.Constant) and kw[k].value is True for k in ("text", "universal_newlines"))
        if decodes and "encoding" not in kw:
            out.append(f"{label(path)}:{node.lineno}")
    return out
plugin_files = [p for p in files if p.startswith((PLUGIN, os.path.join(ROOT, "claude-code"))) or os.path.dirname(p) == ROOT]
pipes = [x for p in plugin_files for x in locale_pipes(p)]
check("every subprocess call that decodes text says encoding=\"utf-8\" (not the system's code page)", not pipes, pipes)
probe2 = os.path.join(SP, "probe2.py")
with open(probe2, "w", encoding="utf-8") as f:
    f.write("import subprocess\nsubprocess.run(['git'], capture_output=True, text=True)\n"
            "subprocess.run(['git'], capture_output=True, text=True, encoding='utf-8')\n")
check("the check itself catches a pipe in the code page", locale_pipes(probe2) == [f"{label(probe2)}:2"],
      locale_pipes(probe2))
# On Windows without a parent console (Claude Code / Antigravity), every console subprocess without CREATE_NO_WINDOW
# (0x08000000) flashes a visible cmd window. Every subprocess call in hooks, bridge and skills must pass
# compat.no_window() / NO_WINDOW / creationflags (or be marked `# window: wanted` for intentional GUI launches).
def windowed_subprocesses(path):
    with open(path, encoding="utf-8") as f:
        src = f.read()
    lines = src.splitlines()
    tree = ast.parse(src, path)
    out = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
            continue
        if not (isinstance(node.func.value, ast.Name) and node.func.value.id == "subprocess"
                and node.func.attr in ("run", "Popen", "check_output", "call", "check_call")):
            continue
        end = getattr(node, "end_lineno", node.lineno) or node.lineno
        if any("# window: wanted" in lines[i - 1] for i in range(node.lineno, min(end, len(lines)) + 1)):
            continue
        if any(k.arg == "creationflags" for k in node.keywords):
            continue
        ok_unpack = False
        for k in node.keywords:
            if k.arg is not None:
                continue
            expr_src = ast.get_source_segment(src, k.value) or ""
            if any(tok in expr_src for tok in ("no_window", "NO_WINDOW", "HIDE", "detach_kwargs")):
                ok_unpack = True
                break
            if isinstance(k.value, ast.Name):
                ctx = "\n".join(lines[max(0, node.lineno - 40):node.lineno])
                if any(tok in ctx for tok in ("creationflags", "no_window(", "NO_WINDOW", "0x08000000", "CREATE_NO_WINDOW")):
                    ok_unpack = True
                    break
        if not ok_unpack:
            out.append(f"{label(path)}:{node.lineno}")
    return out
def _in_no_window_scope(path):
    rel = label(path)
    return rel.startswith((
        os.path.join("antigravity-plus", "hooks") + os.sep,
        os.path.join("antigravity-plus", "skills") + os.sep,
        os.path.join("claude-code", "skills", "antigravity", "scripts") + os.sep,
    ))
win_bad = [x for p in plugin_files if _in_no_window_scope(p) for x in windowed_subprocesses(p)]
check("every subprocess call in hooks, bridge and skills hides the console window on Windows (or has # window: wanted)",
      not win_bad, win_bad)
probe3 = os.path.join(SP, "probe3.py")
with open(probe3, "w", encoding="utf-8") as f:
    f.write("import subprocess\n"
            "subprocess.run(['git'])\n"
            "subprocess.run(['git'], **compat.no_window())\n"
            "subprocess.run(['git'], creationflags=0x08000000)\n"
            "subprocess.run(['open', '-a', 'App'])  # window: wanted\n")
check("the check itself catches a subprocess call without CREATE_NO_WINDOW",
      windowed_subprocesses(probe3) == [f"{label(probe3)}:2"], windowed_subprocesses(probe3))
# DETACHED_PROCESS (0x8) ORed with CREATE_NO_WINDOW voids it: the process gets no console, and each console program it
# starts opens a window (a browser hub flashed PowerShell twice a minute). A long-lived helper takes a hidden console.
DETACHED_OR = re.compile(r"0x0*8\s*\||\|\s*0x0*8\b")
def detached_no_window(path):
    with open(path, encoding="utf-8") as f:
        return [f"{label(path)}:{i}" for i, line in enumerate(f, 1)
                if DETACHED_OR.search(line) and re.search(r"0x0*8000000|NO_WINDOW", line)]
det_bad = [x for p in plugin_files if _in_no_window_scope(p) for x in detached_no_window(p)]
check("no helper ORs DETACHED_PROCESS with CREATE_NO_WINDOW (Windows ignores the latter then)", not det_bad, det_bad)
probe4 = os.path.join(SP, "probe4.py")
with open(probe4, "w", encoding="utf-8") as f:
    f.write("flags = 0x00000008 | 0x00000200 | 0x08000000\n"
            "flags = 0x08000000 | 0x00000200\n"
            "mode = 0x00000008 if gui else 0x08000000\n")
check("the check itself catches DETACHED_PROCESS | CREATE_NO_WINDOW", detached_no_window(probe4) == [f"{label(probe4)}:1"],
      detached_no_window(probe4))
# /handoff's list of recent work: crashed with a NameError from 0.11.0 to 0.15.0 whenever there was something to list
ws = os.path.join(SP, "hf_ws"); os.makedirs(ws)
sys.path.insert(0, os.path.join(PLUGIN, "skills", "memory", "scripts")); sys.path.insert(0, os.path.join(PLUGIN, "hooks"))
import memory as memstore
folder, _store = memstore.project_dir(ws, memstore.settings())
os.makedirs(folder, exist_ok=True)
with open(os.path.join(folder, "handoff-2026-11-10-probe.md"), "w", encoding="utf-8") as f:
    f.write("---\nname: handoff-2026-11-10-probe\ndescription: Проверка списка\nmetadata:\n  type: project\n---\n# Проверка\n## Осталось\n- [ ] пункт\n")
r = subprocess.run([sys.executable, os.path.join(PLUGIN, "skills", "handoff", "scripts", "handoff.py"), "recent", "--workspace", ws],
                   capture_output=True, text=True, encoding="utf-8")
check("handoff.py recent lists a note and how to continue from it", r.returncode == 0 and "handoff-2026-11-10-probe" in r.stdout
      and "collect --conversation" in r.stdout and "Traceback" not in r.stderr, r.stdout[-300:] + r.stderr[-400:])
print("ALL OK" if ok else "FAILURES")
sys.exit(0 if ok else 1)
