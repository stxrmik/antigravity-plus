#!/usr/bin/env python3
"""Antigravity Plus — SessionStart hook.

Injects a compact snapshot at the start of every conversation, like Claude Code's gitStatus block:
  * git: branch, default branch, ahead/behind, short status, recent commits;
  * project rules: which of AGENTS.md / GEMINI.md exist;
  * project setup the main agent does on its own (autoSetup): create a git repository with /git-init before the
    first change, and run /init when real work starts in a project without rules — with the exact commands;
  * memory: personal and project auto-memory (skills/memory/scripts/memory.py — shared with Claude Code);
  * terminal sandbox: the commands this project needed BypassSandbox for, while the sandbox is on (hooks/speed.py);
  * full access for the project, and Bypass Mode when the user has it on (hooks/conversation.py);
  * updates (skills/update/scripts/update.py): starts the daily check for a new release in the background and tells
    the main agent about one at most once a day, so it tells the user and offers /update;
  * Claude Code bridge (Antigravity doesn't load these natively): CLAUDE.md / CLAUDE.local.md with their
    @path imports, .claude/rules (always-on inlined, path-scoped listed), ~/.claude/CLAUDE.md, and pointers to
    .claude/commands, .claude/skills and .claude/agents.

Contract: JSON on stdin (conversationId, workspacePaths, …) → JSON on stdout
({"injectSteps": [{"systemMessage": {"systemMessage": "…"}}]} or {}). Never fails loudly.
Stdlib only, Python 3.8+.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import unquote, urlparse

import compat
import conversation as conv

PLUGIN = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

MAX_WORKSPACES = 3
MAX_STATUS_LINES = 25
MAX_COMMITS = 5
MAX_LISTED = 20
CLAUDE_MD_LIMIT = 8000   # chars of CLAUDE.md inlined per file
IMPORT_LIMIT = 8000      # chars of files CLAUDE.md pulls in with @path, per CLAUDE.md
RULES_LIMIT = 5000       # chars of always-on .claude/rules inlined
USER_CLAUDE_LIMIT = 6000 # chars of ~/.claude/CLAUDE.md
TOTAL_LIMIT = 48000      # hard cap for the whole injected message; the Claude Code part is cut first
IMPORT = re.compile(r"(?<![\w`@/.])@((?:~/|\.{1,2}/|/)?[\w.-][\w./-]*)")
CODE = re.compile(r"```.*?```|`[^`\n]*`", re.S)


def git(args: List[str], cwd: str, timeout: float = 4.0) -> Optional[str]:
    try:
        r = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, encoding="utf-8", errors="replace",
                           timeout=timeout, **compat.no_window())
    except (OSError, subprocess.TimeoutExpired):
        return None
    return r.stdout.rstrip("\n") if r.returncode == 0 else None


def to_path(p: str) -> str:
    if not p.startswith("file://"):
        return os.path.expanduser(p)
    path = unquote(urlparse(p).path)
    if re.match(r"^/[A-Za-z]:", path):
        path = path[1:]
    return os.path.normpath(path) if compat.WINDOWS else path


def read_text(path: str, limit: int) -> str:
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read(limit + 1)
    except OSError:
        return ""


def frontmatter_field(text: str, key: str) -> str:
    m = re.match(r"^---\s*\n(.*?)\n---", text, re.S)
    if not m:
        return ""
    fm = m.group(1)
    hit = re.search(rf"^{key}:[ \t]*(>-?|\|-?)?[ \t]*(.*)$", fm, re.M)
    if not hit:
        return ""
    if hit.group(1):  # folded / literal block: take the indented lines that follow
        rest = fm[hit.end():].splitlines()
        lines = []
        for ln in rest:
            if ln.startswith((" ", "\t")):
                lines.append(ln.strip())
            elif ln.strip():
                break
        return " ".join(lines)
    return hit.group(2).strip().strip("'\"")


def one_line(text: str, n: int = 110) -> str:
    t = re.sub(r"\s+", " ", text).strip()
    return t if len(t) <= n else t[: n - 1] + "…"


def describe(path: str) -> str:
    text = read_text(path, 4000)
    desc = frontmatter_field(text, "description")
    if not desc:
        body = re.sub(r"^---\s*\n.*?\n---\s*\n", "", text, flags=re.S)
        for ln in body.splitlines():
            ln = ln.strip().lstrip("#").strip()
            if ln:
                desc = ln
                break
    return one_line(desc) if desc else ""


def git_block(ws: str) -> List[str]:
    top = git(["rev-parse", "--show-toplevel"], ws)
    if top is None:
        return ["Git: not a git repository."]
    out = []
    branch = git(["branch", "--show-current"], top) or ""
    if not branch:
        head = git(["rev-parse", "--short", "HEAD"], top)
        branch = f"(detached at {head})" if head else "(no commits yet)"
    default = git(["symbolic-ref", "--quiet", "--short", "refs/remotes/origin/HEAD"], top) or ""
    if default.startswith("origin/"):
        default = default[len("origin/"):]
    if not default:
        for cand in ("main", "master", "develop"):
            if git(["rev-parse", "--verify", "--quiet", f"refs/heads/{cand}"], top) is not None:
                default = cand
                break
    line = f"Git: branch `{branch}`"
    if default:
        line += f" · default branch `{default}` (usually the PR base)"
    upstream = git(["rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{u}"], top)
    if upstream:
        counts = git(["rev-list", "--left-right", "--count", f"{upstream}...HEAD"], top)
        if counts and len(counts.split()) == 2:
            behind, ahead = counts.split()
            line += f" · vs `{upstream}`: ahead {ahead}, behind {behind}"
    elif not branch.startswith("("):
        line += " · not pushed (no upstream)"
    out.append(line)
    try:
        import gitcheck
        left = gitcheck.unfinished(top)
        if left:  # found before any work starts: say whose it is likely to be, never fix it silently
            out.append("⚠ Unfinished git work from before this conversation: " + gitcheck.describe(left)
                       + " It isn't yours: ask the user before finishing or undoing it, unless the request is about it.")
    except Exception as e:  # the snapshot must come through anyway
        print(f"session_start: gitcheck: {e}", file=sys.stderr)

    status = git(["status", "--porcelain=v1", "--untracked-files=normal"], top, timeout=6.0)
    if status is None:
        out.append("Status: (git status failed or timed out)")
    elif not status.strip():
        out.append("Status: clean")
    else:
        lines = status.splitlines()
        out.append(f"Status ({len(lines)} changed):")
        out.extend("  " + ln for ln in lines[:MAX_STATUS_LINES])
        if len(lines) > MAX_STATUS_LINES:
            out.append(f"  … +{len(lines) - MAX_STATUS_LINES} more (run `git status`)")

    log = git(["log", "-n", str(MAX_COMMITS), "--pretty=format:%h %s (%cr)"], top)
    if log:
        out.append("Recent commits:")
        out.extend("  " + ln for ln in log.splitlines())
    if top != ws:
        out.append(f"Repo root: {top}")
    return out


def same_file(a: str, b: str) -> bool:
    try:
        if os.path.samefile(a, b):
            return True
        return read_text(a, 200000).strip() == read_text(b, 200000).strip()
    except OSError:
        return False


RULE_FILE_LIMIT = 24000      # Antigravity's per-file limit for an inline rules file (bytes)
RULES_TOKEN_BUDGET = 20000   # its `rules-token-budget`, shared by every rules file it loads (doctor.py has the same)
PLUGIN_NAME = "antigravity-plus"
PLUGIN_RULES_TOKENS = "12.8k"  # what Antigravity counts for this plugin's own rule files


def _estimate_rule_tokens(text: str) -> float:
    """Same estimate as skills/doctor/scripts/doctor.py `_estimate_rule_tokens` (tests/test_setup.py compares them)."""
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
    """The rule files Antigravity loads inline: every installed plugin's rules/*.md (this plugin's own from its
    source folder when it isn't installed), the global AGENTS.md / GEMINI.md, and the project's. As doctor.py."""
    paths: List[str] = []
    plugins_dir = os.path.expanduser("~/.gemini/config/plugins")
    has_self = False
    if os.path.isdir(plugins_dir):
        for name in sorted(os.listdir(plugins_dir)):
            rdir = os.path.join(plugins_dir, name, "rules")
            if os.path.isdir(rdir):
                if name == PLUGIN_NAME:
                    has_self = True
                paths += [os.path.join(rdir, fn) for fn in sorted(os.listdir(rdir)) if fn.endswith(".md")]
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
    """Estimated tokens of all inline rules (always_on only, each wrapped in <RULE[path]> like Antigravity does)."""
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


def _rules_note(root: str, found: Dict[str, str], native: List[str]) -> str:
    """One line when Antigravity may leave the project's AGENTS.md / GEMINI.md out of the inline rules (its own
    message then says «…exceeded the rules token budget and were excluded from inline injection»): the sizes and
    the command that reads them. Empty when they fit."""
    sizes: Dict[str, int] = {}
    for n in native:
        try:
            sizes[n] = os.path.getsize(found[n])
        except OSError:
            continue
    over_file = any(sz > RULE_FILE_LIMIT for sz in sizes.values())
    est = _combined_rule_tokens(root)
    if not (over_file or est > RULES_TOKEN_BUDGET):
        return ""
    names = ", ".join(f"`{n}` ({sizes[n]:,} bytes)" if n in sizes else f"`{n}`" for n in native)
    reads = ", ".join(f"`read_file {found[n]}`" for n in native)
    return (f"Project rules: {names} — Antigravity may leave {'it' if len(native) == 1 else 'them'} out of the inline "
            f"rules ({RULE_FILE_LIMIT:,}-byte limit per file; {RULES_TOKEN_BUDGET:,}-token budget shared with the "
            f"plugin's own rule files, which Antigravity counts at ~{PLUGIN_RULES_TOKENS} tokens; estimated total "
            f"≈{est:,}). If its rules aren't in your context, read {'it' if len(native) == 1 else 'them'}: {reads}.")


def project_files(ws: str, top: Optional[str]) -> Tuple[List[str], List[str]]:
    """(summary lines, Claude Code bridge lines) for the workspace's instruction files."""
    roots = [ws] + ([top] if top and top != ws else [])
    found: Dict[str, str] = {}
    for r in roots:
        for name in ("AGENTS.md", "GEMINI.md", "CLAUDE.md", "CLAUDE.local.md"):
            p = os.path.join(r, name)
            if name not in found and os.path.isfile(p):
                found[name] = p

    summary: List[str] = []
    native = [n for n in ("AGENTS.md", "GEMINI.md") if n in found]
    if native:
        summary.append(_rules_note(top or ws, found, native)
                       or "Project rules: " + ", ".join(f"`{n}`" for n in native) + " (loaded by Antigravity).")
    elif "CLAUDE.md" in found or "CLAUDE.local.md" in found:
        summary.append("Project rules: Claude Code's CLAUDE.md (below); no AGENTS.md.")
    else:
        summary.append("Project rules: none yet (no AGENTS.md).")

    bridge: List[str] = []
    skip = [found[n] for n in native]
    for name in ("CLAUDE.md", "CLAUDE.local.md"):
        p = found.get(name)
        if not p:
            continue
        if any(same_file(p, s) for s in skip):
            summary.append(f"`{name}` is the same as {native[0]} — already loaded.")
            continue
        text = read_text(p, CLAUDE_MD_LIMIT)
        if not text.strip():
            continue
        kind = "personal, not committed" if name == "CLAUDE.local.md" else "team project rules"
        bridge.append(f"\n### {name} ({kind}, written for Claude Code — follow it as project rules)")
        bridge.append(f"Path: {p}")
        bridge.append(text[:CLAUDE_MD_LIMIT].rstrip())
        if len(text) > CLAUDE_MD_LIMIT:
            bridge.append(f"… [truncated — read the rest of {p}]")
        bridge.extend(claude_imports(text, os.path.dirname(p), skip, [IMPORT_LIMIT], {p}))

    claude_dir = next((os.path.join(r, ".claude") for r in roots if os.path.isdir(os.path.join(r, ".claude"))), None)
    if claude_dir:
        bridge.extend(claude_rules(claude_dir))
        bridge.extend(claude_assets(claude_dir))
    return summary, bridge


