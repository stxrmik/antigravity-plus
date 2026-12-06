#!/usr/bin/env python3
r"""Antigravity Plus — live probe of the browser extension with several agents in background tabs.

Runs the real extension (a copy that pairs only with port 8767), the real hub (`browser.py hub run`) and the real MCP
server in a throw-away headless Chrome with a temp HOME — nothing touches your Chrome, your hub on 8765 or your
settings. A local web server serves the pages. What it checks:
  1. `open` works in a background tab: the user's tab stays active, nothing is raised;
  2. two agents (as the plugin's hook names them: `caller` in browser_act / browser_page through the MCP server, and
     AGP_BROWSER_OWNER for a terminal's browser.py) each keep to their own tab, and `tabs` marks them;
  3. a real (CDP) click, typing and a screenshot in background tabs;
  4. one agent's long `wait` doesn't hold the other agent's commands (per-tab queues);
  5. a subagent goes on in its parent's tab, and its `open` takes a new tab;
  6. a caller that can't tell who it is never takes a known agent's tab;
  7. drag and hold with real input in a background tab: a pointer drag by an offset, native HTML5 drag-and-drop onto
     another element, a slider, press and hold, a drag to an element out of view (the page scrolls), shift+click;
  8. `activate` (only when asked) shows the tab;
  9. how long one browser_* call through the MCP server takes.

Usage:
  python3 tests/live_browser.py [--chrome PATH] [--headful] [--keep]

macOS / Linux (Chrome talks over a pipe on fds 3/4). Stdlib only, Python 3.8+.
"""
from __future__ import annotations

import argparse
import http.server
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from typing import Any, Dict, List, Optional, Tuple

HERE = os.path.dirname(os.path.abspath(__file__))
PLUGIN = os.path.join(os.path.dirname(HERE), "antigravity-plus")
EXT_SRC = os.path.join(PLUGIN, "skills", "browser", "extension")
BROWSER_PY = os.path.join(PLUGIN, "skills", "browser", "scripts", "browser.py")
MCP_PY = os.path.join(PLUGIN, "mcp", "server.py")
HOOK_PY = os.path.join(PLUGIN, "hooks", "mcp_call.py")
PORT = 8767
CHROMES = ["/Applications/Google Chrome.app/Contents/MacOS/Google Chrome", "/usr/bin/google-chrome",
           "/usr/bin/google-chrome-stable", "/usr/bin/chromium", "/usr/bin/chromium-browser"]

