// Chrome Debugger Protocol (CDP) controller:
// - Attaches on first op, detaches on tab close / setting change / control off.
// - Maintains per-tab ring buffers (200 entries) for console and network events.
// - Dispatches real input events (mouse, keyboard, wheel, text), screenshots, and JS evaluation.

import { parseKeyCombo } from "./keys.js";

const CDP_VERSION = "1.3";
const MAX_BUFFER = 200;

const attachedTabs = new Set();
const attachingTabs = new Map();
const consoleBuffers = new Map();
const networkBuffers = new Map();
const networkInFlight = new Map();

function pushRing(map, tabId, entry) {
  let buf = map.get(tabId);
  if (!buf) {
    buf = [];
    map.set(tabId, buf);
  }
  buf.push(entry);
  if (buf.length > MAX_BUFFER) {
    buf.splice(0, buf.length - MAX_BUFFER);
  }
}

function formatRemoteArg(arg) {
  if (!arg) return "";
  if (arg.type === "string") return String(arg.value ?? "");
  if (arg.type === "undefined") return "undefined";
  if (arg.subtype === "null") return "null";
  if (Object.prototype.hasOwnProperty.call(arg, "value")) {
    return typeof arg.value === "object" ? JSON.stringify(arg.value) : String(arg.value);
  }
  if (arg.description) return String(arg.description);
  return `[${arg.className || arg.type || "object"}]`;
}

function mapConsoleLevel(type) {
  const t = String(type || "log").toLowerCase();
  if (t === "warning" || t === "warn") return "warning";
  if (t === "error" || t === "assert") return "error";
  if (t === "info") return "info";
  if (t === "debug" || t === "trace") return "debug";
  return t;
}

function handleDebuggerEvent(source, method, params) {
  const tabId = source && source.tabId;
  if (!tabId) return;
  const now = Date.now();

  if (method === "Runtime.consoleAPICalled") {
    const args = Array.isArray(params.args) ? params.args.map(formatRemoteArg).join(" ") : "";
    const frame = params.stackTrace && params.stackTrace.callFrames && params.stackTrace.callFrames[0];
    pushRing(consoleBuffers, tabId, {
      level: mapConsoleLevel(params.type),
      text: args,
      url: (frame && frame.url) || "",
      line: frame ? Number(frame.lineNumber || 0) + 1 : 0,
      time: now,
    });
    return;
  }

  if (method === "Runtime.exceptionThrown") {
    const details = params.exceptionDetails || {};
    const exc = details.exception || {};
    const text = exc.description || details.text || "Uncaught exception";
    pushRing(consoleBuffers, tabId, {
      level: "error",
      text: String(text),
      url: details.url || "",
      line: details.lineNumber != null ? Number(details.lineNumber) + 1 : 0,
      time: now,
    });
    return;
  }

  if (method === "Log.entryAdded") {
    const entry = params.entry || {};
    pushRing(consoleBuffers, tabId, {
      level: mapConsoleLevel(entry.level),
      text: String(entry.text || ""),
      url: entry.url || "",
      line: entry.lineNumber != null ? Number(entry.lineNumber) + 1 : 0,
      time: now,
    });
    return;
  }

  if (method === "Network.requestWillBeSent") {
    const req = params.request || {};
    const entry = {
      method: req.method || "GET",
      url: req.url || "",
      status: 0,
      type: params.type || "",
      time: now,
    };
    pushRing(networkBuffers, tabId, entry);
    let inflight = networkInFlight.get(tabId);
    if (!inflight) {
      inflight = new Map();
      networkInFlight.set(tabId, inflight);
    }
    if (params.requestId) {
      inflight.set(params.requestId, entry);
      if (inflight.size > MAX_BUFFER * 2) {
        const firstKey = inflight.keys().next().value;
        inflight.delete(firstKey);
      }
    }
    return;
  }

  if (method === "Network.responseReceived") {
    const inflight = networkInFlight.get(tabId);
    const entry = inflight && params.requestId ? inflight.get(params.requestId) : null;
    const resp = params.response || {};
    if (entry) {
      entry.status = Number(resp.status || 0);
      if (params.type) entry.type = params.type;
    } else {
      pushRing(networkBuffers, tabId, {
        method: "GET",
        url: resp.url || "",
        status: Number(resp.status || 0),
        type: params.type || "",
        time: now,
      });
    }
    return;
  }

  if (method === "Network.loadingFailed") {
    const inflight = networkInFlight.get(tabId);
    const entry = inflight && params.requestId ? inflight.get(params.requestId) : null;
    if (entry) {
      entry.failed = params.errorText || (params.canceled ? "canceled" : "failed");
    }
  }
}

function handleDebuggerDetach(source) {
  const tabId = source && source.tabId;
  if (tabId) {
    attachedTabs.delete(tabId);
  }
}

