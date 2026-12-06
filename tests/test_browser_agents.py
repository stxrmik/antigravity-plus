"""Background tabs and several agents in one browser: agents never switch the user's tab or raise Chrome's window (that
was what flashed Chrome on the Windows taskbar), screenshots and real input work in a background tab, each agent keeps
to its own tab, and commands on different tabs run side by side (agent_tabs.js, cdp.js, background.js, the hub, MCP)."""
from __future__ import annotations

import json
import os
import pathlib
import re
import shutil
import subprocess
import sys

PLUGIN, SP = sys.argv[1], sys.argv[2]
EXT = os.path.join(PLUGIN, "skills", "browser", "extension")
SCRIPTS = os.path.join(PLUGIN, "skills", "browser", "scripts")

ok = True


def check(name: str, cond: bool, detail: object = "") -> None:
    global ok
    ok &= bool(cond)
    print(f"{'✅' if cond else '❌'} {name}" + (f" — {str(detail)[:900]}" if not cond and detail != "" else ""))


def read_text(path: str) -> str:
    with open(path, encoding="utf-8") as f:
        return f.read()


node_bin = shutil.which("node")
JSC = "/System/Library/Frameworks/JavaScriptCore.framework/Versions/A/Helpers/jsc"
js_engine = node_bin or (JSC if os.path.isfile(JSC) else None)
ENGINE = "Node" if node_bin else "JavaScriptCore"


def spec_of(name: str) -> str:
    path = str(pathlib.Path(os.path.join(EXT, name)).resolve())
    return pathlib.Path(path).as_uri() if node_bin else path  # jsc takes a path, node a file URL


PRELUDE = (
    "const say = typeof print === 'function' ? print : console.log;\n"
    "if (typeof clearTimeout !== 'function') {  // the jsc shell has setTimeout only\n"
    "  const raw = globalThis.setTimeout, dead = new Set(); let n = 0;\n"
    "  globalThis.setTimeout = (fn, ms) => { const id = ++n; raw(() => { if (!dead.delete(id)) fn(); }, ms); return id; };\n"
    "  globalThis.clearTimeout = (id) => { dead.add(id); };\n"
    "}\n"
    "function ok(c, m) { if (!c) throw new Error('FAIL ' + m); }\n"
    "const sleep = (ms) => new Promise((r) => setTimeout(r, ms));\n"
)


def run_js(name: str, body: str, marker: str) -> tuple[bool, str]:
    path = os.path.join(SP, name)
    with open(path, "w", encoding="utf-8") as f:
        f.write(PRELUDE + body + f"\nsay({json.dumps(marker)});\n")
    r = subprocess.run([js_engine, path] if node_bin else [js_engine, "-m", path], capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=60)
    return r.returncode == 0 and marker in r.stdout, (r.stdout + r.stderr)[-1200:]


