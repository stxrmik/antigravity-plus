"""Drag and hold in a real browser through the extension: gesture.js against a fake CDP (a mouse drag, an HTML5
drag-and-drop caught by Chrome's drag interception, a target out of view the page scrolls to, undoing a drag that
can't finish, hold), the modifier keys, background.js's ops, the CLI (`browser.py act drag|hold`) and MCP
(`browser_act` drag / hold)."""
from __future__ import annotations

import contextlib
import io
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
    "function ok(c, m) { if (!c) throw new Error('FAIL ' + m); }\n"
)


def run_js(name: str, body: str, marker: str) -> tuple:
    path = os.path.join(SP, name)
    with open(path, "w", encoding="utf-8") as f:
        f.write(PRELUDE + body + f"\nsay({json.dumps(marker)});\n")
    r = subprocess.run([js_engine, path] if node_bin else [js_engine, "-m", path], capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=60)
    return r.returncode == 0 and marker in r.stdout, (r.stdout + r.stderr)[-1500:]


# ── 1. gesture.js against a fake CDP: what reaches the page, in what order ──
if js_engine:
    passed, out = run_js("gesture_probe.mjs", f"""
const G = await import({json.dumps(spec_of("gesture.js"))});
const K = await import({json.dumps(spec_of("keys.js"))});
Object.assign(G.tuning, {{ moveMs: 0, dropMs: 0, edgeMs: 0, dragWaitMs: 50, stuckMs: 40 }});

// a fake io: a clock that moves only when the gesture sleeps, every call written down
function fakeIO(opts = {{}}) {{
  let clock = 0;
  const log = [];
  const io = {{
    log,
    mouse: async (type, x, y, extra) => {{
      if (opts.stuck && type === opts.stuck) {{ const e = new Error('stuck'); e.code = 'page_busy'; e.method = 'Input.dispatchMouseEvent'; throw e; }}
      log.push({{ k: 'mouse', type, x, y, ...extra }});
    }},
    drag: async (type, x, y, data, modifiers) => {{ log.push({{ k: 'drag', type, x, y, data, modifiers }}); }},
    intercept: async (on) => {{ log.push({{ k: 'intercept', on }}); return opts.intercept !== false; }},
    dragData: () => (opts.dragData ? opts.dragData(log, clock) : null),
    dragStarted: async () => {{ log.push({{ k: 'asked' }}); return Boolean(opts.started); }},
    locate: opts.locate ? async () => opts.locate(log, clock) : null,
    sleep: async (ms) => {{ clock += Math.max(1, ms); }},
    now: () => clock,
  }};
  return io;
}}
const mouse = (log, type) => log.filter((e) => e.k === 'mouse' && (!type || e.type === type));
const last = (a) => a[a.length - 1];

// a plain mouse drag: hover, press, moves with the button down, release at the end; interception on, then off
let io = fakeIO();
let r = await G.drag(io, {{ from: {{ x: 10, y: 10 }}, to: {{ x: 210, y: 10 }}, modifiers: 8 }});
const moved = mouse(io.log, 'mouseMoved');
ok(io.log[0].type === 'mouseMoved' && io.log[0].buttons === 0, 'hover first: ' + JSON.stringify(io.log[0]));
ok(io.log[1].k === 'intercept' && io.log[1].on === true && last(io.log).k === 'intercept' && last(io.log).on === false, 'interception on, then off');
ok(mouse(io.log, 'mousePressed').length === 1 && mouse(io.log, 'mousePressed')[0].buttons === 1, 'one press, left button');
ok(moved.slice(1).every((e) => e.buttons === 1 && e.button === 'left'), 'moves carry the button down');
ok(moved.length >= 1 + 5 + 10, 'the first px in short moves, then one per ~12 px: ' + moved.length);
ok(moved[1].x - 10 < 6, 'the first move is short (a page starts a drag past a few px): ' + moved[1].x);
const rel = mouse(io.log, 'mouseReleased');
ok(rel.length === 1 && rel[0].x === 210 && rel[0].y === 10 && rel[0].buttons === 0, 'released at the end: ' + JSON.stringify(rel));
ok(io.log.filter((e) => e.k === 'mouse').every((e) => e.modifiers === 8), 'shift is held on every event');
ok(r.kind === 'mouse' && r.to.x === 210 && r.from.x === 10 && !r.scrolled && io.log.some((e) => e.k === 'asked'), 'result: ' + JSON.stringify(r));

// HTML5 drag-and-drop: once Chrome hands the drag over, dragEnter / dragOver… / drop — and no mouse release
let handed = false;
io = fakeIO({{ dragData: (log) => {{ if (!handed && mouse(log, 'mouseMoved').length >= 3) {{ handed = true; return {{ items: [], dragOperationsMask: 1 }}; }} return null; }} }});
r = await G.drag(io, {{ from: {{ x: 10, y: 10 }}, to: {{ x: 110, y: 60 }} }});
const drags = io.log.filter((e) => e.k === 'drag');
ok(r.kind === 'html5' && drags[0].type === 'dragEnter' && last(drags).type === 'drop', 'dragEnter … drop: ' + JSON.stringify(drags.map((d) => d.type)));
ok(drags.slice(1, -1).every((d) => d.type === 'dragOver') && drags.length > 5 && drags.every((d) => d.data && d.data.dragOperationsMask === 1), 'dragOver with the page\\'s drag data');
ok(last(drags).x === 110 && last(drags).y === 60 && mouse(io.log, 'mouseReleased').length === 0, 'dropped at the end, no mouse release');

// Chrome's word on the drag comes a moment after the move: the page said it started one, so the gesture waits for it
let asks = 0;
io = fakeIO({{ started: true, dragData: (log, clock) => (log.some((e) => e.k === 'asked') && ++asks > 3 ? {{ items: [] }} : null) }});
r = await G.drag(io, {{ from: {{ x: 0, y: 0 }}, to: {{ x: 0, y: 100 }} }});
ok(r.kind === 'html5' && !r.note, 'a late word on the drag is waited for: ' + JSON.stringify(r));
// … and never comes: a mouse drag, with a note
io = fakeIO({{ started: true }});
r = await G.drag(io, {{ from: {{ x: 0, y: 0 }}, to: {{ x: 0, y: 100 }} }});
ok(r.kind === 'mouse' && /didn't hand over/.test(r.note), 'a native drag Chrome never handed over is said: ' + r.note);

// a Chrome that can't intercept, and the right button: plain mouse moves, nobody asked
io = fakeIO({{ intercept: false }});
r = await G.drag(io, {{ from: {{ x: 0, y: 0 }}, to: {{ x: 50, y: 0 }} }});
ok(r.kind === 'mouse' && !io.log.some((e) => e.k === 'asked'), 'no interception: a mouse drag');
io = fakeIO();
await G.drag(io, {{ from: {{ x: 0, y: 0 }}, to: {{ x: 50, y: 0 }}, button: 'right' }});
ok(!io.log.some((e) => e.k === 'intercept') && mouse(io.log, 'mousePressed')[0].button === 'right' && mouse(io.log, 'mousePressed')[0].buttons === 2, 'right button: buttons 2, no interception');

// through points on the way (a drawing): each one is reached
io = fakeIO();
r = await G.drag(io, {{ from: {{ x: 0, y: 0 }}, via: [{{ x: 100, y: 0 }}, {{ x: 100, y: 100 }}], to: {{ x: 0, y: 100 }} }});
const pts = mouse(io.log, 'mouseMoved').map((e) => `${{Math.round(e.x)}},${{Math.round(e.y)}}`);
ok(pts.includes('100,0') && pts.includes('100,100') && r.to.x === 0 && r.to.y === 100, 'the path\\'s points are passed: ' + pts.join(' '));
// steps: about that many moves on the way
io = fakeIO();
await G.drag(io, {{ from: {{ x: 0, y: 0 }}, to: {{ x: 300, y: 0 }}, steps: 3 }});
ok(mouse(io.log, 'mouseMoved').length <= 1 + 5 + 3 + 2, 'steps caps the moves: ' + mouse(io.log, 'mouseMoved').length);

// a target element out of view: the pointer waits at the edge while the page scrolls it in, then goes to it
let y = 900;
io = fakeIO({{ locate: () => {{ y = Math.max(300, y - 150); return y > 600 ? {{ ok: true, x: 50, y, visible: false, edge: {{ x: 50, y: 590 }} }} : {{ ok: true, x: 50, y, visible: true }}; }} }});
r = await G.drag(io, {{ from: {{ x: 50, y: 100 }}, aim: {{ x: 50, y: 590 }}, locate: true && io.locate, label: 'Element "r9"' }});
ok(r.scrolled && r.to.y === y && mouse(io.log, 'mouseMoved').some((e) => e.y === 590 || e.y === 591 || e.y === 589), 'waited at the edge, then reached the target: ' + JSON.stringify(r));
ok(last(mouse(io.log)).type === 'mouseReleased' && last(mouse(io.log)).y === y, 'dropped on the target where it is now');

// … that never comes: an error that says so, and the drag is undone (back to the start, let go there)
io = fakeIO({{ locate: () => ({{ ok: true, x: 50, y: 2000, visible: false, edge: {{ x: 50, y: 590 }} }}) }});
let err = null;
try {{ await G.drag(io, {{ from: {{ x: 50, y: 100 }}, aim: {{ x: 50, y: 590 }}, locate: io.locate, label: 'Element "r9"' }}); }} catch (e) {{ err = e; }}
ok(err && err.code === 'failed' && /r9" stays out of view/.test(err.message) && /undone/.test(err.message) && err.delivered, 'stuck target: ' + (err && err.message));
const rel2 = mouse(io.log, 'mouseReleased');
ok(rel2.length === 1 && rel2[0].x === 50 && rel2[0].y === 100, 'let go where it started: ' + JSON.stringify(rel2));
ok(last(io.log).k === 'intercept' && last(io.log).on === false, 'interception off after an error too');
// a native drag that can't finish is cancelled
handed = false;
io = fakeIO({{ dragData: () => (handed ? null : (handed = true, {{ items: [] }})), locate: () => ({{ ok: true, x: 50, y: 2000, visible: false, edge: {{ x: 50, y: 590 }} }}) }});
err = null;
try {{ await G.drag(io, {{ from: {{ x: 50, y: 100 }}, aim: {{ x: 50, y: 590 }}, locate: io.locate }}); }} catch (e) {{ err = e; }}
ok(err && last(io.log.filter((e) => e.k === 'drag')).type === 'dragCancel' && mouse(io.log, 'mouseReleased').length === 0, 'a native drag is cancelled');
// the target is gone from the page
io = fakeIO({{ locate: () => ({{ ok: false, error: 'Element "r9" was not found' }}) }});
err = null;
try {{ await G.drag(io, {{ from: {{ x: 0, y: 0 }}, aim: {{ x: 0, y: 50 }}, locate: io.locate }}); }} catch (e) {{ err = e; }}
ok(err && /r9" was not found/.test(err.message), 'a target gone from the page: ' + (err && err.message));
// out of time: a timeout error, undone
io = fakeIO();
err = null;
try {{ await G.drag(io, {{ from: {{ x: 0, y: 0 }}, to: {{ x: 1000, y: 0 }}, deadline: 5, tuning: {{ moveMs: 1 }} }}); }} catch (e) {{ err = e; }}
ok(err && err.code === 'timeout' && mouse(io.log, 'mouseReleased').length === 1, 'past its deadline: ' + (err && err.message));
// a press the hidden tab doesn't take: rethrown as it is (background.js falls back to DOM events), nothing to undo
io = fakeIO({{ stuck: 'mousePressed' }});
err = null;
try {{ await G.drag(io, {{ from: {{ x: 0, y: 0 }}, to: {{ x: 50, y: 0 }} }}); }} catch (e) {{ err = e; }}
ok(err && err.code === 'page_busy' && err.method === 'Input.dispatchMouseEvent' && !err.delivered && !/undone/.test(err.message), 'a stuck press: DOM fallback allowed');
// … a move that gets stuck after the press: no DOM rerun of a half-done drag
io = fakeIO({{ stuck: 'mouseMoved' }});
err = null;
try {{ await G.drag(io, {{ from: {{ x: 0, y: 0 }}, to: {{ x: 50, y: 0 }} }}); }} catch (e) {{ err = e; }}
ok(err && err.code === 'page_busy', 'a stuck hover fails as it is');

// hold: press, wait, let go at the same spot
io = fakeIO();
r = await G.hold(io, {{ x: 30, y: 40, ms: 1500, modifiers: 2 }});
ok(io.log.map((e) => e.type).join() === 'mouseMoved,mousePressed,mouseReleased' && r.heldMs === 1500, 'hold: ' + JSON.stringify(io.log));
ok(io.log.every((e) => e.x === 30 && e.y === 40 && e.modifiers === 2), 'hold: one spot, ctrl held');
err = null;
try {{ await G.hold(fakeIO(), {{ x: 1, y: 1, ms: 5000, deadline: 1000 }}); }} catch (e) {{ err = e; }}
ok(err && err.code === 'timeout' && /longer timeout/.test(err.message), 'a hold longer than the call fails before pressing');

// modifier keys
const m = K.parseModifiers('Shift+alt');
ok(m.mask === 9 && m.flags.shiftKey && m.flags.altKey && !m.flags.metaKey, 'shift+alt: ' + JSON.stringify(m));
ok(K.parseModifiers('cmd').mask === 4 && K.parseModifiers('').mask === 0 && K.parseModifiers('ctrl shift').mask === 10, 'cmd, none, a space between');
let bad = null;
try {{ K.parseModifiers('shift+space'); }} catch (e) {{ bad = e; }}
ok(bad && /Unknown modifier key "space"/.test(bad.message), 'an unknown key names the known ones');
""", "gesture-ok")
    check(f"gesture.js: mouse drag, HTML5 drag-and-drop through Chrome's interception, a target the page scrolls to, "
          f"undo when it can't finish, hold, modifier keys ({ENGINE})", passed, out)