PAGES = {
    "/user.html": "<title>User page</title><h1>The user's own page</h1>",
    "/a.html": ("<title>Page A</title><h1>Agent A page</h1><button onclick=\"this.textContent='A clicked '+(++window.n)\">"
                "Press A</button><script>window.n=0</script>"),
    "/b.html": "<title>Page B</title><h1>Agent B page</h1><input id=i placeholder='type here'>",
    "/c.html": "<title>Page C</title><h1>Unknown caller page</h1>",
    "/d.html": "<title>Page D</title><h1>Subagent page</h1>",
    "/drag.html": r"""<title>Drag page</title><style>
body{margin:0;font:14px sans-serif}
#box{position:absolute;left:20px;top:20px;width:80px;height:40px;background:#c33;color:#fff;touch-action:none}
#list{position:absolute;left:20px;top:110px;width:150px;margin:0;padding:0;list-style:none}
#list li{height:28px;border:1px solid #999;margin:2px;background:#eee}
#slider{position:absolute;left:220px;top:20px;width:200px;margin:0}
#hold{position:absolute;left:220px;top:60px;width:120px;height:30px}
#scroller{position:absolute;left:220px;top:110px;width:180px;height:180px;overflow:auto;border:1px solid #333}
.row{height:30px;border-bottom:1px solid #ccc;touch-action:none}
#shift{position:absolute;left:450px;top:20px}
#status{position:absolute;left:450px;top:60px;white-space:pre}
</style>
<div id=box role=button aria-label="Box">Box</div>
<ul id=list><li draggable=true>Item 1</li><li draggable=true>Item 2</li><li draggable=true>Item 3</li><li draggable=true>Item 4</li></ul>
<input id=slider type=range min=0 max=100 value=0 aria-label="Volume">
<button id=hold>Hold me</button>
<div id=scroller></div>
<button id=shift>Shift click me</button>
<pre id=status></pre>
<script>
const st = {};
const show = () => { document.getElementById('status').textContent = Object.entries(st).map(([k, v]) => k + ': ' + v).join('\n'); };
// a pointer drag with pointer capture, as drag libraries do
const box = document.getElementById('box'); let grab = null;
box.addEventListener('pointerdown', (e) => { grab = { x: e.clientX - box.offsetLeft, y: e.clientY - box.offsetTop }; box.setPointerCapture(e.pointerId); });
box.addEventListener('pointermove', (e) => { if (!grab) return; box.style.left = (e.clientX - grab.x) + 'px'; box.style.top = (e.clientY - grab.y) + 'px'; });
box.addEventListener('pointerup', () => { grab = null; st.box = box.offsetLeft + ',' + box.offsetTop; show(); });
// an HTML5 sortable list
let dragged = null;
for (const li of document.querySelectorAll('#list li')) {
  li.addEventListener('dragstart', (e) => { dragged = li; e.dataTransfer.setData('text/plain', li.textContent); e.dataTransfer.effectAllowed = 'move'; });
  li.addEventListener('dragover', (e) => e.preventDefault());
  li.addEventListener('drop', (e) => { e.preventDefault(); const text = e.dataTransfer.getData('text/plain'); if (dragged && dragged !== li) li.after(dragged);
    st.list = [...document.querySelectorAll('#list li')].map((x) => x.textContent.replace('Item ', '')).join(',') + ' (' + text + ')'; show(); });
}
const slider = document.getElementById('slider'); slider.addEventListener('input', () => { st.slider = slider.value; show(); });
const hb = document.getElementById('hold'); let t0 = 0;
hb.addEventListener('pointerdown', () => { t0 = performance.now(); });
hb.addEventListener('pointerup', () => { st.hold = performance.now() - t0 >= 800 ? 'long' : 'short'; show(); });
// rows in a scrolling box that scrolls itself near its edges while dragging, as sortable libraries do
const sc = document.getElementById('scroller');
for (let i = 1; i <= 30; i++) { const d = document.createElement('div'); d.textContent = 'Row ' + i; d.className = 'row'; d.tabIndex = 0; sc.appendChild(d); }
let row = null, timer = null;
sc.addEventListener('pointerdown', (e) => { if (e.target.classList.contains('row')) { row = e.target; sc.setPointerCapture(e.pointerId); } });
sc.addEventListener('pointermove', (e) => { if (!row) return; const r = sc.getBoundingClientRect();
  const speed = e.clientY > r.bottom - 25 ? 15 : e.clientY < r.top + 25 ? -15 : 0; clearInterval(timer); timer = speed ? setInterval(() => { sc.scrollTop += speed; }, 30) : null; });
sc.addEventListener('pointerup', (e) => { clearInterval(timer); if (!row) return;
  const under = document.elementsFromPoint(e.clientX, e.clientY).find((el) => el.classList && el.classList.contains('row') && el !== row);
  if (under) under.before(row); st.rows = row.textContent + ' before ' + (under ? under.textContent : '?'); row = null; show(); });
document.getElementById('shift').addEventListener('click', (e) => { st.click = e.shiftKey ? 'shift' : 'plain'; show(); });
</script>""",
}

results: List[bool] = []


def check(name: str, cond: bool, detail: Any = "") -> None:
    results.append(bool(cond))
    print(("✅ " if cond else "❌ ") + name + ("" if cond else f" — {str(detail)[:700]}"), flush=True)


class Page(http.server.BaseHTTPRequestHandler):
    def do_GET(self) -> None:  # noqa: N802
        body = PAGES.get(self.path.split("?")[0], "<h1>404</h1>").encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_a: Any) -> None:
        pass