export function initDebuggerListeners() {
  chrome.debugger.onEvent.addListener(handleDebuggerEvent);
  chrome.debugger.onDetach.addListener(handleDebuggerDetach);
}

export async function ensureAttached(tabId) {
  if (attachedTabs.has(tabId)) return;
  if (attachingTabs.has(tabId)) {
    return attachingTabs.get(tabId);
  }
  const task = (async () => {
    try {
      await chrome.debugger.attach({ tabId }, CDP_VERSION);
    } catch (err) {
      const msg = String(err && err.message ? err.message : err);
      if (!msg.includes("Already attached") && !msg.includes("Another debugger is already attached")) {
        throw err;
      }
      if (msg.includes("Another debugger is already attached")) {
        throw new Error(`Cannot attach debugger to tab ${tabId}: DevTools or another debugger is already attached.`);
      }
    }
    attachedTabs.add(tabId);
    for (const domain of ["Runtime.enable", "Log.enable", "Network.enable", "Page.enable"]) {
      try {
        await chrome.debugger.sendCommand({ tabId }, domain, {});
      } catch (_err) {
        // Non-fatal if a domain is transiently unavailable.
      }
    }
  })().finally(() => {
    attachingTabs.delete(tabId);
  });
  attachingTabs.set(tabId, task);
  return task;
}

export async function detachTab(tabId) {
  attachedTabs.delete(tabId);
  try {
    await chrome.debugger.detach({ tabId });
  } catch (_err) {
    // Already detached or tab closed.
  }
}

export async function listAttachedTabIds() {
  const ids = new Set(attachedTabs);
  try {
    const targets = await chrome.debugger.getTargets();
    for (const t of targets) {
      if (t.attached && t.tabId != null) {
        ids.add(t.tabId);
      }
    }
  } catch (_err) {
    // Fallback to in-memory set if getTargets is unavailable.
  }
  return Array.from(ids);
}

export async function detachAll() {
  const ids = await listAttachedTabIds();
  await Promise.all(ids.map((id) => detachTab(id)));
}

export function clearTabData(tabId) {
  consoleBuffers.delete(tabId);
  networkBuffers.delete(tabId);
  networkInFlight.delete(tabId);
  attachedTabs.delete(tabId);
}

export async function sendCommand(tabId, method, params = {}) {
  await ensureAttached(tabId);
  try {
    return await chrome.debugger.sendCommand({ tabId }, method, params);
  } catch (err) {
    const msg = String(err && err.message ? err.message : err);
    if (/not attached/i.test(msg)) {
      attachedTabs.delete(tabId);
      await ensureAttached(tabId);
      return chrome.debugger.sendCommand({ tabId }, method, params);
    }
    throw err;
  }
}

export function getConsoleEntries(tabId, { errors = false, limit = 50 } = {}) {
  let entries = consoleBuffers.get(tabId) || [];
  if (errors) {
    entries = entries.filter((e) => e.level === "error");
  }
  const lim = Math.max(1, Math.min(MAX_BUFFER, Number(limit || 50)));
  return entries.slice(-lim);
}

export function getNetworkEntries(tabId, { limit = 50 } = {}) {
  const entries = networkBuffers.get(tabId) || [];
  const lim = Math.max(1, Math.min(MAX_BUFFER, Number(limit || 50)));
  return entries.slice(-lim);
}

export async function getVisibilityState(tabId) {
  try {
    const res = await sendCommand(tabId, "Runtime.evaluate", {
      expression: "document.visibilityState",
      returnByValue: true,
    });
    const val = res && res.result ? res.result.value : "";
    return String(val || "visible");
  } catch (_err) {
    return "visible";
  }
}

export async function mouseMove(tabId, x, y) {
  await sendCommand(tabId, "Input.dispatchMouseEvent", {
    type: "mouseMoved",
    x,
    y,
    button: "none",
    buttons: 0,
  });
}

export async function mouseClick(tabId, x, y, { button = "left", double = false } = {}) {
  const btn = button === "right" ? "right" : "left";
  const btnMask = btn === "right" ? 2 : 1;
  await sendCommand(tabId, "Runtime.evaluate", {
    expression: `(() => { for (const el of document.querySelectorAll("[data-agp-overlay]")) el.setAttribute("data-agp-click-through", "1"); })()`,
    returnByValue: true,
  }).catch(() => {});
  try {
    await mouseMove(tabId, x, y);
    const clicks = double ? 2 : 1;
    for (let count = 1; count <= clicks; count += 1) {
      await sendCommand(tabId, "Input.dispatchMouseEvent", {
        type: "mousePressed",
        x,
        y,
        button: btn,
        buttons: btnMask,
        clickCount: count,
      });
      await sendCommand(tabId, "Input.dispatchMouseEvent", {
        type: "mouseReleased",
        x,
        y,
        button: btn,
        buttons: 0,
        clickCount: count,
      });
    }
  } finally {
    await sendCommand(tabId, "Runtime.evaluate", {
      expression: `(() => { for (const el of document.querySelectorAll("[data-agp-overlay]")) el.removeAttribute("data-agp-click-through"); })()`,
      returnByValue: true,
    }).catch(() => {});
  }
}