# ── 1. agent_tabs.js: who works in which tab, which queue a command waits in, which tab a tab-less command takes ──
if js_engine:
    passed, out = run_js("agent_tabs_probe.mjs", f"""
const A = await import({json.dumps(spec_of("agent_tabs.js"))});
const now = 1_000_000;
const tabs = new A.AgentTabs();
ok(A.cleanOwner('  ag:1  ') === 'ag:1' && A.cleanOwner(null) === '' && A.cleanOwner('x'.repeat(300)).length === 200, 'cleanOwner');
ok(tabs.touch('ag:A', 11, now) === true && tabs.touch('ag:A', 11, now + 1) === false, 'touch says when it changed');
tabs.touch('ag:B', 22, now);
tabs.touch('', 33, now);
ok(tabs.lastTab('ag:A') === 11 && tabs.lastTab('ag:B') === 22 && tabs.lastTab('') === null, 'each agent its own tab');
ok(tabs.claimedByOther(11, 'ag:B', now) && !tabs.claimedByOther(11, 'ag:A', now), 'A\\'s tab is another agent\\'s for B');
ok(tabs.claimedByOther(33, 'ag:A', now), 'a known agent stays out of a tab an unknown caller works in');
ok(tabs.claimedByOther(11, '', now) && !tabs.claimedByOther(33, '', now), 'an unknown caller: known agents\\' tabs only');
ok(!tabs.claimedByOther(11, 'ag:B', now + A.CLAIM_MS + 2), 'a claim runs out');

// routing: explicit tab, an agent's own tab, its first open, an unknown caller's open next to a busy tab
const queues = new A.TabQueues();
const route = (msg, last = 33) => A.routeCommand(msg, {{ agentTabs: tabs, lastAgentTabId: last, queues, now }});
ok(route({{ op: 'click', args: {{ tabId: 5 }}, owner: 'ag:A' }}).key === 'tab:5', 'explicit tab: its queue');
ok(route({{ op: 'snapshot', args: {{}}, owner: 'ag:A' }}).key === 'tab:11', 'a tab-less command: the agent\\'s own tab');
ok(route({{ op: 'open', args: {{}}, owner: 'ag:A' }}).key === 'tab:11' && !route({{ op: 'open', args: {{}}, owner: 'ag:A' }}).newTab, 'open reuses its own tab');
const first = route({{ op: 'open', args: {{}}, owner: 'ag:C' }});
ok(first.newTab && /^new:/.test(first.key), 'an agent\\'s first open: a new tab, never someone else\\'s ' + JSON.stringify(first));
ok(route({{ op: 'snapshot', args: {{}}, owner: 'ag:C' }}).key === 'owner:ag:C', 'before it has a tab: a queue of its own');
ok(route({{ op: 'open', args: {{ newTab: true }}, owner: 'ag:A' }}).newTab, 'new: true');
ok(route({{ op: 'snapshot', args: {{}} }}).key === 'tab:33', 'unknown caller: the last agent tab');
ok(route({{ op: 'snapshot', args: {{}} }}, 11).key === 'any', 'unknown caller: not a known agent\\'s tab even if it was the last');
let release; const gate = new Promise((r) => {{ release = r; }});
const order = [];
const slow = queues.run('tab:33', async () => {{ order.push('slow-start'); await gate; order.push('slow-end'); }});
ok(queues.busy('tab:33'), 'a running command makes its tab busy');
const busy = route({{ op: 'open', args: {{}} }});
ok(busy.newTab && busy.busyTab === 33, 'unknown caller\\'s open while the last tab is busy: a new tab ' + JSON.stringify(busy));
const sameTab = queues.run('tab:33', async () => {{ order.push('same-tab'); }});
const otherTab = queues.run('tab:44', async () => {{ order.push('other-tab'); }});
await otherTab;
ok(order.join() === 'slow-start,other-tab', 'another tab\\'s command runs while the slow one waits: ' + order.join());
release(); await sameTab; await slow;
ok(order.join() === 'slow-start,other-tab,slow-end,same-tab', 'the same tab\\'s commands keep their order: ' + order.join());
ok(!queues.busy('tab:33') && !queues.busy('tab:44') && queues.tails.size === 0, 'finished queues are dropped');
await queues.run('tab:7', async () => {{ throw new Error('boom'); }});
let after = false; await queues.run('tab:7', async () => {{ after = true; }});
ok(after, 'a failed command doesn\\'t stop its tab\\'s queue');

// picking a tab for a tab-less command
const cands = [{{ id: 11, active: false, windowId: 1 }}, {{ id: 22, active: true, windowId: 1 }},
               {{ id: 33, active: false, windowId: 1 }}, {{ id: 44, active: true, windowId: 2 }}];
const pick = (owner, focusedWindowId = 1, last = 33) => A.pickTab(cands, {{ owner, lastAgentTabId: last, agentTabs: tabs, focusedWindowId, now }});
ok(pick('ag:A').tab.id === 11, 'a known agent: its own tab');
let p = pick('ag:C');
ok(p.tab === null && p.others.includes(11) && p.others.includes(22) && p.others.includes(33), 'a new agent: not another agent\\'s page ' + JSON.stringify(p));
ok(pick('ag:C', 2).tab.id === 44, 'a new agent: the tab the user is looking at, when nobody works there');
ok(pick('').tab.id === 33, 'unknown caller: the last agent tab');
ok(pick('', 1, 11).tab.id === 44, 'unknown caller: never a known agent\\'s tab (the free active one instead)');
// looking into another agent's tab by its id takes nothing: B keeps it, A's own tab stays A's
ok(tabs.claim('ag:A', 22, now + 5) === false && tabs.lastTab('ag:A') === 11 && tabs.lastTab('ag:B') === 22
   && tabs.claimedByOther(22, 'ag:A', now + 5), 'a peek at B\\'s tab doesn\\'t make it A\\'s');
ok(tabs.claim('', 22, now + 5) === false && tabs.claimedByOther(22, '', now + 5), 'nor an unknown caller\\'s');
ok(tabs.claim('ag:A', 22, now + A.CLAIM_MS + 10) === true && tabs.lastTab('ag:A') === 22, 'a claim that ran out can be taken');
tabs.touch('ag:A', 11, now); tabs.touch('ag:B', 22, now);
// a subagent (parent ag:B) without a tab of its own: reads and acts in its parent's tab, opens a new one
ok(route({{ op: 'snapshot', args: {{}}, owner: 'ag:sub', parent: 'ag:B' }}).key === 'tab:22', 'a subagent\\'s command: its parent\\'s tab');
ok(route({{ op: 'open', args: {{}}, owner: 'ag:sub', parent: 'ag:B' }}).newTab, 'a subagent\\'s open never takes the parent\\'s page away');
ok(A.pickTab(cands, {{ owner: 'ag:sub', parent: 'ag:B', agentTabs: tabs, focusedWindowId: 1, now }}).tab.id === 22, 'pickTab: the parent\\'s tab');
tabs.touch('ag:sub', 44, now);
ok(route({{ op: 'snapshot', args: {{}}, owner: 'ag:sub', parent: 'ag:B' }}).key === 'tab:44', 'once it has a tab of its own, that one');
tabs.forgetTab(44);
tabs.forgetTab(11);
ok(tabs.lastTab('ag:A') === null && !tabs.claimedByOther(11, 'ag:B', now), 'a closed tab is forgotten');

// session storage round trip
const back = A.AgentTabs.from(JSON.parse(JSON.stringify(tabs.toJSON())));
ok(back.lastTab('ag:B') === 22 && back.claimedByOther(33, 'ag:B', now) && A.AgentTabs.from(null).tabs.size === 0, 'toJSON / from');
""", "agent-tabs-ok")
    check(f"agent_tabs.js: own tabs, per-tab queues side by side, no other agent's tab by accident ({ENGINE})",
          passed, out)

