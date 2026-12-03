"""Offline tests for per-site chat workspaces (agchat.py + browser.py chat op routing).

Runs with an isolated temp HOME (via tests/run_tests.py). Covers site_key(), folder + AGENTS.md
creation, workspace allowlist, legacy threads, sites counts, clear_site / clear_sites (Desktop
DeleteCascadeTrajectory + DeleteProject RPCs, CLI agy conversations clean --yes, active-turn
cancel, keeping user-project conversations), path-escape / symlink / Windows junction safety,
and WebSocket routing in browser.py.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time

PLUGIN, SP = sys.argv[1], sys.argv[2]
SCRIPTS = os.path.join(PLUGIN, "skills", "browser", "scripts")
HOOKS = os.path.join(PLUGIN, "hooks")
sys.path.insert(0, SCRIPTS)
sys.path.insert(0, HOOKS)

import agchat  # noqa: E402
import browser as B  # noqa: E402

ok = True


def check(name: str, cond: bool, detail: object = "") -> None:
    global ok
    ok &= bool(cond)
    print(f"{'✅' if cond else '❌'} {name}" + ("" if cond else f" → {str(detail)[:900]}"))


def _make_dir_link(link_path: str, target_path: str) -> bool:
    """Create a directory symlink or (on Windows) an NTFS directory junction."""
    if os.name == "nt":
        r = subprocess.run(
            ["cmd", "/c", "mklink", "/J", link_path, target_path],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        return r.returncode == 0 and os.path.lexists(link_path)
    try:
        os.symlink(target_path, link_path, target_is_directory=True)
        return True
    except OSError:
        return False


# ── 1. site_key() contract ──

idn_key = agchat.site_key("https://мойсайт.рф/")
long_host = "a" * 110 + ".example.com"
long_key = agchat.site_key(f"https://{long_host}/page")

site_cases = [
    ("https://www.Example.com:8443/a", "example.com"),
    ("http://127.0.0.1:8799/", "127.0.0.1"),
    ("http://127.0.0.1:3000/", "127.0.0.1"),
    ("http://localhost:3000/", "localhost"),
    ("http://[::1]:3000/", "ipv6---1"),
    ("http://[fe80::1]/", "ipv6-fe80--1"),
    ("file:///C:/a.html", "local-files"),
    ("chrome://extensions", "other"),
    ("..", "other"),
    ("", "other"),
    (None, "other"),
    ("javascript:alert(1)", "other"),
    ("https://www.www.example.com/", "www.example.com"),
    ("wss://Example.Org:9000/ws", "example.org"),
    ("ftp://files.example.net/pub", "files.example.net"),
    ("https://../escape", "other"),
]
for url, want in site_cases:
    got = agchat.site_key(url)
    check(f"site_key({url!r}) == {want!r}", got == want, got)

check("site_key(IDN) produces punycode", idn_key.startswith("xn--") and ".xn--" in idn_key, idn_key)
check("site_key truncates >100 chars cleanly", 0 < len(long_key) <= 100 and not long_key.endswith((".", "-")), long_key)


# ── 2. Folder creation, AGENTS.md, workspace allowlist, sites counts, clear_site/clear_sites ──

sites_root = os.path.join(SP, "browser-sites")
chats_path = os.path.join(SP, "chats.json")
user_proj = os.path.join(SP, "user-project")
arbitrary_dir = os.path.join(SP, "arbitrary-secret-dir")
os.makedirs(user_proj, exist_ok=True)
os.makedirs(arbitrary_dir, exist_ok=True)

rpc_calls: list[tuple[str, dict]] = []
registered_projects: list[dict] = [
    {"id": "proj-user-1", "name": "UserApp", "roots": [os.path.realpath(user_proj)]},
]


class _FakeDelegate:
    @staticmethod
    def projects():
        return list(registered_projects)

    @staticmethod
    def discover():
        return object()

    @staticmethod
    def rpc(_ls, method, body, timeout=15):
        rpc_calls.append((method, dict(body)))
        return {}


orig_load_delegate = agchat.load_delegate
agchat.load_delegate = lambda: _FakeDelegate  # type: ignore[assignment]

driver_calls: list[dict] = []
conv_counter = [0]


def _fake_driver(thread, prompt, user_text, workspace, model, via, conversation_id, cancel_event, emit, set_meta):
    conv_counter[0] += 1
    cid = conversation_id or f"cid-{conv_counter[0]}"
    used_via = via if via in ("desktop", "cli") else "desktop"
    driver_calls.append({"thread": thread, "workspace": workspace, "cid": cid, "via": used_via, "text": user_text})
    set_meta(cid, used_via, model)
    emit({"event": "started", "conversation_id": cid, "via": used_via, "model": model})
    if user_text == "WAIT_RUNNING":
        emit({"event": "step", "kind": "command", "summary": "running", "status": "running"})
        cancel_event.wait(timeout=5.0)
        return
    emit({"event": "message", "role": "agent", "text": f"OK: {user_text}", "final": True})
    emit({"event": "done", "summary": f"OK: {user_text}"})


def _send_and_wait(cm: agchat.ChatManager, msg: dict, timeout: float = 5.0) -> tuple[str, list[dict]]:
    evs: list[dict] = []
    done = threading.Event()

    def _emit(e: dict) -> None:
        evs.append(e)
        if e.get("event") in ("done", "error"):
            done.set()

    tid = cm.send(msg, {"id": "b1", "name": "Chrome", "where": "local"}, _emit)
    done.wait(timeout=timeout)
    return tid, evs


agchat.set_test_driver(_fake_driver)
try:
    cm = agchat.ChatManager(chats_path=chats_path, sites_root=sites_root)

    # meta() includes sites_root and offered project
    m0 = cm.meta()
    check("meta() includes sites_root and offered project",
          m0.get("sites_root") == sites_root
          and any(os.path.normcase(w["path"]) == os.path.normcase(os.path.realpath(user_proj))
                  for w in m0.get("workspaces") or []),
          m0)

    # First send for site A ("site" / empty workspace) creates folder + AGENTS.md
    tid_a1, evs_a1 = _send_and_wait(cm, {
        "text": "Inspect page A",
        "workspace": "site",
        "context": {"tabId": 1, "url": "https://www.Example.com:8443/home", "title": "Example"},
    })
    site_a_dir = os.path.realpath(os.path.join(sites_root, "example.com"))
    agents_a = os.path.join(site_a_dir, "AGENTS.md")
    started_a1 = next((e for e in evs_a1 if e.get("event") == "started"), {})
    check("first send creates site folder + AGENTS.md and uses it as workspace",
          os.path.isdir(site_a_dir) and os.path.isfile(agents_a)
          and "example.com" in open(agents_a, encoding="utf-8").read()
          and os.path.normcase(driver_calls[-1]["workspace"]) == os.path.normcase(site_a_dir)
          and os.path.normcase(str(started_a1.get("workspace") or "")) == os.path.normcase(site_a_dir)
          and started_a1.get("site") == "example.com",
          (site_a_dir, started_a1, driver_calls[-1]))
    cid_a1 = str(started_a1.get("conversation_id") or "")

    # Register site_a_dir as a Desktop project too — meta() must exclude site folders from workspaces!
    registered_projects.append({"id": "proj-site-a", "name": "example.com", "roots": [site_a_dir]})
    m1 = cm.meta()
    check("meta() excludes browser-sites folders from offered projects",
          not any(os.path.normcase(w["path"]) == os.path.normcase(site_a_dir) for w in m1.get("workspaces") or []),
          m1.get("workspaces"))

    # Second site gets its own folder
    tid_b1, evs_b1 = _send_and_wait(cm, {
        "text": "Inspect localhost",
        "workspace": "",
        "context": {"tabId": 2, "url": "http://127.0.0.1:8799/app", "title": "Local"},
    })
    site_b_dir = os.path.realpath(os.path.join(sites_root, "127.0.0.1"))
    check("second site gets its own folder + AGENTS.md",
          os.path.isdir(site_b_dir) and os.path.isfile(os.path.join(site_b_dir, "AGENTS.md"))
          and os.path.normcase(driver_calls[-1]["workspace"]) == os.path.normcase(site_b_dir),
          (site_b_dir, evs_b1))
    cid_b1 = str(next((e.get("conversation_id") for e in evs_b1 if e.get("event") == "started"), ""))

    # Explicit workspace = offered user project works (same site example.com, but workspace = user_proj)
    tid_a_proj, evs_a_proj = _send_and_wait(cm, {
        "text": "Fix bug in UserApp from example.com",
        "workspace": user_proj,
        "context": {"tabId": 3, "url": "https://example.com/issue/1"},
    })
    started_a_proj = next((e for e in evs_a_proj if e.get("event") == "started"), {})
    check("workspace = offered project succeeds and keeps site key",
          os.path.normcase(driver_calls[-1]["workspace"]) == os.path.normcase(os.path.realpath(user_proj))
          and started_a_proj.get("site") == "example.com",
          (started_a_proj, driver_calls[-1]))
    cid_a_proj = str(started_a_proj.get("conversation_id") or "")

    # Explicit workspace = existing site folder also works
    tid_a_ws, evs_a_ws = _send_and_wait(cm, {
        "text": "Reuse existing site folder",
        "workspace": site_a_dir,
        "context": {"tabId": 4, "url": "https://example.com/page2"},
    })
    check("workspace = existing site folder is accepted",
          any(e.get("event") == "done" for e in evs_a_ws), evs_a_ws)
    cid_a_ws = str(next((e.get("conversation_id") for e in evs_a_ws if e.get("event") == "started"), ""))

    # Explicit workspace = arbitrary path is refused with error and creates no thread
    threads_before = len(cm.list_threads()["threads"])
    _, evs_bad = _send_and_wait(cm, {
        "text": "Try arbitrary folder",
        "workspace": arbitrary_dir,
        "context": {"tabId": 5, "url": "https://example.com/"},
    })
    check("arbitrary workspace path is refused with chat_event error and creates no thread",
          any(e.get("event") == "error" and "not allowed" in str(e.get("message") or "").lower() for e in evs_bad)
          and len(cm.list_threads()["threads"]) == threads_before,
          evs_bad)

    # list_threads() carries site on every thread
    listed = cm.list_threads()
    by_tid = {t["thread"]: t for t in listed.get("threads") or []}
    check("chat_threads carries site on every entry",
          by_tid.get(tid_a1, {}).get("site") == "example.com"
          and by_tid.get(tid_a_proj, {}).get("site") == "example.com"
          and by_tid.get(tid_b1, {}).get("site") == "127.0.0.1",
          listed)

    # sites op counts: example.com has 3 threads (2 in site folder, 1 in user_proj)
    with open(os.path.join(site_a_dir, "notes.md"), "w", encoding="utf-8") as f:
        f.write("hello site notes")
    sites_msg = cm.list_sites()
    sites_by_key = {s["site"]: s for s in sites_msg.get("sites") or []}
    sa = sites_by_key.get("example.com") or {}
    sb = sites_by_key.get("127.0.0.1") or {}
    check("sites op reports accurate threads, conversations, bytes, last_used",
          sites_msg.get("type") == "chat_sites"
          and sites_msg.get("root") == sites_root
          and sa.get("threads") == 3
          and sa.get("conversations") == 2
          and int(sa.get("bytes") or 0) > 16
          and int(sa.get("last_used") or 0) > 0
          and sb.get("threads") == 1
          and sb.get("conversations") == 1,
          sites_msg)

    # clear_site on example.com: deletes folder, deletes 2 site conversations via DeleteCascadeTrajectory,
    # deletes proj-site-a via DeleteProject, keeps user_proj conversation (cid_a_proj), removes 3 threads.
    rpc_calls.clear()
    cleared_msgs: list[dict] = []
    cm.clear_site("example.com", cleared_msgs.append)
    cleared_a = next((m for m in cleared_msgs if m.get("type") == "chat_cleared"), {})
    deleted_cids = [b.get("cascadeId") for m, b in rpc_calls if m == "DeleteCascadeTrajectory"]
    deleted_pids = [b.get("id") for m, b in rpc_calls if m == "DeleteProject"]
    check("clear_site deletes folder, site conversations (DeleteCascadeTrajectory), site project (DeleteProject), keeps user project conv",
          not os.path.exists(site_a_dir)
          and os.path.isdir(user_proj)
          and cleared_a.get("site") == "example.com"
          and cleared_a.get("threads_removed") == 3
          and cleared_a.get("conversations_deleted") == 2
          and cleared_a.get("conversations_kept") == 1
          and int(cleared_a.get("bytes_freed") or 0) > 16
          and set(deleted_cids) == {cid_a1, cid_a_ws}
          and cid_a_proj not in deleted_cids
          and deleted_pids == ["proj-site-a"]
          and any(m.get("type") == "chat_sites" for m in cleared_msgs)
          and any(m.get("type") == "chat_threads" for m in cleared_msgs),
          (cleared_a, rpc_calls, [m.get("type") for m in cleared_msgs]))

    # Active running turn on a site is canceled before clearing
    run_evs: list[dict] = []
    step_seen = threading.Event()
    cm.send(
        {"text": "WAIT_RUNNING", "workspace": "site", "context": {"url": "https://busy.example.test/"}},
        {"id": "b1", "name": "Chrome", "where": "local"},
        lambda e: (run_evs.append(e), step_seen.set() if e.get("event") == "step" else None),
    )
    step_seen.wait(timeout=4.0)
    busy_dir = os.path.realpath(os.path.join(sites_root, "busy.example.test"))
    busy_clear_msgs: list[dict] = []
    cm.clear_site("busy.example.test", busy_clear_msgs.append)
    check("clear_site cancels active turn and removes site folder",
          not os.path.exists(busy_dir)
          and any(m.get("type") == "chat_cleared" and m.get("threads_removed") == 1 for m in busy_clear_msgs),
          busy_clear_msgs)

    # CLI conversation delete via fake agy script (`agy conversations clean --yes <id>`)
    cli_log = os.path.join(SP, "fake_agy_clean.jsonl")
    fake_agy_clean = os.path.join(SP, "fake_agy_clean.py")
    with open(fake_agy_clean, "w", encoding="utf-8") as f:
        f.write(
            "import json, sys\n"
            f"with open({cli_log!r}, 'a', encoding='utf-8') as lf:\n"
            "    lf.write(json.dumps(sys.argv[1:]) + '\\n')\n"
            "sys.exit(0)\n"
        )
    cm_cli = agchat.ChatManager(
        antigravity_fn=lambda: {
            "desktop": {"running": False, "version": ""},
            "cli": {"installed": True, "path": fake_agy_clean, "version": "1.5.18"},
            "default": "cli",
        },
        chats_path=os.path.join(SP, "chats-cli-sites.json"),
        sites_root=sites_root,
    )
    _, evs_cli = _send_and_wait(cm_cli, {
        "text": "CLI site chat",
        "workspace": "site",
        "via": "cli",
        "context": {"url": "https://cli-site.example/"},
    })
    cid_cli = str(next((e.get("conversation_id") for e in evs_cli if e.get("event") == "started"), ""))
    cli_cleared: list[dict] = []
    cm_cli.clear_site("cli-site.example", cli_cleared.append)
    cli_invocations = [json.loads(ln) for ln in open(cli_log, encoding="utf-8") if ln.strip()] if os.path.isfile(cli_log) else []
    check("clear_site runs `agy conversations clean --yes <cid>` for CLI site conversations",
          cli_invocations == [["conversations", "clean", "--yes", cid_cli]]
          and any(m.get("type") == "chat_cleared" and m.get("conversations_deleted") == 1 for m in cli_cleared),
          (cli_invocations, cli_cleared))

    # Test delete-hook seam directly + clear_sites (all)
    hook_calls: list[tuple[str, str]] = []
    agchat.set_test_delete_hooks(delete_conversation=lambda via, cid: (hook_calls.append((via, cid)), True)[1])
    try:
        all_cleared: list[dict] = []
        cm.clear_sites(all_cleared.append)
        c_all = next((m for m in all_cleared if m.get("type") == "chat_cleared"), {})
        s_after = next((m for m in all_cleared if m.get("type") == "chat_sites"), {})
        t_after = next((m for m in all_cleared if m.get("type") == "chat_threads"), {})
        check("clear_sites clears all remaining sites and emits chat_cleared(*), chat_sites, chat_threads",
              c_all.get("site") == "*"
              and c_all.get("threads_removed") == 1
              and c_all.get("conversations_deleted") == 1
              and ("desktop", cid_b1) in hook_calls
              and not os.path.exists(site_b_dir)
              and s_after.get("sites") == []
              and t_after.get("threads") == [],
              (c_all, hook_calls, s_after, t_after))
    finally:
        agchat.set_test_delete_hooks(None, None)

    # ── 3. Legacy threads (no `site` field) ──
    legacy_chats = os.path.join(SP, "legacy-chats.json")
    with open(legacy_chats, "w", encoding="utf-8") as f:
        json.dump({
            "threads": {
                "t-legacy-url": {
                    "thread": "t-legacy-url",
                    "conversation_id": "conv-legacy-1",
                    "via": "desktop",
                    "workspace": user_proj,
                    "title": "Old with URL",
                    "updated": time.time(),
                    "state": "idle",
                    "events": [{"event": "message", "role": "user", "text": "hi", "context": {"url": "https://docs.python.org/3/"}}],
                },
                "t-legacy-nourl": {
                    "thread": "t-legacy-nourl",
                    "conversation_id": "conv-legacy-2",
                    "via": "desktop",
                    "workspace": user_proj,
                    "title": "Old without URL",
                    "updated": time.time() - 10,
                    "state": "idle",
                    "events": [{"event": "message", "role": "user", "text": "hello"}],
                },
            }
        }, f)
    cm_leg = agchat.ChatManager(chats_path=legacy_chats, sites_root=sites_root)
    leg_threads = {t["thread"]: t for t in cm_leg.list_threads()["threads"]}
    check("legacy threads derive site from first context URL or fall back to other",
          leg_threads["t-legacy-url"]["site"] == "docs.python.org"
          and leg_threads["t-legacy-nourl"]["site"] == "other",
          leg_threads)
    rpc_calls.clear()
    leg_clear: list[dict] = []
    cm_leg.clear_site("docs.python.org", leg_clear.append)
    c_leg = next((m for m in leg_clear if m.get("type") == "chat_cleared"), {})
    check("clearing legacy thread drops it from history without deleting user-project conversation",
          c_leg.get("threads_removed") == 1
          and c_leg.get("conversations_deleted") == 0
          and c_leg.get("conversations_kept") == 1
          and not rpc_calls
          and os.path.isdir(user_proj),
          (c_leg, rpc_calls))

    # ── 4. Path-escape & symlink / junction safety ──
    outside_target = os.path.join(SP, "outside-precious")
    os.makedirs(outside_target, exist_ok=True)
    precious_file = os.path.join(outside_target, "keep.txt")
    with open(precious_file, "w", encoding="utf-8") as f:
        f.write("DO NOT DELETE")

    # 4a. Traversal site name "../outside-precious"
    esc_msgs: list[dict] = []
    cm.clear_site("../outside-precious", esc_msgs.append)
    check("clear_site('../outside-precious') deletes nothing outside sites_root",
          os.path.isfile(precious_file)
          and any(m.get("type") == "chat_cleared" and m.get("bytes_freed") == 0 for m in esc_msgs),
          esc_msgs)

    # 4b. Top-level symlink/junction inside sites_root pointing outside
    os.makedirs(sites_root, exist_ok=True)
    top_link = os.path.join(sites_root, "evil-link.example")
    if _make_dir_link(top_link, outside_target):
        cm.clear_site("evil-link.example", lambda _m: None)
        cm.clear_sites(lambda _m: None)
        check("top-level symlink/junction inside sites_root never deletes target outside",
              os.path.isfile(precious_file), precious_file)
        try:
            os.rmdir(top_link)
        except OSError:
            try:
                os.unlink(top_link)
            except OSError:
                pass

    # 4c. Nested symlink/junction inside a real site folder pointing outside
    nested_site = os.path.join(sites_root, "nested-link.example")
    os.makedirs(nested_site, exist_ok=True)
    with open(os.path.join(nested_site, "AGENTS.md"), "w", encoding="utf-8") as f:
        f.write("notes")
    nested_link = os.path.join(nested_site, "escape")
    if _make_dir_link(nested_link, outside_target):
        cm.clear_site("nested-link.example", lambda _m: None)
        check("nested symlink/junction inside site folder is removed without deleting target outside",
              not os.path.exists(nested_site) and os.path.isfile(precious_file),
              (os.path.exists(nested_site), os.path.isfile(precious_file)))

    # ── 5. browser.py WS routing for sites / clear_site / clear_sites ──
    hub = B.BrowserHub(bind="127.0.0.1", port=0, lan=False)
    hub.chat = cm

    class _FakeWS:
        def __init__(self) -> None:
            self.sent: list[dict] = []
            self.ev = threading.Event()

        def send_json(self, obj: dict) -> None:
            self.sent.append(obj)
            self.ev.set()

    class _FakeSess:
        def __init__(self, bid: str) -> None:
            self.id = bid
            self.name = "Chrome"
            self.where = "local"
            self.ip = "127.0.0.1"
            self.ws = _FakeWS()

    s1 = _FakeSess("b1")
    s2 = _FakeSess("b2")
    hub.handle_chat(s1, {"type": "chat", "op": "sites"})
    s1.ws.ev.wait(timeout=3.0)
    check("browser.py routes op=sites only to asking session",
          any(m.get("type") == "chat_sites" for m in s1.ws.sent) and not s2.ws.sent,
          (s1.ws.sent, s2.ws.sent))

    s1.ws.sent.clear()
    s1.ws.ev.clear()
    hub.handle_chat(s1, {"type": "chat", "op": "clear_site", "site": "nonexistent.example"})
    deadline = time.time() + 3.0
    while time.time() < deadline and len(s1.ws.sent) < 3:
        time.sleep(0.05)
    check("browser.py routes op=clear_site and emits chat_cleared, chat_sites, chat_threads",
          [m.get("type") for m in s1.ws.sent] == ["chat_cleared", "chat_sites", "chat_threads"] and not s2.ws.sent,
          s1.ws.sent)

    s1.ws.sent.clear()
    hub.handle_chat(s1, {"type": "chat", "op": "clear_sites"})
    deadline = time.time() + 3.0
    while time.time() < deadline and len(s1.ws.sent) < 3:
        time.sleep(0.05)
    check("browser.py routes op=clear_sites and emits chat_cleared(*), chat_sites, chat_threads",
          [m.get("type") for m in s1.ws.sent] == ["chat_cleared", "chat_sites", "chat_threads"]
          and s1.ws.sent[0].get("site") == "*" and not s2.ws.sent,
          s1.ws.sent)

finally:
    agchat.set_test_driver(None)
    agchat.set_test_delete_hooks(None, None)
    agchat.load_delegate = orig_load_delegate  # type: ignore[assignment]

print("ALL OK" if ok else "FAILURES")
sys.exit(0 if ok else 1)