def claude_imports(text: str, base: str, skip: List[str], budget: List[int], seen: set, depth: int = 0) -> List[str]:
    """Files a CLAUDE.md pulls in with Claude Code's `@path` import syntax (not inside code), up to 3 levels deep."""
    out: List[str] = []
    for ref in IMPORT.findall(CODE.sub("", text)):
        p = os.path.normpath(os.path.expanduser(ref) if ref.startswith("~/") else os.path.join(base, ref))
        if p in seen or not os.path.isfile(p):
            continue
        seen.add(p)
        if any(same_file(p, s) for s in skip):
            out.append(f"(imports `@{ref}` — already loaded by Antigravity)")
            continue
        if budget[0] <= 0:
            out.append(f"(imports `@{ref}` → {p} — not inlined; read it when relevant)")
            continue
        body = read_text(p, budget[0])
        out.append(f"\n#### @{ref} (imported from Claude Code memory → {p})")
        out.append(body[:budget[0]].rstrip())
        if len(body) > budget[0]:
            out.append(f"… [truncated — read the rest of {p}]")
        budget[0] -= len(body)
        if depth < 2:
            out.extend(claude_imports(body, os.path.dirname(p), skip, budget, seen, depth + 1))
    return out


def fm_list(text: str, key: str) -> List[str]:
    """A list value from YAML frontmatter: `key: [a, b]`, `key: a` or `key:` followed by `- a` lines."""
    m = re.match(r"^---\s*\n(.*?)\n---", text, re.S)
    hit = re.search(rf"^{key}:[ \t]*(.*)$", m.group(1), re.M) if m else None
    if not hit:
        return []
    val = hit.group(1).strip()
    if val:
        return [v.strip().strip("'\"") for v in val.strip("[]").split(",") if v.strip()]
    items = []
    for ln in m.group(1)[hit.end():].splitlines()[1:]:
        mm = re.match(r"^\s+-\s*(.+)$", ln)
        if not mm:
            break
        items.append(mm.group(1).strip().strip("'\""))
    return items