# ── 2. cdp.js: a background tab or a minimized window is captured and clicked without being shown ──
if js_engine:
    passed, out = run_js("cdp_background_probe.mjs", f"""
const calls = [], shown = [];
let tabState = {{ id: 5, windowId: 9, active: false }};
let winState = {{ id: 9, state: 'minimized', focused: false }};
globalThis.chrome = {{
  debugger: {{
    attach: async () => {{}}, detach: async () => {{}}, getTargets: async () => [],
    onEvent: {{ addListener: () => {{}} }}, onDetach: {{ addListener: () => {{}} }},
    sendCommand: (t, method, params) => {{
      calls.push([method, params]);
      if (method === 'Page.captureScreenshot') return Promise.resolve({{ data: '/9j/AAAA' }});
      if (method === 'Input.dispatchMouseEvent' && params.type === 'mousePressed' && t.tabId === 6) return new Promise(() => {{}});
      return Promise.resolve({{ result: {{ value: true }} }});
    }},
  }},
  tabs: {{ get: async () => ({{ ...tabState }}), update: async (id, p) => {{ shown.push(['tab', id, p]); if (p.active) tabState.active = true; }} }},
  windows: {{ get: async () => ({{ ...winState }}), update: async (id, p) => {{ shown.push(['window', id, p]); }} }},
}};
const cdp = await import({json.dumps(spec_of("cdp.js"))});
cdp.initDebuggerListeners();
cdp.limits.enableMs = 50; cdp.limits.commandMs = 300; cdp.limits.shotMs = 300; cdp.limits.hiddenShotMs = 300;
const shot = await cdp.captureScreenshot(5, {{}});
ok(shot && shot.data === '/9j/AAAA', 'a background tab in a minimized window is captured');
ok(shown.length === 0, 'nothing is activated or raised for it: ' + JSON.stringify(shown));
ok(calls.some(([m, p]) => m === 'Emulation.setFocusEmulationEnabled' && p.enabled === true), 'attach turns focus emulation on');
await cdp.captureScreenshot(5, {{ focus: true }});
ok(shown.some(([k, , p]) => k === 'tab' && p.active) && shown.some(([k, , p]) => k === 'window' && p.focused && p.state === 'normal'),
   'focus: true shows the tab and raises its window (only on request) ' + JSON.stringify(shown));
await cdp.mouseClick(5, 10, 20, {{ timeoutMs: 40 }});
ok(calls.filter(([m]) => m === 'Input.dispatchMouseEvent').length === 3, 'a click: move, press, release');
let e = null;
try {{ await cdp.mouseClick(6, 1, 2, {{ timeoutMs: 40 }}); }} catch (err) {{ e = err; }}
ok(e && e.code === 'page_busy' && e.method === 'Input.dispatchMouseEvent' && e.message.includes('in 40 ms'),
   'a stuck input event fails after its own short limit and says which command: ' + (e && e.message));
""", "cdp-background-ok")
    check(f"cdp.js: screenshot of a background tab / minimized window without showing it; focus only on request; "
          f"input limits ({ENGINE})", passed, out)