else:
    print("⏭️  no JS engine — skipping the gesture.js runtime tests")

# ── 2. background.js / page.js / cdp.js: the ops are wired ──
bg = read_text(os.path.join(EXT, "background.js"))
cdp_src = read_text(os.path.join(EXT, "cdp.js"))
page_src = read_text(os.path.join(EXT, "page.js"))


def op_body(name: str) -> str:
    m = re.search(r'\n    case "' + name + r'": \{([\s\S]*?)\n    case "', bg)
    return m.group(1) if m else ""


check("drag and hold send real input in a background tab too (DOM events only if it's stuck), with the overlay "
      "letting the pointer through",
      all("return realInput(tab," in op_body(o) and "cdp.withClickThrough(tab.id" in op_body(o) for o in ("drag", "hold"))
      and "gesture.drag(io," in op_body("drag") and "gesture.hold(io," in op_body("hold")
      and "domGesture" in op_body("drag") and "domGesture" in op_body("hold"))
check("drag plans both ends on the page first and gives the gesture the call's deadline",
      'dragPage, [{\n        mode: "plan"' in op_body("drag") and "deadline," in op_body("drag")
      and 'mode: "locate", ref: toRef' in op_body("drag") and 'mode: "probe"' in op_body("drag"))
check("cdp.js catches the drag a page starts (Input.dragIntercepted) and forgets it with the tab",
      'method === "Input.dragIntercepted"' in cdp_src and '"Input.setInterceptDrags"' in cdp_src
      and '"Input.dispatchDragEvent"' in cdp_src and cdp_src.count("draggedData.delete(tabId)") >= 3)
