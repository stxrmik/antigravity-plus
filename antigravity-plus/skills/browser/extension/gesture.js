// Mouse gestures for browser_act with real (CDP) input: press and hold, and drag — from a point or an element to
// another point, an element or an offset, through points on the way. Pages have two kinds of drag:
// - pointer / mouse drags (sliders, canvases, maps, most sortable lists and boards): press, moves with the button
//   down, release;
// - native HTML5 drag-and-drop (draggable="true"): Chrome hands it to the system's drag loop, which mouse events from
//   CDP can't drive. So drags are intercepted while the button is down (Input.setInterceptDrags), and a drag the page
//   starts goes on with Input.dispatchDragEvent: dragEnter, dragOver…, drop (as Playwright does).
// A target element out of view: the pointer waits at the edge toward it, so the page scrolls while dragging (sortable
// lists and Chrome's own drag-and-drop do), until the target shows up.
// io — background.js builds the real one from cdp.js and page.js, the tests a fake:
//   mouse(type, x, y, extra)            Input.dispatchMouseEvent
//   drag(type, x, y, data, modifiers)   Input.dispatchDragEvent
//   intercept(on) → bool                Input.setInterceptDrags; false: Chrome can't (plain mouse moves then)
//   dragData() → data | null            the drag the page started (Input.dragIntercepted), taken once
//   dragStarted() → bool                did the page start a native drag (a dragstart it didn't cancel)
//   locate() → { ok, x, y, visible, edge: { x, y }, error }   the target element now (with a target element only)
//   sleep(ms), now()

export class GestureError extends Error {
  constructor(code, message) {
    super(message);
    this.code = code;
  }
}

// Mutable for the tests.
export const tuning = {
  stepPx: 12,       // one mouse move per this many px
  liftMoves: 5,     // the first few px in short moves: a page starts a drag past a threshold, some after several moves
  liftPx: 24,
  askPx: 10,        // how far the pointer goes before the page is asked whether a native drag started
  maxMoves: 400,    // in all
  moveMs: 12,       // between moves: a frame, for pages that follow the pointer on requestAnimationFrame
  dragWaitMs: 1000, // for Chrome's word on a native drag the page started
  dropMs: 120,      // over the end before the button goes up
  edgeMs: 100,      // between moves while waiting at an edge for the page to scroll
  stuckMs: 2500,    // the target doesn't come closer for this long while waiting at the edge: give up
  followTries: 8,   // after a scroll: how many times the pointer goes after a target that still moves
};

const dist = (a, b) => Math.hypot(b.x - a.x, b.y - a.y);
const toward = (a, b, d) => {
  const len = dist(a, b);
  return len <= d ? { x: b.x, y: b.y } : { x: a.x + ((b.x - a.x) * d) / len, y: a.y + ((b.y - a.y) * d) / len };
};
const point = (p) => ({ x: Math.round(p.x), y: Math.round(p.y) });