if not js_engine:
    print("⏭️  no JS engine — skipping the agent_tabs.js and cdp.js runtime tests")

# ── 3. background.js: nothing switches the user's tab or raises a window unless asked ──
bg = read_text(os.path.join(EXT, "background.js"))
cdp_src = read_text(os.path.join(EXT, "cdp.js"))


def op_body(name: str) -> str:
    m = re.search(r'\n    case "' + name + r'": \{([\s\S]*?)\n    case "', bg)
    return m.group(1) if m else ""


focused_lines = [ln.strip() for ln in (bg + cdp_src).splitlines() if "focused: true" in ln]
check("every «focused: true» (raising Chrome's window) is the user's explicit focus: open, activate, screenshot, "
      "and the agent window when asked",
      all(re.search(r"focused: (true|Boolean\(focus\))", ln) for ln in focused_lines)
      and "if (args.focus && tab.windowId != null)" in op_body("activate")
      and "if (focus && tab.windowId != null)" in op_body("open")
      and "if (focus) {" in cdp_src and "agentWindowId" not in cdp_src,
      focused_lines)
check("activate shows the tab in its window; raising the window needs focus",
      "chrome.tabs.update(tab.id, { active: true })" in op_body("activate")
      and op_body("activate").index("chrome.tabs.update") < op_body("activate").index("args.focus"))
check("screenshot doesn't refuse a minimized window and never activates a background tab by itself",
      "is minimized" not in cdp_src and "Activate the tab first" not in cdp_src
      and "agentWindowId: state.agentWindowId" not in op_body("screenshot"))
input_ops = ("click", "hover", "type", "key", "scroll")
check("click, hover, type, key and scroll send real input in a background tab too (DOM events only if it's stuck); "
      "hidden is what Chrome shows (tab.active, a minimized window), not what the focus-emulated page says",
      all("return realInput(tab," in op_body(o) for o in input_ops)
      and "let hidden = !tab.active;" in bg and "getVisibilityState" not in bg
      and "async function realInput(tab, real, dom)" in bg
      and 'String(err.method || "").startsWith("Input.")' in bg
      and "cdp.limits.hiddenInputMs" in bg and "hiddenInputMs:" in cdp_src
      and "pass focus to bring it to the front" not in bg)
check("commands wait in their tab's queue (routeCommand), not one queue for the whole browser",
      "tabQueues.run(route.key, () => runCommand(msg, sendReply, route))" in bg
      and "routeCommand(msg, { agentTabs, lastAgentTabId: state.lastAgentTabId, queues: tabQueues })" in bg
      and "cmdQueue" not in bg and "queuedOps += 1" in bg)