check("click takes modifier keys too, real and DOM",
      "modifiers: mods.mask" in op_body("click") and "flags: mods.flags" in op_body("click")
      and "...((opts && opts.flags) || {})" in page_src)
check("page.js: dragPage and domGesture are self-contained (executeScript sends a function's own source)",
      "export function dragPage(opts)" in page_src and "export async function domGesture(opts)" in page_src)

# ── 3. The CLI: browser.py act drag | hold ──
sys.path.insert(0, SCRIPTS)
import browser as B  # noqa: E402

sent = []


def fake_call(browser, op, op_args, timeout=0):
    sent.append((op, dict(op_args)))
    return {"ok": True, "browser": {"id": "b1", "where": "local"},
            "data": {"tabId": 4, "url": "http://x", "title": "X", "from": {"x": 1, "y": 2}, "to": {"x": 3, "y": 4},
                     "drag": "html5", "heldMs": 700, "x": 5, "y": 6}}


real_call = B._do_call
B._do_call = fake_call
try:
    outs = []
    for argv in (["act", "-t", "4", "drag", "r1", "r7", "--hold", "300", "--modifiers", "alt"],
                 ["act", "drag", "10,20", "--dx", "-200", "--dy", "0"],
                 ["act", "drag", "r1", "640,360", "--steps", "8", "--right"],
                 ["act", "drag", "5,5", "--path", "10,10 20,20;30,10"],
                 ["act", "hold", "r3", "--ms", "700"],
                 ["act", "click", "r2", "--modifiers", "shift"]):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = B.main(argv)
        outs.append((rc, buf.getvalue()))
    with contextlib.redirect_stderr(io.StringIO()):
        rc_none = B.main(["act", "drag", "r1"])
        rc_both = B.main(["act", "drag", "r1", "r2", "--dx", "5"])