def claude_rules(d: str) -> List[str]:
    """Claude Code's .claude/rules: rules without `paths:` are always on (inlined), the rest are path-scoped."""
    rd = os.path.join(d, "rules")
    always, scoped = [], []
    for dp, dns, fns in os.walk(rd):
        dns.sort()
        for fn in sorted(fns):
            if fn.endswith(".md"):
                p = os.path.join(dp, fn)
                text = read_text(p, 12000)
                paths = fm_list(text, "paths")
                (scoped if paths else always).append((p, text, paths))
    out: List[str] = []
    budget = RULES_LIMIT
    if always:
        out.append("\nClaude Code rules (.claude/rules, always on — follow them as project rules):")
        for p, text, _ in always:
            body = re.sub(r"^---\s*\n.*?\n---\s*\n", "", text, flags=re.S).strip()
            if budget > 0 and body:
                out.append(f"#### {os.path.relpath(p, rd)}")
                out.append(body[:budget])
                budget -= len(body)
            else:
                out.append(f"  - {p} — read it")
    if scoped:
        out.append("\nClaude Code path-scoped rules (.claude/rules) — before working on files matching the globs, "
                   "read the rule file and follow it:")
        for p, _text, paths in scoped[:MAX_LISTED]:
            out.append(f"  - {p} → {', '.join(paths)}")
    return out