check("the command's owner picks the tab, is remembered per tab, kept in session storage and forgotten with the tab",
      "const owner = cleanOwner(msg.owner);" in bg and "dispatchOp(op, args, onTabActive, budgetMs || 0, ctx)" in bg
      and "await rememberAgentTab(tabId, owner);" in bg and "agentTabs: agentTabs.toJSON()" in bg
      and "agentTabs = AgentTabs.from(sessionStored.agentTabs)" in bg and bg.count("agentTabs.forgetTab(") >= 3
      and "parent: owner ? cleanOwner(msg.parent) : \"\"" in bg and "parent: ctx.parent," in bg
      and "if (agentTabs.claimedByOther(tabId, o)) return;" in bg and "agentTabs.claim(o, tabId)" in bg
      and bg.count("resolveTargetTab(args.tabId, ctx)") >= 15 and "resolveTargetTab(args.tabId)" not in bg)
check("two agents' open at once make one Antigravity group and one agent window (withWindowLock)",
      "return withWindowLock(() => groupIntoAntigravity(tab));" in bg
      and "return withWindowLock(() => agentWindow(focus));" in bg
      and "return withWindowLock(() => targetWindowForTabMode(focus));" in bg)
check("the tabs op marks the caller's tab and other agents' tabs",
      "{ mine: true }" in op_body("tabs") and "{ otherAgent: true }" in op_body("tabs"))

# ── 4. The hub: who is calling ──
sys.path.insert(0, SCRIPTS)
import browser as B  # noqa: E402

saved = {k: os.environ.pop(k, None) for k in ("AGP_BROWSER_OWNER", "AGP_BROWSER_PARENT", "ANTIGRAVITY_CONVERSATION_ID",
                                              "CLAUDE_CODE_SESSION_ID")}
try:
    order = []
    order.append(B.caller_owner())
    os.environ["CLAUDE_CODE_SESSION_ID"] = "s1"
    order.append(B.caller_owner())
    os.environ["ANTIGRAVITY_CONVERSATION_ID"] = "c1"
    order.append(B.caller_owner())
    os.environ["AGP_BROWSER_OWNER"] = "mine"
    order.append(B.caller_owner())
    check("browser.py caller_owner: AGP_BROWSER_OWNER, then the Antigravity conversation, then the Claude Code session",
          order == ["", "cc:s1", "ag:c1", "mine"], order)
    os.environ["AGP_BROWSER_PARENT"] = "ag:p1"
    with_owner = B.caller_parent()
    del os.environ["AGP_BROWSER_OWNER"]
    # an Antigravity subagent's terminal: its parent from Antigravity's own index (this test's HOME is a temp folder)
    import sqlite3
    db_dir = os.path.join(os.path.expanduser("~"), ".gemini", "antigravity")
    os.makedirs(db_dir, exist_ok=True)
    con = sqlite3.connect(os.path.join(db_dir, "conversation_summaries.db"))
    con.execute("CREATE TABLE IF NOT EXISTS conversation_summaries (conversation_id TEXT PRIMARY KEY, "
                "parent_conversation_id TEXT)")
    con.execute("INSERT OR REPLACE INTO conversation_summaries VALUES ('sub-1', 'top-1'), ('top-1', '')")
    con.commit()
    con.close()
    os.environ["ANTIGRAVITY_CONVERSATION_ID"] = "sub-1"
    from_db = B.caller_parent()
    os.environ["ANTIGRAVITY_CONVERSATION_ID"] = "top-1"
    top = B.caller_parent()
    check("browser.py caller_parent: AGP_BROWSER_PARENT next to an owner; a subagent's terminal: its parent from "
          "Antigravity's index; a top-level agent: none",
          (with_owner, from_db, top) == ("ag:p1", "ag:top-1", ""), (with_owner, from_db, top))
finally:
    os.environ.pop("AGP_BROWSER_PARENT", None)
    for k, v in saved.items():
        os.environ.pop(k, None)
        if v is not None:
            os.environ[k] = v