class Chrome:
    """Chrome over --remote-debugging-pipe (fds 3/4, NUL-terminated JSON)."""

    def __init__(self, binary: str, profile: str, url: str, headful: bool) -> None:
        r3, w3 = os.pipe()
        r4, w4 = os.pipe()
        a, b = os.dup(r3), os.dup(w4)

        def pre() -> None:
            os.dup2(a, 3)
            os.dup2(b, 4)

        args = [binary, f"--user-data-dir={profile}", "--remote-debugging-pipe", "--enable-unsafe-extension-debugging",
                "--no-first-run", "--no-default-browser-check", url]
        if not headful:
            args.insert(1, "--headless=new")
        self.proc = subprocess.Popen(args, preexec_fn=pre, close_fds=False, stdout=subprocess.DEVNULL,
                                     stderr=subprocess.DEVNULL)
        for fd in (a, b, r3, w4):
            os.close(fd)
        self.wf = os.fdopen(w3, "wb", buffering=0)
        self.rf = os.fdopen(r4, "rb", buffering=0)
        self.waiters: Dict[int, Tuple[threading.Event, list]] = {}
        self.lock = threading.Lock()
        self.nid = 0
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self) -> None:
        buf = b""
        while True:
            chunk = self.rf.read(65536)
            if not chunk:
                return
            buf += chunk
            while b"\0" in buf:
                raw, buf = buf.split(b"\0", 1)
                msg = json.loads(raw)
                if "id" in msg:
                    with self.lock:
                        w = self.waiters.pop(msg["id"], None)
                    if w:
                        w[1].append(msg)
                        w[0].set()

    def send(self, method: str, params: Optional[dict] = None, timeout: float = 10.0, session: str = "") -> dict:
        with self.lock:
            self.nid += 1
            i = self.nid
            ev, box = threading.Event(), []
            self.waiters[i] = (ev, box)
        msg = {"id": i, "method": method, "params": params or {}, **({"sessionId": session} if session else {})}
        self.wf.write(json.dumps(msg).encode("utf-8") + b"\0")
        return box[0] if ev.wait(timeout) else {"timeout": True}

    def close(self) -> None:
        try:
            self.send("Browser.close", timeout=3)
        except Exception:
            pass
        time.sleep(0.5)
        self.proc.kill()