// o: { from, to | null, via: [points], aim (where a target element was planned to be: its middle or the edge
// toward it), locate (target element) | null, button, modifiers (CDP mask), hold (ms before moving), steps, deadline,
// label (how the result names the target) }.
// Returns { from, to, kind: "html5" | "mouse", moves, scrolled, note }.
export async function drag(io, o) {
  const t = { ...tuning, ...(o.tuning || {}) };
  const btn = o.button === "right" ? "right" : "left";
  const mask = btn === "right" ? 2 : 1;
  const mods = Number(o.modifiers) || 0;
  const deadline = Number(o.deadline) || io.now() + 30000;
  const via = Array.isArray(o.via) ? o.via : [];
  const start = { x: o.from.x, y: o.from.y };
  const label = o.label || "the target";
  let pos = { ...start };
  let native = null;  // the page's HTML5 drag, once Chrome caught it
  let asked = false;
  let missed = false;  // the page started a native drag that Chrome didn't hand over
  let pressed = false;
  let letGo = false;  // the drop or release was sent: whatever came of it, it isn't undone
  let canIntercept = false;
  let moves = 0;
  let scrolled = false;

  // One move per stepPx, or per `steps` over the whole planned way; never more than maxMoves in all.
  const planned = [start, ...via, o.to || o.aim].filter(Boolean)
    .reduce((acc, p, i, all) => (i ? acc + dist(all[i - 1], p) : 0), 0);
  let stepPx = Number(o.steps) > 0 ? Math.max(1, planned / Number(o.steps)) : t.stepPx;
  stepPx = Math.max(stepPx, planned / t.maxMoves);

  const checkTime = () => {
    if (io.now() > deadline) {
      throw new GestureError("timeout", `The drag didn't finish in the call's time; pass a longer timeout.`);
    }
  };

  const startNative = async (data) => {
    native = data;
    await io.drag("dragEnter", pos.x, pos.y, native, mods);
  };

  const step = async (x, y) => {
    pos = { x, y };
    moves += 1;
    if (native) {
      await io.drag("dragOver", x, y, native, mods);
      return;
    }
    await io.mouse("mouseMoved", x, y, { button: btn, buttons: mask, modifiers: mods });
    if (!canIntercept) return;
    const data = io.dragData();
    if (data) {
      await startNative(data);
    } else if (!asked && dist(start, pos) >= t.askPx) {
      asked = true;
      if (await io.dragStarted()) {
        // the page started a native drag: Chrome's word on it may come a moment after the move
        const until = io.now() + t.dragWaitMs;
        let got = io.dragData();
        while (!got && io.now() < until) {
          await io.sleep(20);
          got = io.dragData();
        }
        if (got) await startNative(got);
        else missed = true;
      }
    }
  };

  const glide = async (p, count = 0) => {
    const from = { ...pos };
    const n = Math.max(1, count || Math.ceil(dist(from, p) / stepPx));
    for (let i = 1; i <= n; i += 1) {
      checkTime();
      await step(from.x + ((p.x - from.x) * i) / n, from.y + ((p.y - from.y) * i) / n);
      if (t.moveMs) await io.sleep(t.moveMs);
    }
  };

  // To the target element: measured now (the page may have made room or shown drop zones once the drag started); out
  // of view, the pointer waits at the edge toward it until the page scrolls it in.
  const reach = async () => {
    let seen = "";
    let since = io.now();
    let wiggle = 1;
    for (;;) {
      checkTime();
      const at = await io.locate();
      if (!at || !at.ok) throw new GestureError("failed", (at && at.error) || `${label} is gone from the page.`);
      if (at.visible) {
        await glide(at);
        if (!scrolled) return;
        // the page scrolled: it may still be scrolling under the pointer near the edge, so follow the target until it
        // stays put (without a scroll, following would make a sortable list swap back and forth)
        let lost = false;
        for (let i = 0; i < t.followTries; i += 1) {
          await io.sleep(t.edgeMs);
          checkTime();
          const now = await io.locate();
          if (!now || !now.ok || !now.visible) {
            lost = true;  // scrolled out of view again: back to the edge
            break;
          }
          if (dist(pos, now) < 3) break;
          await glide(now);
        }
        if (!lost) return;
        continue;
      }
      scrolled = true;
      const key = `${Math.round(at.x)},${Math.round(at.y)}`;
      if (key !== seen) {
        seen = key;
        since = io.now();
      } else if (io.now() - since > t.stuckMs) {
        throw new GestureError(
          "failed",
          `${label} stays out of view: the page doesn't scroll while dragging at its edge. Scroll so both ends fit ` +
            "in the window (browser_act scroll), or drag to a point (to: \"x,y\") in steps.",
        );
      }
      if (dist(pos, at.edge) > 2) {
        await glide(at.edge);
      } else {
        // keep the events coming: pages scroll on pointer moves, Chrome on repeated dragover
        await step(at.edge.x + wiggle, at.edge.y + wiggle);
        wiggle = -wiggle;
        await io.sleep(t.edgeMs);
      }
    }
  };

  // Never leave the page with the button down or a drag in the air: a native drag is cancelled, a mouse drag goes back
  // to where it started (where a sortable list puts the item back) and lets go there.
  const undo = async () => {
    try {
      if (native) {
        await io.drag("dragCancel", pos.x, pos.y, native, mods);
      } else {
        if (dist(pos, start) > 1) {
          const back = { ...pos };
          for (let i = 1; i <= 4; i += 1) {
            await io.mouse("mouseMoved", back.x + ((start.x - back.x) * i) / 4, back.y + ((start.y - back.y) * i) / 4,
              { button: btn, buttons: mask, modifiers: mods });
          }
        }
        await io.mouse("mouseReleased", start.x, start.y, { button: btn, buttons: 0, clickCount: 1, modifiers: mods });
      }
    } catch (_err) {
      // The page doesn't answer: nothing more to do.
    }
  };

  await io.mouse("mouseMoved", pos.x, pos.y, { button: "none", buttons: 0, modifiers: mods });
  canIntercept = btn === "left" && (await io.intercept(true));
  try {
    await io.mouse("mousePressed", pos.x, pos.y, { button: btn, buttons: mask, clickCount: 1, modifiers: mods });
    pressed = true;
    if (Number(o.hold) > 0) await io.sleep(Number(o.hold));
    const first = via[0] || o.to || o.aim;
    if (first && dist(pos, first) >= 1) await glide(toward(pos, first, t.liftPx), t.liftMoves);
    for (const p of via) await glide(p);
    if (o.locate) await reach();
    else if (o.to) await glide(o.to);
    // one more move on the spot: pages that take a drop only after a move over the target (dragover, a hover state)
    const end = { ...pos };
    await step(end.x + 1, end.y);
    if (t.moveMs) await io.sleep(t.moveMs);
    await step(end.x, end.y);
    await io.sleep(t.dropMs);
    letGo = true;
    if (native) await io.drag("drop", pos.x, pos.y, native, mods);
    else await io.mouse("mouseReleased", pos.x, pos.y, { button: btn, buttons: 0, clickCount: 1, modifiers: mods });
    pressed = false;
  } catch (err) {
    if (pressed && err && typeof err === "object") {
      err.delivered = true;  // the page has had input: background.js doesn't start over with DOM events
      if (!(err instanceof GestureError)) err.method = "";
    }
    if (pressed && !letGo) {
      await undo();
      if (err && typeof err === "object") {
        const how = native ? "cancelled" : "the pointer went back to where it started and let go there";
        err.message = `${err.message} The drag was undone: ${how}; check the page (browser_page shot).`;
      }
    }
    throw err;
  } finally {
    if (canIntercept) await Promise.resolve(io.intercept(false)).catch(() => {});
  }
  const note = missed
    ? "the page started a native drag-and-drop that Chrome didn't hand over, so it may not have dropped: check the page"
    : "";
  return { from: point(start), to: point(pos), kind: native ? "html5" : "mouse", moves, scrolled, note };
}

// Press at a point, wait `ms`, let go there. o: { x, y, ms, button, modifiers, deadline }.
export async function hold(io, o) {
  const btn = o.button === "right" ? "right" : "left";
  const mask = btn === "right" ? 2 : 1;
  const mods = Number(o.modifiers) || 0;
  const ms = Math.max(0, Number(o.ms) || 0);
  if (o.deadline && io.now() + ms > Number(o.deadline)) {
    throw new GestureError("timeout", `A ${ms} ms hold doesn't fit in the call's time; pass a longer timeout.`);
  }
  await io.mouse("mouseMoved", o.x, o.y, { button: "none", buttons: 0, modifiers: mods });
  await io.mouse("mousePressed", o.x, o.y, { button: btn, buttons: mask, clickCount: 1, modifiers: mods });
  try {
    await io.sleep(ms);
  } finally {
    await io.mouse("mouseReleased", o.x, o.y, { button: btn, buttons: 0, clickCount: 1, modifiers: mods });
  }
  return { x: Math.round(o.x), y: Math.round(o.y), heldMs: ms };
}