# a hub tells the installer the version of the code it runs — read when it starts, not on the first request (a hub
# started before an update answered with the version the update had just written, and was left running old code)
ver_dir = os.path.join(SP, "ver-plugin")
os.makedirs(ver_dir, exist_ok=True)
with open(os.path.join(ver_dir, "plugin.json"), "w", encoding="utf-8") as f:
    f.write('{"name": "antigravity-plus", "version": "9.9.1"}')
real_plugin, B.PLUGIN, B._PLUGIN_VERSION_CACHE = B.PLUGIN, ver_dir, None
try:
    B.BrowserHub(bind="127.0.0.1", port=0, lan=False)
    with open(os.path.join(ver_dir, "plugin.json"), "w", encoding="utf-8") as f:
        f.write('{"name": "antigravity-plus", "version": "9.9.2"}')
    told = B._plugin_version()
finally:
    B.PLUGIN, B._PLUGIN_VERSION_CACHE = real_plugin, None
check("the hub's version is the one it started with, even after plugin.json changes", told == "9.9.1", told)

# ── 5. MCP: the owner from a tools/call _meta, activate's focus, and what the tools tell the agent ──
sys.path.insert(0, os.path.join(PLUGIN, "mcp"))
import server as S  # noqa: E402

check("MCP caller_of: a conversation id in _meta (also nested) is the owner; a bare session id isn't",
      S.caller_of({"antigravity": {"conversationId": "c-77"}}) == "ag:c-77"
      and S.caller_of({"cascadeId": "k-100", "progressToken": 3}) == "ag:k-100"
      and S.caller_of({"sessionId": "one-for-all"}) == "" and S.caller_of(None) == "" and S.caller_of({"x": 1}) == "")
check("MCP caller_from: the hook's caller {id, parent} first, then _meta",
      S.caller_from({"caller": {"id": "ag:c-1", "parent": "ag:p-1"}}, {"conversationId": "other"}) == ("ag:c-1", "ag:p-1")
      and S.caller_from({"caller": {"id": "  "}}, {"conversationId": "c-777"}) == ("ag:c-777", "")
      and S.caller_from({}, None) == ("", "") and S.caller_from({"caller": "ag:x"}, None) == ("", ""))
check("MCP schema: browser_page and browser_act take the hook's caller (Antigravity checks additionalProperties)",
      all("caller" in t["properties"] and "leave it out" in t["properties"]["caller"]["description"]
          for t in S.TOOLS if t["name"] in ("browser_page", "browser_act"))
      and "caller" not in next(t for t in S.TOOLS if t["name"] == "browser_list")["properties"])
# browser_* calls run browser.py inside the server (run_json): no new Python per action; a script only as a fallback
import threading  # noqa: E402
import time as _time  # noqa: E402


class FakeBrowser:
    def __init__(self, sleep: float = 0.0) -> None:
        self.calls, self.sleep = [], sleep

    def run_json(self, argv, owner="", parent=""):
        self.calls.append((list(argv), owner, parent))
        _time.sleep(self.sleep)
        return 0, json.dumps({"ok": True, "argv": argv}), ""


runs = []
real_script = S.run_script
S.run_script = lambda script, argv, cwd, timeout, json_out=False, findings=(): (runs.append(argv), (0, "{}"))[1]
saved_mod = dict(S._BROWSER)
try:
    fake = FakeBrowser()
    S._BROWSER["mod"] = fake
    S.CALL.owner, S.CALL.parent = "ag:c-5", "ag:p-5"
    code_in, out_in = S._browser_run(["page", "--tabs"])
    S._BROWSER["mod"] = FakeBrowser(sleep=2.0)
    t0 = _time.time()
    code_slow, out_slow = S._browser_run(["act", "wait", "--ms", "9000"], timeout=0.3)
    took_slow = _time.time() - t0
    S._BROWSER["mod"] = None
    code_sub, _ = S._browser_run(["page", "--tabs"])
finally:
    S.run_script = real_script
    S.CALL.owner = S.CALL.parent = ""
    S._BROWSER.clear()
    S._BROWSER.update(saved_mod)
check("MCP runs browser_* inside the server (run_json) with the call's owner and parent, one browser.py and no "
      "`ensure` first; a script only when it can't load it",
      fake.calls == [(["page", "--tabs"], "ag:c-5", "ag:p-5")] and code_in == 0
      and json.loads(out_in[0])["argv"] == ["page", "--tabs"] and runs == [["--json", "page", "--tabs"]]
      and code_sub == 0, (fake.calls, out_in, runs))