def claude_assets(d: str) -> List[str]:
    out: List[str] = []
    cmds_dir = os.path.join(d, "commands")
    cmds = []
    if os.path.isdir(cmds_dir):
        for dp, _dns, fns in os.walk(cmds_dir):
            for fn in sorted(fns):
                if fn.endswith(".md"):
                    rel = os.path.relpath(os.path.join(dp, fn), cmds_dir)[:-3].replace(os.sep, ":")
                    cmds.append((rel, os.path.join(dp, fn)))
    if cmds:
        out.append("\nClaude Code slash commands (.claude/commands) — when the user types `/<name>` or asks for one "
                   "and no Antigravity skill matches, read the file and follow it ($ARGUMENTS = the user's arguments):")
        for name, p in cmds[:MAX_LISTED]:
            desc = describe(p)
            out.append(f"  - /{name} → {p}" + (f" — {desc}" if desc else ""))
        if len(cmds) > MAX_LISTED:
            out.append(f"  … +{len(cmds) - MAX_LISTED} more in {cmds_dir}")

    skills_dir = os.path.join(d, "skills")
    skills = []
    if os.path.isdir(skills_dir):
        for name in sorted(os.listdir(skills_dir)):
            p = os.path.join(skills_dir, name, "SKILL.md")
            if os.path.isfile(p):
                skills.append((name, p))
    if skills:
        out.append("\nClaude Code skills (.claude/skills, same SKILL.md format) — read the file when its description fits the task:")
        for name, p in skills[:MAX_LISTED]:
            desc = describe(p)
            out.append(f"  - {name} → {p}" + (f" — {desc}" if desc else ""))

    agents_dir = os.path.join(d, "agents")
    agents = []
    if os.path.isdir(agents_dir):
        for fn in sorted(os.listdir(agents_dir)):
            if fn.endswith(".md"):
                agents.append((fn[:-3], os.path.join(agents_dir, fn)))
    if agents:
        out.append("\nClaude Code subagents (.claude/agents) — to use one, invoke a subagent and give it that file's body as its instructions:")
        for name, p in agents[:MAX_LISTED]:
            desc = describe(p)
            out.append(f"  - {name} → {p}" + (f" — {desc}" if desc else ""))
    return out