finally:
    B._do_call = real_call
want = [
    ("drag", {"tabId": 4, "ref": "r1", "to": "r7", "hold": 300, "modifiers": "alt"}),
    ("drag", {"x": 10.0, "y": 20.0, "dx": -200.0, "dy": 0.0}),
    ("drag", {"ref": "r1", "toX": 640.0, "toY": 360.0, "steps": 8, "button": "right"}),
    ("drag", {"x": 5.0, "y": 5.0, "path": [[10.0, 10.0], [20.0, 20.0], [30.0, 10.0]]}),
    ("hold", {"ref": "r3", "ms": 700}),
    ("click", {"ref": "r2", "modifiers": "shift"}),
]
check("browser.py act drag / hold / click --modifiers send what the extension takes", sent == want, sent)
check("… and say what happened",
      all(rc == 0 for rc, _ in outs) and "HTML5 drag-and-drop from 1,2 to 3,4" in outs[0][1]
      and "held 700 ms at 5,6" in outs[4][1], outs)
check("a drag without where to, or with both a target and an offset, is a usage error",
      rc_none == B.EXIT_USER and rc_both == B.EXIT_USER and len(sent) == len(want), (rc_none, rc_both))

# ── 4. MCP: browser_act drag / hold reach browser.py intact ──
sys.path.insert(0, os.path.join(PLUGIN, "mcp"))
import server as S  # noqa: E402