export async function mouseWheel(tabId, x, y, dx = 0, dy = 500) {
  await sendCommand(tabId, "Input.dispatchMouseEvent", {
    type: "mouseWheel",
    x,
    y,
    deltaX: Number(dx || 0),
    deltaY: Number(dy || 0),
  });
}

export async function insertText(tabId, text) {
  await sendCommand(tabId, "Input.insertText", { text: String(text ?? "") });
}

export async function pressKey(tabId, keySpec) {
  const parsed = parseKeyCombo(keySpec);
  const base = {
    modifiers: parsed.modifiers,
    key: parsed.key,
    code: parsed.code,
    windowsVirtualKeyCode: parsed.windowsVirtualKeyCode,
    nativeVirtualKeyCode: parsed.windowsVirtualKeyCode,
  };
  await sendCommand(tabId, "Input.dispatchKeyEvent", {
    ...base,
    type: parsed.text ? "keyDown" : "rawKeyDown",
    ...(parsed.text ? { text: parsed.text, unmodifiedText: parsed.text } : {}),
    ...(parsed.commands ? { commands: parsed.commands } : {}),
  });
  await sendCommand(tabId, "Input.dispatchKeyEvent", {
    ...base,
    type: "keyUp",
  });
}

function jpegDimensionsFromBase64(b64) {
  try {
    // Decode up to the first 64 KB of the JPEG; SOF0/SOF2 markers live near the header.
    const sliceLen = Math.min(b64.length, 87380);
    const aligned = sliceLen - (sliceLen % 4);
    const bin = atob(b64.slice(0, aligned));
    const bytes = new Uint8Array(bin.length);
    for (let i = 0; i < bin.length; i += 1) {
      bytes[i] = bin.charCodeAt(i);
    }
    if (bytes.length < 4 || bytes[0] !== 0xff || bytes[1] !== 0xd8) {
      return { width: 0, height: 0 };
    }
    let offset = 2;
    while (offset + 9 < bytes.length) {
      if (bytes[offset] !== 0xff) {
        offset += 1;
        continue;
      }
      while (offset < bytes.length && bytes[offset] === 0xff) {
        offset += 1;
      }
      if (offset >= bytes.length) break;
      const marker = bytes[offset];
      offset += 1;
      if (marker === 0xd8 || marker === 0xd9 || marker === 0x01 || (marker >= 0xd0 && marker <= 0xd7)) {
        continue;
      }
      if (offset + 2 > bytes.length) break;
      const segLen = (bytes[offset] << 8) | bytes[offset + 1];
      if (
        (marker >= 0xc0 && marker <= 0xc3) ||
        (marker >= 0xc5 && marker <= 0xc7) ||
        (marker >= 0xc9 && marker <= 0xcb) ||
        (marker >= 0xcd && marker <= 0xcf)
      ) {
        if (offset + 7 < bytes.length) {
          const height = (bytes[offset + 3] << 8) | bytes[offset + 4];
          const width = (bytes[offset + 5] << 8) | bytes[offset + 6];
          return { width, height };
        }
      }
      offset += Math.max(2, segLen);
    }
  } catch (_err) {
    // Fallback to zero dimensions if parsing fails.
  }
  return { width: 0, height: 0 };
}

function withTimeout(promise, ms, label) {
  return new Promise((resolve, reject) => {
    const timer = setTimeout(() => reject(new Error(label)), ms);
    promise.then(
      (val) => {
        clearTimeout(timer);
        resolve(val);
      },
      (err) => {
        clearTimeout(timer);
        reject(err);
      },
    );
  });
}