def user_claude_md() -> List[str]:
    p = os.path.expanduser("~/.claude/CLAUDE.md")
    text = read_text(p, USER_CLAUDE_LIMIT)
    if not text.strip():
        return []
    out = ["\n## ~/.claude/CLAUDE.md (the user's personal Claude Code instructions — follow them in every project)",
           text[:USER_CLAUDE_LIMIT].rstrip()]
    if len(text) > USER_CLAUDE_LIMIT:
        out.append(f"… [truncated — read the rest of {p}]")
    out.extend(claude_imports(text, os.path.dirname(p), [], [IMPORT_LIMIT], {p}))
    return out


def setup_hints(ws: str, top: Optional[str]) -> List[str]:
    """For the main agent: project setup it does on its own (autoSetup) — a git repository and AGENTS.md."""
    try:
        sys.path.insert(0, os.path.join(PLUGIN, "skills", "memory", "scripts"))
        import memory as memstore
        if not memstore.settings().get("autoSetup", True):
            return []
    except Exception:
        pass
    out = []
    script = os.path.join(PLUGIN, "skills", "git-init", "scripts", "repo_init.py")
    repo_init = None
    try:
        if os.path.isfile(script):  # the git module may not be installed: then only the /init hint
            sys.path.insert(0, os.path.dirname(script))
            import repo_init
            if repo_init.place_refusal(os.path.realpath(ws)):
                return []  # the home folder, ~/Downloads and the like: not one project
    except Exception as e:
        print(f"session_start: setup: {e}", file=sys.stderr)
        return []
    if not top and repo_init:
        if not repo_init.refusal(ws):
            out.append("No git repository yet. Before your first change here, run this command yourself (a "
                       f"run_command call; no need to ask): `{compat.python_cmd()} \"{script}\" --path \"{ws}\"`. It adds a safe "
                       ".gitignore and commits the current state, without secrets. Then go on with the task in the same "
                       "turn, and mention the repository in your final report.")
    roots = [ws] + ([top] if top and top != ws else [])
    if not any(os.path.isfile(os.path.join(r, n)) for r in roots for n in ("AGENTS.md", "GEMINI.md", "CLAUDE.md")):
        out.append("No project rules yet. When you start real work here (you'll change files, not just answer), run "
                   f"/init yourself: read_file \"{os.path.join(PLUGIN, 'skills', 'init', 'SKILL.md')}\" and follow "
                   "«When you run it on your own». In a new or empty project, do it after the first working version. "
                   "Don't stop to announce it: do it and keep working.")
    return out