check("MCP: an in-process call that outlives its limit still gets an answer",
      code_slow == 124 and "given up" in str(out_slow) and took_slow < 1.5, (code_slow, out_slow, took_slow))

S._BROWSER.clear()
mod = S._browser_module()
check("MCP loads the real browser.py as a module (it has run_json)",
      mod is not None and callable(getattr(mod, "run_json", None)) and mod.__name__ == "agp_browser")
if mod is not None:
    bodies, real_api, real_ensure = [], mod.api_request, mod.ensure_hub

    def fake_api(method, path, body=None, timeout=0.0):
        bodies.append(dict(body or {}))
        _time.sleep(0.2)  # long enough for the two threads below to overlap
        return {"ok": True, "browser": {"id": "b1", "name": "C", "where": "local", "ip": "127.0.0.1"},
                "data": {"tabId": 5, "url": "https://x.test/", "title": "X"}}

    mod.api_request, mod.ensure_hub = fake_api, (lambda *a, **k: {})
    got = {}
    try:
        ths = [threading.Thread(target=lambda o=o: got.__setitem__(o, mod.run_json(["act", "--tab", "5", "activate"],
                                                                                    owner=o, parent="ag:top")))
               for o in ("ag:one", "ag:two")]
        for t in ths:
            t.start()
        for t in ths:
            t.join(10)
        bad = mod.run_json(["act", "--no-such-flag"])
    finally:
        mod.api_request, mod.ensure_hub = real_api, real_ensure
    owners = sorted((b.get("owner"), b.get("parent")) for b in bodies)
    check("run_json: each thread its own output and caller (two at once), nothing on stdout; bad arguments → an error",
          owners == [("ag:one", "ag:top"), ("ag:two", "ag:top")]
          and all(got[o][0] == 0 and json.loads(got[o][1])["ok"] for o in got) and len(got) == 2
          and bad[0] != 0 and "bad arguments" in bad[2], (owners, got, bad))
S._BROWSER.clear()

seen_argv = []
real_run = S._browser_run
S._browser_run = lambda argv, timeout=45.0: (seen_argv.append(argv), (0, "ok"))[1]
try:
    S.t_browser_act({"action": "activate", "tab": 7})
    S.t_browser_act({"action": "activate", "tab": 7, "focus": True})
finally:
    S._browser_run = real_run
check("MCP browser_act activate passes --focus only when asked",
      seen_argv == [["act", "--tab", "7", "activate"], ["act", "--tab", "7", "activate", "--focus"]], seen_argv)
tools = {t["name"]: t for t in S.TOOLS}
act_desc = tools["browser_act"]["description"]
check("MCP browser tools tell the agent: background tabs work, activate/focus only when the user asks, pass your tab",
      "background tabs" in act_desc and "never 'activate'" in act_desc
      and "Pass it on every call" in tools["browser_act"]["properties"]["tab"]["description"]
      and "Pass it on every call" in tools["browser_page"]["properties"]["tab"]["description"]
      and "only when the user asks" in tools["browser_act"]["properties"]["focus"]["description"])
CALLS = []
real_exec = S.subprocess.Popen


class _P:
    def __init__(self, cmd, env=None, **kw):
        CALLS.append(env or {})
        raise OSError("not really")


S.subprocess.Popen = _P
try:
    S.CALL.owner, S.CALL.parent = "ag:c-77", "ag:p-1"
    try:
        S.execute(["x"], "", 1.0)
    except OSError:
        pass
    S.CALL.owner = ""
    try:
        S.execute(["x"], "", 1.0)
    except OSError:
        pass
finally:
    S.subprocess.Popen = real_exec
check("MCP: the tool call's owner and parent reach browser.py as AGP_BROWSER_OWNER / _PARENT (only when known)",
      len(CALLS) == 2 and CALLS[0].get("AGP_BROWSER_OWNER") == "ag:c-77" and CALLS[0].get("AGP_BROWSER_PARENT") == "ag:p-1"
      and CALLS[1].get("AGP_BROWSER_OWNER") == os.environ.get("AGP_BROWSER_OWNER"), [c.get("AGP_BROWSER_OWNER") for c in CALLS])