// Screenshot strategy (never steals user focus unexpectedly):
// 1. If the tab's window is minimized, fail honestly with a hint (unless `focus: true`,
//    in which case restore and focus the window first).
// 2. If the tab is inside the dedicated Antigravity agent window and is not currently active
//    in that window, activate it inside the agent window (without focusing the agent window,
//    so the user's own window keeps focus).
// 3. Otherwise (tab in a user window): if already active, capture directly; if inactive,
//    try CDP Page.captureScreenshot directly once (5 s timeout), and only activate if `focus: true`.
export async function captureScreenshot(
  tabId,
  { full = false, quality = 70, focus = false, agentWindowId = null } = {},
) {
  let tab = await chrome.tabs.get(tabId);
  const win = await chrome.windows.get(tab.windowId);

  if (win.state === "minimized") {
    if (!focus) {
      throw new Error(
        `Cannot capture screenshot of tab ${tabId}: its browser window is minimized. Restore the window or pass focus: true.`,
      );
    }
    await chrome.windows.update(tab.windowId, { state: "normal", focused: true });
  }

  const inAgentWindow = agentWindowId != null && tab.windowId === agentWindowId;
  if (focus) {
    await chrome.tabs.update(tabId, { active: true });
    await chrome.windows.update(tab.windowId, { focused: true });
    await new Promise((r) => setTimeout(r, 120));
    tab = await chrome.tabs.get(tabId);
  } else if (!tab.active && inAgentWindow) {
    // Activate inside the dedicated agent window without focusing it (user's window stays focused).
    await chrome.tabs.update(tabId, { active: true });
    await new Promise((r) => setTimeout(r, 120));
    tab = await chrome.tabs.get(tabId);
  }

  const q = Math.max(10, Math.min(100, Number(quality || 70)));
  const params = {
    format: "jpeg",
    quality: q,
    fromSurface: true,
  };
  if (full) {
    params.captureBeyondViewport = true;
    try {
      const metrics = await sendCommand(tabId, "Page.getLayoutMetrics", {});
      const sz = (metrics && (metrics.cssContentSize || metrics.contentSize)) || null;
      if (sz && Number(sz.width) > 0 && Number(sz.height) > 0) {
        params.clip = {
          x: 0,
          y: 0,
          width: Math.ceil(Number(sz.width)),
          height: Math.ceil(Number(sz.height)),
          scale: 1,
        };
      }
    } catch (_err) {
      // Fallback to captureBeyondViewport alone if layout metrics are unavailable.
    }
  }

  const hideOverlays = async () => {
    try {
      await withTimeout(
        sendCommand(tabId, "Runtime.evaluate", {
          expression: `(() => {
            const els = document.querySelectorAll("[data-agp-overlay]");
            if (!els.length) return false;
            for (const el of els) {
              el.dataset.agpPrevVis = el.style.visibility || "";
              el.style.visibility = "hidden";
            }
            if (document.hidden) return true;
            return new Promise((r) => {
              const t = setTimeout(() => r(true), 80);
              requestAnimationFrame(() => requestAnimationFrame(() => {
                clearTimeout(t);
                r(true);
              }));
            });
          })()`,
          returnByValue: true,
          awaitPromise: true,
        }),
        1000,
        "hideOverlays timed out.",
      );
    } catch (_err) {
      // Ignore if page cannot evaluate before capture.
    }
  };

  const restoreOverlays = async () => {
    try {
      await withTimeout(
        sendCommand(tabId, "Runtime.evaluate", {
          expression: `(() => {
            for (const el of document.querySelectorAll("[data-agp-overlay]")) {
              if ("agpPrevVis" in el.dataset) {
                el.style.visibility = el.dataset.agpPrevVis;
                delete el.dataset.agpPrevVis;
              } else {
                el.style.visibility = "";
              }
            }
          })()`,
          returnByValue: true,
        }),
        1000,
        "restoreOverlays timed out.",
      );
    } catch (_err) {
      // Ignore restore errors if tab closed.
    }
  };

  const captureOnce = async (timeoutMs) => {
    try {
      await hideOverlays();
      const res = await withTimeout(
        sendCommand(tabId, "Page.captureScreenshot", params),
        timeoutMs,
        "Screenshot timed out.",
      );
      const data = res && res.data ? String(res.data) : "";
      if (!data) {
        throw new Error("Chrome returned an empty screenshot.");
      }
      const { width, height } = jpegDimensionsFromBase64(data);
      return { data, width, height };
    } finally {
      await restoreOverlays();
    }
  };

  try {
    return await captureOnce(tab.active ? 15000 : 5000);
  } catch (err) {
    if (!tab.active) {
      throw new Error(
        `Chrome could not capture a screenshot of background tab ${tabId} without activating it (${err.message}). Activate the tab first or pass focus: true.`,
      );
    }
    throw err;
  }
}

export async function evaluateJs(tabId, expression) {
  const res = await sendCommand(tabId, "Runtime.evaluate", {
    expression: String(expression || ""),
    returnByValue: true,
    awaitPromise: true,
  });
  if (res && res.exceptionDetails) {
    const desc =
      (res.exceptionDetails.exception && res.exceptionDetails.exception.description) ||
      res.exceptionDetails.text ||
      "JavaScript evaluation threw an exception.";
    throw new Error(String(desc));
  }
  const result = res && res.result ? res.result : {};
  if (Object.prototype.hasOwnProperty.call(result, "value")) {
    return { value: result.value };
  }
  if (result.type === "undefined") {
    return { value: null };
  }
  return { value: result.description != null ? String(result.description) : `[${result.type || "object"}]` };
}