def memory_section(paths: List[str], tops: Dict[str, str], query: str = "") -> List[str]:
    try:
        sys.path.insert(0, os.path.join(PLUGIN, "skills", "memory", "scripts"))
        import memory as memstore
        return memstore.session_block(paths, tops, query)
    except Exception as e:  # memory is optional; never lose the rest of the context
        print(f"session_start: memory: {e}", file=sys.stderr)
        return []


def recent_section(ws: str, top: Optional[str], cid: Optional[str]) -> List[str]:
    try:
        sys.path.insert(0, os.path.join(PLUGIN, "skills", "handoff", "scripts"))
        import handoff
        return handoff.recent_block(ws, top, cid)
    except Exception as e:  # optional, like memory
        print(f"session_start: recent: {e}", file=sys.stderr)
        return []


def mobile_section(ws: str) -> List[str]:
    """A mobile app in the workspace: the commands that run it on a simulator or an emulator (skill /mobile)."""
    try:
        sys.path.insert(0, os.path.join(PLUGIN, "skills", "mobile", "scripts"))
        import mobile
        return mobile.session_lines(ws)
    except Exception as e:  # optional, like memory
        print(f"session_start: mobile: {e}", file=sys.stderr)
        return []


def lsp_section(ws: str) -> List[str]:
    """Languages here that a language server covers, and the exact lsp.py commands (skill /lsp)."""
    if not os.path.isfile(os.path.join(PLUGIN, "skills", "lsp", "SKILL.md")):
        return []  # the module isn't installed
    try:
        sys.path.insert(0, os.path.join(PLUGIN, "skills", "lsp", "scripts"))
        import lsp
        return lsp.session_lines(ws)
    except Exception as e:  # optional, like memory
        print(f"session_start: lsp: {e}", file=sys.stderr)
        return []


def ci_section(ws: str) -> List[str]:
    """CI workflows in the workspace: the exact `ci.py watch` command after pushing or opening a PR (skill /ci)."""
    try:
        sys.path.insert(0, os.path.join(PLUGIN, "skills", "ci", "scripts"))
        import ci
        return ci.session_lines(ws)
    except Exception as e:  # optional, like memory
        print(f"session_start: ci: {e}", file=sys.stderr)
        return []