# ── 6. hooks/mcp_call.py: Antigravity's call_mcp_tool → browser_* calls carry the conversation ──
HOOK = os.path.join(PLUGIN, "hooks", "mcp_call.py")


def run_hook(payload, env_cid=None) -> dict:
    env = dict(os.environ)
    env.pop("ANTIGRAVITY_CONVERSATION_ID", None)
    if env_cid:
        env["ANTIGRAVITY_CONVERSATION_ID"] = env_cid
    r = subprocess.run([sys.executable, HOOK], input=payload if isinstance(payload, str) else json.dumps(payload),
                       capture_output=True, text=True, encoding="utf-8", errors="replace", env=env, timeout=30)
    try:
        return json.loads(r.stdout)
    except ValueError:
        return {"raw": r.stdout, "err": r.stderr}


def mcp_call(tool, arguments, server="antigravity-plus_tools", **extra):
    return {"hookEventName": "PreToolUse", "conversationId": "c-1", **extra,
            "toolCall": {"name": "call_mcp_tool", "args": {"ServerName": server, "ToolName": tool, "Arguments": arguments}}}


got = run_hook(mcp_call("browser_act", {"action": "click", "ref": "r3", "caller": {"id": "ag:someone-else"}},
                        parentConversationId="p-9"))
check("hook: a browser_act call gets the conversation (and a subagent's parent) as caller; a caller the model wrote "
      "is replaced",
      got == {"decision": "allow", "overwrite": {"Arguments": {"action": "click", "ref": "r3",
                                                               "caller": {"id": "ag:c-1", "parent": "ag:p-9"}}}}, got)
got = run_hook(mcp_call("browser_page", json.dumps({"action": "tree"})))
check("hook: Arguments sent as a JSON string go back as one",
      json.loads(got.get("overwrite", {}).get("Arguments", "{}")) == {"action": "tree", "caller": {"id": "ag:c-1"}}, got)
got = run_hook({"toolCall": mcp_call("browser_page", None)["toolCall"]}, env_cid="env-cid")
check("hook: no conversationId in the payload → the env's; no Arguments → just the caller",
      got.get("overwrite", {}).get("Arguments") == {"caller": {"id": "ag:env-cid"}}, got)
others = [run_hook(mcp_call("browser_list", {})), run_hook(mcp_call("git_state", {"workspace": "/x"})),
          run_hook(mcp_call("browser_act", {}, server="word-docx")), run_hook({"toolCall": {"name": "run_command"}}),
          run_hook({"toolCall": mcp_call("browser_act", {})["toolCall"]}), run_hook("not json"), run_hook("[1, 2]"),
          run_hook(mcp_call("browser_act", "{broken"))]
check("hook: everything else passes untouched with Antigravity's own policy (never {} — that would deny)",
      all(o == {"decision": "allow"} for o in others), others)
with open(os.path.join(PLUGIN, "hooks.json"), encoding="utf-8") as f:
    hooks_cfg = json.load(f)
blocks = [b for ev in hooks_cfg.values() for b in ev.get("PreToolUse", []) if b.get("matcher") == "call_mcp_tool"]
check("hooks.json runs mcp_call.py before call_mcp_tool (in the guard group: the plugin still has 6 hooks)",
      len(blocks) == 1 and blocks[0]["hooks"][0]["command"] == "python3 hooks/mcp_call.py"
      and blocks in [[b for b in hooks_cfg["antigravity-plus-guard"]["PreToolUse"] if b.get("matcher") == "call_mcp_tool"]],
      blocks)

# ── 7. What the agent reads ──
skill = read_text(os.path.join(PLUGIN, "skills", "browser", "SKILL.md"))
check("SKILL.md: work in the background, keep to your tab",
      "Background tabs and several agents" in skill and "Keep to your tab" in skill and "[yours]" in skill)

print("ALL OK" if ok else "FAILURES")
sys.exit(0 if ok else 1)