class Mcp:
    """The plugin's MCP server over stdio, as Antigravity runs it (one for every conversation)."""

    def __init__(self, env: dict) -> None:
        self.proc = subprocess.Popen([sys.executable, MCP_PY], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     stderr=subprocess.DEVNULL, env=env, text=True, encoding="utf-8")
        self.nid = 0
        self.lock = threading.Lock()
        self.request("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                    "clientInfo": {"name": "live_browser", "version": "1"}})

    def request(self, method: str, params: dict) -> dict:
        with self.lock:  # one at a time on this pipe: the parallel case uses two servers
            self.nid += 1
            assert self.proc.stdin and self.proc.stdout
            self.proc.stdin.write(json.dumps({"jsonrpc": "2.0", "id": self.nid, "method": method, "params": params})
                                  + "\n")
            self.proc.stdin.flush()
            while True:
                line = self.proc.stdout.readline()
                if not line:
                    return {}
                msg = json.loads(line)
                if msg.get("id") == self.nid:
                    return msg

    def tool(self, name: str, arguments: dict) -> Tuple[dict, float]:
        """A browser_* call as Antigravity makes it: the arguments go through hooks/mcp_call.py first."""
        cid = arguments.pop("_cid", None)
        parent = arguments.pop("_parent", None)
        if cid:
            payload = {"conversationId": cid, "toolCall": {"name": "call_mcp_tool", "args": {
                "ServerName": "antigravity-plus_tools", "ToolName": name, "Arguments": arguments}}}
            if parent:
                payload["parentConversationId"] = parent
            out = json.loads(subprocess.run([sys.executable, HOOK_PY], input=json.dumps(payload), capture_output=True,
                                            text=True, timeout=10).stdout)
            arguments = (out.get("overwrite") or {}).get("Arguments", arguments)
        t0 = time.time()
        res = self.request("tools/call", {"name": name, "arguments": arguments})
        took = time.time() - t0
        content = ((res.get("result") or {}).get("content") or [])
        text = next((c.get("text", "") for c in content if c.get("type") == "text"), "")
        try:
            data = json.loads(text)
        except ValueError:
            data = {"raw": text}
        if any(c.get("type") == "image" for c in content):
            data["image"] = True
        return data, took

    def close(self) -> None:
        self.proc.kill()


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--chrome", help="Chrome or Chromium binary")
    ap.add_argument("--headful", action="store_true", help="show the browser (default: headless)")
    ap.add_argument("--keep", action="store_true", help="keep the temp folder")
    a = ap.parse_args()
    if os.name == "nt":
        print("⏭️  macOS / Linux only (Chrome's debugging pipe on fds 3/4)")
        return 0
    binary = a.chrome or next((c for c in CHROMES if os.path.isfile(c)), "")
    if not binary:
        print("⏭️  no Chrome found — pass --chrome PATH")
        return 0

    work = tempfile.mkdtemp(prefix="agp-live-browser-")
    home = os.path.join(work, "home")
    os.makedirs(os.path.join(home, ".gemini", "antigravity-plus"))
    with open(os.path.join(home, ".gemini", "antigravity-plus", "settings.json"), "w", encoding="utf-8") as f:
        json.dump({"browserHub": {"port": PORT}}, f)
    ext = os.path.join(work, "extension")
    shutil.copytree(EXT_SRC, ext)
    hubs_js = os.path.join(ext, "hubs.js")
    with open(hubs_js, encoding="utf-8") as f:
        src = f.read()
    with open(hubs_js, "w", encoding="utf-8") as f:  # this copy pairs with the test hub only, never with yours
        f.write(src.replace("const LOCAL_PORTS = [8765, 8766, 8767, 8768, 8769];", f"const LOCAL_PORTS = [{PORT}];"))

    env = dict(os.environ, HOME=home, AGP_UPDATE_CHECK="off", PYTHONUTF8="1")
    for k in ("AGP_BROWSER_OWNER", "AGP_BROWSER_PARENT", "ANTIGRAVITY_CONVERSATION_ID", "CLAUDE_CODE_SESSION_ID"):
        env.pop(k, None)

    web = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Page)
    threading.Thread(target=web.serve_forever, daemon=True).start()
    site = f"http://127.0.0.1:{web.server_address[1]}"
    hub_log = open(os.path.join(work, "hub.log"), "w", encoding="utf-8")
    hub = subprocess.Popen([sys.executable, BROWSER_PY, "hub", "run", "--port", str(PORT)], env=env, stdout=hub_log,
                           stderr=subprocess.STDOUT)
    chrome = Chrome(binary, os.path.join(work, "profile"), f"{site}/user.html", a.headful)
    mcp_a = mcp_b = None

    def cli(*args: str, owner: str = "", timeout: float = 60) -> Tuple[dict, float]:
        e = dict(env, AGP_BROWSER_OWNER=owner) if owner else env
        t0 = time.time()
        r = subprocess.run([sys.executable, BROWSER_PY, "--json", *args], env=e, capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=timeout)
        took = time.time() - t0
        lines = r.stdout.strip().splitlines()
        try:
            return (json.loads(lines[-1]) if lines else {}), took
        except ValueError:
            return {"raw": r.stdout, "err": r.stderr}, took

    def tab_list(owner: str = "") -> List[dict]:
        out, _ = cli("page", "--tabs", owner=owner)
        return (out.get("data") or {}).get("tabs") or []

    def active_ids() -> List[int]:
        return [t["tabId"] for t in tab_list() if t.get("active")]

    def ref_of(tree: dict, words: str) -> str:
        for line in ((tree.get("data") or {}).get("text") or "").splitlines():
            if words in line and "[" in line:
                return line[line.rindex("[") + 1:line.rindex("]")]
        return ""

    try:
        time.sleep(2)
        r = chrome.send("Extensions.loadUnpacked", {"path": ext})
        check("the extension copy loads into the throw-away Chrome", "result" in r, r)
        for _ in range(60):
            if '"where": "local"' in json.dumps(cli("list")[0]):
                break
            time.sleep(1)
        check("it pairs with the test hub on its own", '"where": "local"' in json.dumps(cli("list")[0]), cli("list")[0])

        mcp_a = Mcp(env)
        mcp_b = Mcp(env)  # a second client on the same hub: the parallel case below
        oa, took_open = mcp_a.tool("browser_act", {"action": "open", "url": f"{site}/a.html", "_cid": "conv-A"})
        ta = (oa.get("data") or {}).get("tabId")
        check(f"agent A (MCP, named by the hook) opens a page ({took_open:.2f} s)", oa.get("ok") and ta, oa)
        ob, _ = cli("act", "open", f"{site}/b.html", owner="ag:conv-B")
        tb = (ob.get("data") or {}).get("tabId")
        check("agent B (a terminal's browser.py) gets its own new tab, not A's", ob.get("ok") and tb and tb != ta, ob)
        check("no agent tab became active: the user's tab stays as it is", not set(active_ids()) & {ta, tb},
              tab_list())
        marks = {t["tabId"]: (t.get("mine"), t.get("otherAgent")) for t in tab_list("ag:conv-A")}
        check("tabs marks A's tab [yours] and B's [another agent's] for A",
              marks.get(ta) == (True, None) and marks.get(tb) == (None, True), marks)

        pa, took_page = mcp_a.tool("browser_page", {"action": "text", "_cid": "conv-A"})
        pb, _ = cli("page", "--text", owner="ag:conv-B")
        check("a call without a tab: each agent reads its own page",
              "Agent A page" in json.dumps(pa) and "Agent B page" in json.dumps(pb), (pa, pb))

        tree, _ = mcp_a.tool("browser_page", {"action": "tree", "_cid": "conv-A"})
        ck, took_click = mcp_a.tool("browser_act", {"action": "click", "ref": ref_of(tree, "Press A"), "_cid": "conv-A"})
        after, _ = mcp_a.tool("browser_page", {"action": "text", "_cid": "conv-A"})
        check(f"a real (CDP) click in a background tab ({took_click:.2f} s)",
              ck.get("ok") and (ck.get("data") or {}).get("input") == "cdp" and "A clicked 1" in json.dumps(after),
              (ck, after))
        treeb, _ = cli("page", "--tree", owner="ag:conv-B")
        ty, _ = cli("act", "type", ref_of(treeb, "textbox"), "hello from B", owner="ag:conv-B")
        check("real typing in B's background tab", ty.get("ok") and (ty.get("data") or {}).get("input") == "cdp", ty)
        shot, took_shot = mcp_a.tool("browser_page", {"action": "shot", "tab": tb, "_cid": "conv-A"})
        check(f"a screenshot of a background tab, without showing it ({took_shot:.2f} s)",
              shot.get("image") and tb not in active_ids(), shot)

        box: Dict[str, Any] = {}

        def long_wait() -> None:
            box["a"] = mcp_a.tool("browser_act", {"action": "wait", "text": "never-appears", "timeout": 30,
                                                  "_cid": "conv-A"})

        th = threading.Thread(target=long_wait)
        th.start()
        time.sleep(1.0)
        pb2, took_b = mcp_b.tool("browser_page", {"action": "text", "_cid": "conv-B"})
        th.join()
        check(f"B's command runs while A's wait still runs (B {took_b:.1f} s, A {box['a'][1]:.1f} s)",
              "Agent B page" in json.dumps(pb2) and took_b < 4 and box["a"][1] > 7, (pb2, took_b, box["a"]))

        sub, _ = mcp_b.tool("browser_page", {"action": "text", "_cid": "conv-sub", "_parent": "conv-A"})
        check("a subagent without a tab of its own reads its parent's tab", "A clicked 1" in json.dumps(sub), sub)
        od, _ = mcp_b.tool("browser_act", {"action": "open", "url": f"{site}/d.html", "_cid": "conv-sub",
                                           "_parent": "conv-A"})
        td = (od.get("data") or {}).get("tabId")
        pa3, _ = mcp_a.tool("browser_page", {"action": "text", "_cid": "conv-A"})
        check("… and its open takes a new tab: the parent's page stays",
              od.get("ok") and td not in (ta, tb) and "A clicked 1" in json.dumps(pa3), (od, pa3))

        oc, _ = cli("act", "open", f"{site}/c.html")
        tc = (oc.get("data") or {}).get("tabId")
        check("a caller that can't tell who it is never takes a known agent's tab",
              oc.get("ok") and tc not in (ta, tb, td), oc)
        check("still no agent tab is active", not set(active_ids()) & {ta, tb, tc, td}, tab_list())
        # drag and hold, real input in a background tab: an agent of its own, a tab of its own
        dg = {"_cid": "conv-drag"}
        od2, _ = mcp_a.tool("browser_act", {"action": "open", "url": f"{site}/drag.html", **dg})
        tdr = (od2.get("data") or {}).get("tabId")
        dtree, _ = mcp_a.tool("browser_page", {"action": "tree", **dg})

        def status() -> str:
            got, _ = mcp_a.tool("browser_page", {"action": "text", **dg})
            return ((got.get("data") or {}).get("text") or json.dumps(got))

        check("draggable list items get refs in the tree", ref_of(dtree, "draggable \"Item 1\""), dtree)
        d1, took_drag = mcp_a.tool("browser_act", {"action": "drag", "ref": ref_of(dtree, "Box"), "dx": 100, "dy": 40,
                                                   **dg})
        check(f"drag an element by an offset: a pointer drag with pointer capture ({took_drag:.2f} s)",
              d1.get("ok") and (d1.get("data") or {}).get("input") == "cdp" and (d1.get("data") or {}).get("drag") == "mouse"
              and "box: 120,60" in status(), (d1, status()))
        d2, _ = mcp_a.tool("browser_act", {"action": "drag", "ref": ref_of(dtree, "Item 1"),
                                           "to": ref_of(dtree, "Item 3"), **dg})
        check("drag an HTML5 draggable onto another element: native drag-and-drop with its data",
              d2.get("ok") and (d2.get("data") or {}).get("drag") == "html5" and "list: 2,3,1,4 (Item 1)" in status(),
              (d2, status()))
        d3, _ = mcp_a.tool("browser_act", {"action": "drag", "ref": ref_of(dtree, "Volume"), "dx": 60, **dg})
        slider_at = next((ln.split(": ")[1] for ln in status().splitlines() if ln.startswith("slider: ")), "")
        check("drag a slider's thumb", d3.get("ok") and slider_at.isdigit() and 70 <= int(slider_at) <= 90,
              (d3, status()))
        h1, took_hold = mcp_a.tool("browser_act", {"action": "hold", "ref": ref_of(dtree, "Hold me"), "ms": 1000, **dg})
        check(f"press and hold ({took_hold:.2f} s)", h1.get("ok") and "hold: long" in status() and took_hold >= 1,
              (h1, status()))
        d4, took_far = mcp_a.tool("browser_act", {"action": "drag", "ref": ref_of(dtree, "Row 2"),
                                                  "to": ref_of(dtree, "Row 25"), **dg})
        check(f"drag to an element out of view: the page scrolls while the pointer waits at its edge ({took_far:.2f} s)",
              d4.get("ok") and (d4.get("data") or {}).get("scrolled") and "rows: Row 2 before Row 25" in status(),
              (d4, status()))
        c1, _ = mcp_a.tool("browser_act", {"action": "click", "ref": ref_of(dtree, "Shift click me"),
                                           "modifiers": "shift", **dg})
        check("shift+click", c1.get("ok") and "click: shift" in status(), (c1, status()))
        d5, _ = cli("act", "--tab", str(tdr), "drag", "130,80", "--dx", "-100", "--dy", "-40", owner="ag:conv-drag")
        check("browser.py act drag from a point by a negative offset", d5.get("ok") and "box: 20,20" in status(),
              (d5, status()))
        far, _ = mcp_a.tool("browser_act", {"action": "drag", "x": 50, "y": 40, "to": "5000,40", **dg})
        check("a point outside the window is refused before anything is pressed",
              not far.get("ok") and "outside the window" in json.dumps(far) and "box: 20,20" in status(), far)
        check("the drag agent's tab stayed in the background", tdr not in active_ids(), tab_list())

        # the DOM-event fallback (a background tab that doesn't take real input in time), run on the same page
        page_js = open(os.path.join(EXT_SRC, "page.js"), encoding="utf-8").read()
        at = page_js.index("async function domGesture(opts)")
        depth, end = 0, at
        for end in range(page_js.index("{", at), len(page_js)):
            depth += {"{": 1, "}": -1}.get(page_js[end], 0)
            if depth == 0:
                break
        dom_gesture = page_js[at:end + 1]
        target = next((t for t in chrome.send("Target.getTargets").get("result", {}).get("targetInfos", [])
                       if t.get("url", "").endswith("/drag.html")), {})
        sid = chrome.send("Target.attachToTarget", {"targetId": target.get("targetId", ""), "flatten": True}
                          ).get("result", {}).get("sessionId", "")

        def dom(opts: dict) -> Any:
            r = chrome.send("Runtime.evaluate", {"expression": f"({dom_gesture})({json.dumps(opts)})",
                                                 "awaitPromise": True, "returnByValue": True}, session=sid)
            return ((r.get("result") or {}).get("result") or {}).get("value", r)

        g1 = dom({"kind": "drag", "from": {"x": 60, "y": 40}, "to": {"x": 160, "y": 80}, "via": []})
        g2 = dom({"kind": "drag", "from": {"x": 60, "y": 125}, "to": {"x": 60, "y": 223}, "via": []})
        dom({"kind": "hold", "from": {"x": 280, "y": 75}, "ms": 200})
        short = status()
        g3 = dom({"kind": "hold", "from": {"x": 280, "y": 75}, "ms": 900})
        text_now = status()
        check("the DOM-event fallback: a pointer drag, an HTML5 drag-and-drop, a hold",
              (g1 or {}).get("kind") == "mouse" and "box: 120,60" in text_now
              and (g2 or {}).get("kind") == "html5" and (g2 or {}).get("dropped") and "(Item 2)" in text_now
              and "hold: short" in short and (g3 or {}).get("heldMs") == 900 and "hold: long" in text_now,
              (g1, g2, g3, short, text_now))

        av, _ = mcp_a.tool("browser_act", {"action": "activate", "tab": ta, "_cid": "conv-A"})
        check("activate (only when asked) shows A's tab", av.get("ok") and ta in active_ids(), (av, tab_list()))
        print(f"\nOne browser_* call through the MCP server: open {took_open:.2f} s, text {took_page:.2f} s, "
              f"click {took_click:.2f} s, screenshot {took_shot:.2f} s, drag {took_drag:.2f} s")
    finally:
        for m in (mcp_a, mcp_b):
            if m:
                m.close()
        chrome.close()
        hub.terminate()
        try:
            hub.wait(5)
        except subprocess.TimeoutExpired:
            hub.kill()
        hub_log.close()
        web.shutdown()
        if a.keep:
            print(f"kept: {work}")
        else:
            shutil.rmtree(work, ignore_errors=True)
    print(f"\n{sum(results)}/{len(results)} passed")
    return 0 if results and all(results) else 1


if __name__ == "__main__":
    sys.exit(main())