def browser_section(spawn_ensure: bool = True) -> List[str]:
    """Chrome browser hub (skill /browser): spawn `browser.py ensure` detached (< 50 ms) whenever the browser
    module is installed, and emit one summary line if any browsers are paired."""
    script = os.path.join(PLUGIN, "skills", "browser", "scripts", "browser.py")
    if not (os.path.isfile(os.path.join(PLUGIN, "skills", "browser", "SKILL.md")) and os.path.isfile(script)):
        return []
    # Start hub detached without blocking SessionStart (even before any browser is paired, so Chrome can auto-discover it)
    if spawn_ensure and os.environ.get("AGP_BROWSER_NO_ENSURE") != "1":
        try:
            kw: dict = {
                "cwd": os.path.expanduser("~"),
                "stdin": subprocess.DEVNULL,
                "stdout": subprocess.DEVNULL,
                "stderr": subprocess.DEVNULL,
                "close_fds": True,
            }
            if compat.WINDOWS:
                kw["creationflags"] = 0x00000200 | 0x08000000  # own group, hidden console (no DETACHED_PROCESS)
            else:
                kw["start_new_session"] = True
            subprocess.Popen([sys.executable, script, "ensure"], **kw)
        except OSError:
            pass
    paired_path = os.path.join(os.path.expanduser("~"), ".gemini", "antigravity-plus", "browser", "paired.json")
    try:
        with open(paired_path, encoding="utf-8") as f:
            raw = json.load(f)
    except (OSError, ValueError):
        return []
    items = raw.get("browsers") if isinstance(raw, dict) else (raw if isinstance(raw, list) else [])
    browsers = [b for b in (items or []) if isinstance(b, dict) and b.get("id")]
    if not browsers:
        return []
    parts: List[str] = []
    for b in sorted(browsers, key=lambda x: str(x.get("id", ""))):
        bid = str(b.get("id", "?"))
        name = str(b.get("name") or "Chrome")
        ip = str(b.get("last_ip") or "")
        where = b.get("where")  # the hub knows this computer's own LAN addresses; old entries: loopback only
        is_loc = where == "local" if where in ("local", "remote") else (
            not ip or ip in ("127.0.0.1", "::1") or ip.startswith("127."))
        if is_loc:
            parts.append(f'{bid} local Chrome "{name}"')
        else:
            parts.append(f'{bid} remote "{name}" {ip}')
    return [f"Browsers: {', '.join(parts)} — browser_list/browser_page/browser_act"]


def is_subagent(payload: dict) -> bool:
    """A subagent's transcript has no user message: its first step is this hook's own message, while a
    conversation the user started already holds the user's request as step 0 when the hook runs. Antigravity 2.34+
    also sets parentConversationId on subagent hook payloads."""
    parent = payload.get("parentConversationId")
    own = payload.get("conversationId")
    if isinstance(parent, str) and parent.strip() and parent.strip() != (own.strip() if isinstance(own, str) else None):
        return True  # (a parent equal to the conversation's own id is no parent: a main conversation)
    if isinstance(payload.get("lastUserInput"), str) and payload["lastUserInput"].strip():
        return False
    tp = conv.transcript_path(payload)
    if not tp:
        return bool(payload.get("conversationId"))
    try:
        with open(tp, "rb") as f:
            return b'"USER_INPUT"' not in f.read(65536)
    except OSError:
        return False