runs = []
real_run = S._browser_run
S._browser_run = lambda argv, timeout: (runs.append((list(argv), timeout)) or (0, "{}"))
try:
    calls = [
        {"action": "drag", "ref": "r1", "to": "r7", "hold": 250, "modifiers": "shift"},
        {"action": "drag", "x": 10, "y": 20, "dx": -200},
        {"action": "drag", "ref": "r1", "to": "640,360", "steps": 6, "right": True},
        {"action": "drag", "x": 1, "y": 2, "path": [[10, 10], [20, 30]]},
        {"action": "drag", "ref": "-r1", "path": "10,10 20,30"},
        {"action": "hold", "ref": "r3", "ms": 800},
        {"action": "hold", "x": 5, "y": 6, "ms": 45000},
        {"action": "click", "ref": "r2", "modifiers": "ctrl+shift"},
    ]
    for c in calls:
        S.t_browser_act(dict(c, tab=7))
    errs = []
    for c in ({"action": "drag", "ref": "r1"}, {"action": "drag", "ref": "r1", "to": "r2", "dy": 5},
              {"action": "hold"}, {"action": "drag", "x": 1, "y": 2, "path": [["a"]]}):
        try:
            S.t_browser_act(c)
            errs.append(None)
        except S.ToolError as e:
            errs.append(str(e))
finally:
    S._browser_run = real_run

parsed = []
for argv, _ in runs:
    with contextlib.redirect_stderr(io.StringIO()):
        parsed.append(vars(B._build_parser().parse_args(["--json", *argv])))
p0, p1, p2, p3, p4, p5, p6, p7 = parsed
check("browser_act drag: from an element to an element, held first, with shift",
      p0["act_cmd"] == "drag" and p0["source"] == "r1" and p0["target"] == "r7" and p0["hold"] == 250
      and p0["modifiers"] == "shift" and p0["tab"] == 7, p0)
check("… from a point by a negative offset (no argparse trouble with «-200»)",
      p1["source"] == "10,20" and p1["dx"] == -200 and p1["dy"] == 0 and p1["target"] is None, p1)
check("… to a point, in so many steps, with the right button",
      p2["target"] == "640,360" and p2["steps"] == 6 and p2["right"] is True, p2)
check("… along a path given as points or as a string, a ref that starts with «-» intact",
      p3["path"] == "10,10 20,30" and p4["path"] == "10,10 20,30" and p4["source"] == "-r1", (p3, p4))
check("browser_act hold: how long; a long hold gets a longer call timeout",
      p5["act_cmd"] == "hold" and p5["target"] == "r3" and p5["ms"] == 800 and p5["timeout"] == 30
      and p6["target"] == "5,6" and p6["ms"] == 45000 and p6["timeout"] == 55 and runs[6][1] == 70, (p5, p6, runs[6]))
check("browser_act click: modifier keys", p7["act_cmd"] == "click" and p7["modifiers"] == "ctrl+shift", p7)
check("browser_act drag / hold say what's missing",
      errs[0] and "needs where to" in errs[0] and errs[1] and "not both" in errs[1]
      and errs[2] and "requires `ref`" in errs[2] and errs[3] and "takes points" in errs[3], errs)
schema = next(t for t in S.TOOLS if t["name"] == "browser_act")
props = schema["properties"]
check("browser_act's schema lists drag and hold with their arguments",
      {"drag", "hold"} <= set(props["action"]["enum"]) and all(k in props for k in ("to", "dx", "dy", "path", "hold",
                                                                                     "steps", "modifiers"))
      and "drag" in schema["description"], props["action"]["enum"])

sys.exit(0 if ok else 1)