def _build_with_notices(payload: dict) -> Tuple[str, List[str]]:
    paths = []
    for p in payload.get("workspacePaths") or []:
        if isinstance(p, str) and p:
            path = to_path(p)
            if os.path.isdir(path) and path not in paths:
                paths.append(path)
    if not paths:
        return "", []
    paths = paths[:MAX_WORKSPACES]
    sub = is_subagent(payload)
    st = conv.load(payload) if not sub else None
    # a task from Claude Code (claude-code/skills/antigravity): no project setup, CI or recent-conversations blocks
    handed = not sub and conv.delegated(st, payload)
    head = ["<antigravity_plus_session_context>",
            "Snapshot taken when this conversation started (Antigravity Plus). It does not update — "
            "re-run git commands when you need the current state."]
    if compat.python_cmd() != "python3":  # Windows: the plugin's instructions say python3
        head.append(f"Python on this computer: `{compat.python_cmd()}` — use it wherever the plugin's instructions "
                    "and skills say `python3`.")
    bridge: List[str] = []
    tops: Dict[str, str] = {}
    notices: List[str] = []
    for ws in paths:
        top = git(["rev-parse", "--show-toplevel"], ws)
        if top:
            tops[ws] = top
        head.append(f"\n## Workspace: {ws}")
        head.extend(git_block(ws))
        summary, claude = project_files(ws, top)
        head.extend(summary)
        try:
            import speed
            head.extend(speed.sandbox_lines(os.path.realpath(ws)))
        except Exception as e:  # the session context must come through anyway
            print(f"session_start: sandbox: {e}", file=sys.stderr)
        head.extend(mobile_section(ws))
        head.extend(lsp_section(ws))
        if not sub and not handed:
            head.extend(ci_section(ws))
            head.extend(setup_hints(ws, top))
        since = conv._project_grant(os.path.realpath(ws), None)
        if since and not sub:
            head.append(f"Full access: ON for this project since {since} — the user allowed you to run every plugin "
                        "command yourself without asking (rules: \"Full access\"). Revoked by «верни вопросы».")
        bypass = conv.bypass_record()
        if bypass.get("on") is True and not sub:
            head.append(f"Bypass Mode: ON since {bypass.get('since') or '?'} — the user turned permission prompts off for "
                        "every conversation: Antigravity Plus approves your commands and edits itself and asks the user "
                        "only before system-level actions (rules: \"Bypass Mode\"). The user turns it off with «/bypass off».")
        if not sub and not handed:
            head.extend(recent_section(ws, top, payload.get("conversationId")))
        if claude:
            bridge.append(f"\n## Claude Code files in {top or ws}")
            bridge.extend(claude)
    head.extend(browser_section(spawn_ensure=not sub))
    try:  # updates (skills/update): the daily check runs in a process of its own; a new release is told once a day
        sys.path.insert(0, os.path.join(PLUGIN, "skills", "update", "scripts"))
        import update
        update.spawn_background()
        lines = update.notice(sub or handed)
        if lines:
            head.append("\n## Antigravity Plus")
            head.extend(lines)
            if not (sub or handed) and any(ln.startswith("Update:") for ln in lines):
                m = re.search(r"Antigravity Plus\s+(\d+\.\d+(?:\.\d+)*)", " ".join(lines))
                ver = f" {m.group(1)}" if m else ""
                notices.append(f"📦 **Доступно обновление Antigravity Plus{ver}** — напишите `/update` в чате "
                               "(установка и откат в один шаг).")
    except Exception as e:  # the session context must come through anyway
        print(f"session_start: update: {e}", file=sys.stderr)
    if not sub:  # models, windows and the version from Antigravity itself (hooks/client.py): a detached refresh
        try:
            import client
            client.background()
        except Exception as e:  # never in the way of the session context
            print(f"session_start: client: {e}", file=sys.stderr)
    bridge.extend(user_claude_md())
    query = (st["users"][0]["text"] if st and st["users"] else "") or str(payload.get("lastUserInput") or "")
    memory = [] if sub else memory_section(paths, tops, query)  # subagents don't talk to the user or write memory

    core, mem, extra = "\n".join(head), "\n".join(memory), "\n".join(bridge)
    room = TOTAL_LIMIT - len(core) - len(mem) - 200
    if len(extra) > room:
        extra = extra[:max(room, 0)] + "\n… [Claude Code files truncated — read them directly]"
    msg = "\n".join(x for x in (core, extra, mem) if x) + "\n</antigravity_plus_session_context>"
    if len(msg) > TOTAL_LIMIT + 400:
        msg = msg[:TOTAL_LIMIT] + "\n… [session context truncated]\n</antigravity_plus_session_context>"
    conv.prune_states()
    return msg, notices


def build(payload: dict) -> str:
    return _build_with_notices(payload)[0]


def main() -> None:
    try:
        payload = json.loads(sys.stdin.read() or "{}")
    except ValueError:
        payload = {}
    try:
        msg, notices = _build_with_notices(payload if isinstance(payload, dict) else {})
    except Exception as e:  # a hook must never break the session
        msg, notices = "", []
        print(f"session_start: {e}", file=sys.stderr)
    if msg:
        steps: List[Dict[str, Any]] = [{"systemMessage": {"systemMessage": msg}}]
        if notices and conv.ui_notices_enabled():
            for md in notices:
                steps.append({"systemMessage": {"systemMessage": "", "metadata": {"user_markdown": md}}})
        out = {"injectSteps": steps}
    else:
        out = {}
    sys.stdout.write(json.dumps(out, ensure_ascii=False))


if __name__ == "__main__":
    main()
