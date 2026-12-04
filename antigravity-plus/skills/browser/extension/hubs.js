// Multi-hub connection manager & local hub discovery for Antigravity Plus.
// Maintains one WebSocket per paired hub, auto-discovers and auto-pairs local hubs
// on 127.0.0.1:8765..8769, and routes incoming commands & chat messages.

const LOCAL_PORTS = [8765, 8766, 8767, 8768, 8769];
const DISCOVER_TIMEOUT_MS = 400;
const PING_INTERVAL_MS = 20000;
const BACKOFF_MIN_MS = 1000;
const BACKOFF_MAX_MS = 30000;

export function normalizeHubAddress(raw) {
  let addr = String(raw || "").trim();
  if (!addr) return "";
  addr = addr.replace(/\/+$/, "");
  if (/^wss:\/\//i.test(addr)) {
    addr = "https://" + addr.slice(6);
  } else if (/^ws:\/\//i.test(addr)) {
    addr = "http://" + addr.slice(5);
  }
  return addr;
}

export function hubHttpBase(hubAddr) {
  const addr = normalizeHubAddress(hubAddr);
  if (!addr) return "";
  if (/^https?:\/\//i.test(addr)) return addr;
  return `http://${addr}`;
}

export function hubWsUrl(hubAddr) {
  const httpBase = hubHttpBase(hubAddr);
  if (!httpBase) return "";
  if (httpBase.startsWith("https://")) {
    return `wss://${httpBase.slice(8)}/ext`;
  }
  return `ws://${httpBase.slice(7)}/ext`;
}

export function hostFromHubAddr(addr) {
  const s = String(addr || "").replace(/^https?:\/\//i, "").replace(/^wss?:\/\//i, "");
  return s.split("/")[0].split(":")[0] || s;
}

export function isLoopbackAddress(addr) {
  const host = hostFromHubAddr(addr).toLowerCase();
  return host === "127.0.0.1" || host === "localhost" || host === "::1" || host === "[::1]";
}

export function isLocalHub(hub) {
  if (!hub) return false;
  return hub.where === "local" || isLoopbackAddress(hub.address);
}

function parseVersionParts(v) {
  return String(v || "")
    .split(".")
    .map((part) => {
      const m = /^\d+/.exec(part.trim());
      return m ? Number(m[0]) : 0;
    });
}

export function isVersionNewer(candidate, current) {
  if (!candidate || !current) return false;
  const a = parseVersionParts(candidate);
  const b = parseVersionParts(current);
  const len = Math.max(a.length, b.length);
  for (let i = 0; i < len; i += 1) {
    const av = a[i] || 0;
    const bv = b[i] || 0;
    if (av !== bv) return av > bv;
  }
  return false;
}

export function selectHubUpdate(hubs, currentVersion) {
  let localHubKnown = false;
  let bestLocal = null;
  let bestRemote = null;
  for (const h of hubs || []) {
    if (!h) continue;
    const local = isLocalHub(h);
    // this computer has a hub (even one that is down now): its plugin installer keeps this extension's folder
    if (local) localHubKnown = true;
    if (h.status !== "connected") continue;
    if (!h.extensionVersion || !isVersionNewer(h.extensionVersion, currentVersion)) continue;
    if (local) {
      if (!bestLocal || isVersionNewer(h.extensionVersion, bestLocal.extensionVersion)) {
        bestLocal = h;
      }
    } else if (!bestRemote || isVersionNewer(h.extensionVersion, bestRemote.extensionVersion)) {
      bestRemote = h;
    }
  }
  if (bestLocal) {
    return {
      version: bestLocal.extensionVersion,
      source: "local",
      downloadUrl: "",
    };
  }
  if (localHubKnown) {
    return { version: "", source: "", downloadUrl: "" };
  }
  if (bestRemote) {
    const base = hubHttpBase(bestRemote.address);
    return {
      version: bestRemote.extensionVersion,
      source: "remote",
      downloadUrl: base ? `${base}/extension.zip` : "",
    };
  }
  return { version: "", source: "", downloadUrl: "" };
}

function hubKeyOf(entry) {
  return entry.hub_id || normalizeHubAddress(entry.address);
}

async function fetchJsonWithTimeout(url, options = {}, timeoutMs = DISCOVER_TIMEOUT_MS) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);
  try {
    const resp = await fetch(url, { ...options, signal: controller.signal });
    let body = null;
    try {
      body = await resp.json();
    } catch (_err) {
      body = null;
    }
    return { ok: resp.ok, status: resp.status, body };
  } finally {
    clearTimeout(timer);
  }
}

export function createHubManager({
  getBrowserInfo,
  getStateFrame,
  onCommand,
  onChatMessage,
  onChange,
}) {
  // Map<hubKey, runtimeRecord>
  const hubs = new Map();
  let discovering = false;

  function notifyChange() {
    if (typeof onChange === "function") {
      onChange();
    }
  }

  function makeRuntime(stored) {
    const address = normalizeHubAddress(stored.address || stored.hubAddr || "");
    const hub_id = String(stored.hub_id || "");
    return {
      hub_id,
      name: String(stored.name || hostFromHubAddr(address) || "Hub"),
      address,
      token: String(stored.token || ""),
      where: String(stored.where || (isLoopbackAddress(address) ? "local" : "")),
      host: String(stored.host || hostFromHubAddr(address)),
      you: stored.you || null,
      antigravity: stored.antigravity || null,
      extensionVersion: "",
      status: stored.unpairedReason ? "unpaired" : "disconnected",
      lastError: "",
      unpairedReason: String(stored.unpairedReason || ""),
      ws: null,
      pingTimer: null,
      reconnectTimer: null,
      awaitingPong: false,
      backoffMs: BACKOFF_MIN_MS,
    };
  }

  function serializableStoredHubs() {
    const list = [];
    for (const h of hubs.values()) {
      list.push({
        hub_id: h.hub_id,
        name: h.name,
        address: h.address,
        token: h.token,
        where: h.where,
      });
    }
    return list;
  }

  async function saveHubs() {
    await chrome.storage.local.set({ hubs: serializableStoredHubs() });
  }

  async function loadHubs() {
    const stored = await chrome.storage.local.get([
      "hubs",
      "hubAddr",
      "token",
      "hub",
      "you",
      "unpairedReason",
    ]);
    hubs.clear();

    if (Array.isArray(stored.hubs) && stored.hubs.length > 0) {
      for (const item of stored.hubs) {
        if (!item || !item.address || !item.token) continue;
        const rt = makeRuntime(item);
        hubs.set(hubKeyOf(rt), rt);
      }
      return;
    }

    // One-time migration from v1 single-hub storage.
    if (stored.hubAddr && stored.token) {
      const migrated = makeRuntime({
        hub_id: (stored.hub && stored.hub.id) || "",
        name: (stored.hub && stored.hub.name) || hostFromHubAddr(stored.hubAddr),
        address: stored.hubAddr,
        token: stored.token,
        where: (stored.you && stored.you.where) || (isLoopbackAddress(stored.hubAddr) ? "local" : ""),
        host: (stored.hub && stored.hub.host) || hostFromHubAddr(stored.hubAddr),
        you: stored.you || null,
        unpairedReason: stored.unpairedReason || "",
      });
      hubs.set(hubKeyOf(migrated), migrated);
      await saveHubs();
      await chrome.storage.local.remove(["hubAddr", "token", "hub", "you", "unpairedReason"]);
    }
  }

  function clearHubTimers(h) {
    if (h.pingTimer) {
      clearInterval(h.pingTimer);
      h.pingTimer = null;
    }
    h.awaitingPong = false;
    if (h.reconnectTimer) {
      clearTimeout(h.reconnectTimer);
      h.reconnectTimer = null;
    }
  }

  function closeHubSocket(h) {
    clearHubTimers(h);
    if (h.ws) {
      const old = h.ws;
      h.ws = null;
      try {
        old.close();
      } catch (_err) {
        // Ignore close errors.
      }
    }
  }

  function sendJson(h, obj) {
    if (h && h.ws && h.ws.readyState === WebSocket.OPEN) {
      h.ws.send(JSON.stringify(obj));
      return true;
    }
    return false;
  }

  function sendToHub(hubKey, obj) {
    const h = findHub(hubKey);
    return sendJson(h, obj);
  }

  function sendStateToHub(h) {
    const frame = typeof getStateFrame === "function" ? getStateFrame() : null;
    if (frame) {
      sendJson(h, frame);
    }
  }

  function sendStateToAll() {
    for (const h of hubs.values()) {
      if (h.status === "connected") {
        sendStateToHub(h);
      }
    }
  }

  function findHub(hubKey) {
    if (!hubKey) return null;
    if (hubs.has(hubKey)) return hubs.get(hubKey);
    const norm = normalizeHubAddress(hubKey);
    for (const h of hubs.values()) {
      if (h.hub_id === hubKey || h.address === norm) return h;
    }
    return null;
  }

  function scheduleReconnect(h) {
    if (h.reconnectTimer) return;
    if (!h.token || !h.address || h.status === "unpaired") return;
    const delay = h.backoffMs;
    h.backoffMs = Math.min(BACKOFF_MAX_MS, h.backoffMs * 2);
    h.reconnectTimer = setTimeout(() => {
      h.reconnectTimer = null;
      if (hubs.has(hubKeyOf(h))) {
        connectHub(h);
      }
    }, delay);
  }

  async function handleSocketMessage(h, msg) {
    if (!msg || typeof msg !== "object") return;
    const key = hubKeyOf(h);

    if (msg.type === "welcome") {
      const oldKey = key;
      h.status = "connected";
      h.lastError = "";
      h.unpairedReason = "";
      h.backoffMs = BACKOFF_MIN_MS;
      if (msg.hub) {
        if (msg.hub.id) h.hub_id = String(msg.hub.id);
        if (msg.hub.name) h.name = String(msg.hub.name);
        if (msg.hub.host) h.host = String(msg.hub.host);
      }
      if (msg.you) {
        h.you = msg.you;
        if (msg.you.where) h.where = String(msg.you.where);
      }
      if (msg.antigravity !== undefined) {
        h.antigravity = msg.antigravity;
      }
      if (msg.extension_version) {
        h.extensionVersion = String(msg.extension_version);
      }
      const newKey = hubKeyOf(h);
      if (newKey !== oldKey) {
        hubs.delete(oldKey);
        hubs.set(newKey, h);
      }
      await saveHubs();
      sendStateToHub(h);
      notifyChange();
      return;
    }

    if (msg.type === "hub_state") {
      if (msg.antigravity !== undefined) {
        h.antigravity = msg.antigravity;
        notifyChange();
      }
      return;
    }

    if (msg.type === "error") {
      h.lastError = msg.message || msg.code || "Hub rejected connection";
      if (msg.code === "unpaired") {
        h.status = "unpaired";
        h.unpairedReason = h.lastError;
        closeHubSocket(h);
      }
      notifyChange();
      return;
    }

    if (msg.type === "pong") {
      return;
    }

    if (msg.type === "cmd") {
      if (typeof onCommand === "function") {
        onCommand(hubKeyOf(h), msg, (reply) => sendJson(h, reply));
      }
      return;
    }

    if (
      msg.type === "chat_meta" ||
      msg.type === "chat_event" ||
      msg.type === "chat_threads" ||
      msg.type === "chat_history" ||
      msg.type === "chat_sites" ||
      msg.type === "chat_cleared"
    ) {
      if (typeof onChatMessage === "function") {
        onChatMessage(hubKeyOf(h), msg);
      }
    }
  }

  function connectHub(h) {
    if (!h || !h.token || !h.address) return;
    if (h.status === "unpaired") return;
    if (h.ws && (h.ws.readyState === WebSocket.OPEN || h.ws.readyState === WebSocket.CONNECTING)) {
      return;
    }

    const url = hubWsUrl(h.address);
    if (!url) return;

    clearHubTimers(h);
    h.status = "connecting";
    h.lastError = "";
    notifyChange();

    let socket;
    try {
      socket = new WebSocket(url);
    } catch (err) {
      h.status = "disconnected";
      h.lastError = String(err && err.message ? err.message : err);
      notifyChange();
      scheduleReconnect(h);
      return;
    }

    h.ws = socket;

    socket.addEventListener("open", () => {
      if (h.ws !== socket) return;
      h.awaitingPong = false;
      const info = getBrowserInfo();
      sendJson(h, {
        type: "hello",
        token: h.token,
        browser_id: info.browserId,
        name: info.name,
        ua: info.ua,
        platform: info.platform,
        version: info.version,
      });
      h.pingTimer = setInterval(() => {
        if (h.ws !== socket || socket.readyState !== WebSocket.OPEN) return;
        if (h.awaitingPong) {
          h.lastError = "Ping timeout";
          closeHubSocket(h);
          h.status = "disconnected";
          notifyChange();
          scheduleReconnect(h);
          return;
        }
        h.awaitingPong = true;
        sendJson(h, { type: "ping" });
      }, PING_INTERVAL_MS);
    });

    socket.addEventListener("message", (event) => {
      if (h.ws !== socket) return;
      h.awaitingPong = false;
      let msg;
      try {
        msg = JSON.parse(String(event.data || ""));
      } catch (_err) {
        return;
      }
      handleSocketMessage(h, msg).catch(() => {});
    });

    socket.addEventListener("error", () => {
      if (h.ws !== socket) return;
      h.lastError = "Connection error";
    });

    socket.addEventListener("close", () => {
      if (h.ws !== socket) return;
      h.ws = null;
      clearHubTimers(h);
      if (h.status !== "unpaired") {
        h.status = "disconnected";
        scheduleReconnect(h);
      }
      notifyChange();
    });
  }

  function upsertAndConnect({ hub_id, name, address, token, where, host, you }) {
    const norm = normalizeHubAddress(address);
    let existing = null;
    for (const [k, h] of hubs.entries()) {
      if ((hub_id && h.hub_id === hub_id) || h.address === norm) {
        existing = h;
        hubs.delete(k);
        break;
      }
    }
    if (existing) {
      closeHubSocket(existing);
    }
    const rt = makeRuntime({
      hub_id: hub_id || (existing && existing.hub_id) || "",
      name: name || (existing && existing.name) || hostFromHubAddr(norm),
      address: norm,
      token,
      where: where || (existing && existing.where) || (isLoopbackAddress(norm) ? "local" : ""),
      host: host || hostFromHubAddr(norm),
      you: you || null,
    });
    hubs.set(hubKeyOf(rt), rt);
    return rt;
  }

  async function pairHub({ hubAddr, address, code, name, auto = false }) {
    const normalized = normalizeHubAddress(address || hubAddr);
    const cleanCode = String(code || "").replace(/\s+/g, "");
    if (!normalized) {
      return { ok: false, error: "Hub address is required." };
    }
    if (!auto && !cleanCode) {
      return { ok: false, error: "Hub address and pairing code are required." };
    }

    const info = getBrowserInfo();
    const browserName = String(name || info.name).trim() || info.name;
    const url = `${hubHttpBase(normalized)}/pair`;
    const payload = {
      browser_id: info.browserId,
      name: browserName,
      ua: info.ua,
    };
    if (!auto) {
      payload.code = cleanCode;
    }

    let resp;
    try {
      resp = await fetchJsonWithTimeout(
        url,
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(payload),
        },
        auto ? 1500 : 8000,
      );
    } catch (err) {
      return {
        ok: false,
        error: `Could not reach hub at ${normalized}: ${(err && err.message) || err}`,
      };
    }

    const body = (resp && resp.body) || {};
    if (!resp.ok || !body.token) {
      return {
        ok: false,
        error: body.message || body.error || `HTTP ${resp.status}`,
      };
    }

    const rt = upsertAndConnect({
      hub_id: (body.hub && body.hub.id) || "",
      name: (body.hub && body.hub.name) || hostFromHubAddr(normalized),
      address: normalized,
      token: String(body.token),
      where: isLoopbackAddress(normalized) ? "local" : "",
      host: (body.hub && body.hub.host) || hostFromHubAddr(normalized),
      you: body.browser ? { id: body.browser.id, where: "", ip: "" } : null,
    });

    await saveHubs();
    connectHub(rt);
    notifyChange();
    return { ok: true, hub: publicHubRecord(rt), browserName };
  }

  async function discoverLocalHubs() {
    if (discovering) {
      return { ok: true, found: 0, paired: 0, busy: true };
    }
    discovering = true;
    let found = 0;
    let paired = 0;
    try {
      const probes = await Promise.allSettled(
        LOCAL_PORTS.map(async (port) => {
          const addr = `127.0.0.1:${port}`;
          const res = await fetchJsonWithTimeout(`http://${addr}/discover`, {}, DISCOVER_TIMEOUT_MS);
          if (res.ok && res.body && res.body.agp_hub === 1) {
            return { port, addr, info: res.body };
          }
          return null;
        }),
      );

      for (const p of probes) {
        if (p.status !== "fulfilled" || !p.value) continue;
        found += 1;
        const { addr, info } = p.value;
        const discoveredId = (info.hub && info.hub.id) || "";
        const existing = findHub(discoveredId) || findHub(addr);
        if (existing && existing.token && existing.status !== "unpaired") {
          if (existing.address !== addr) {
            existing.address = addr;
            await saveHubs();
          }
          if (existing.status !== "connected" && existing.status !== "connecting") {
            connectHub(existing);
          }
          continue;
        }
        const res = await pairHub({ address: addr, auto: true });
        if (res.ok) {
          paired += 1;
        }
      }
      return { ok: true, found, paired };
    } finally {
      discovering = false;
    }
  }

  async function forgetHub(hubKey) {
    const h = findHub(hubKey);
    if (!h) return { ok: false, error: "Hub not found." };
    closeHubSocket(h);
    hubs.delete(hubKeyOf(h));
    await saveHubs();
    notifyChange();
    return { ok: true };
  }

  function reconnectHub(hubKey) {
    const h = findHub(hubKey);
    if (!h) return false;
    if (h.status === "unpaired") {
      h.status = "disconnected";
      h.unpairedReason = "";
    }
    h.backoffMs = BACKOFF_MIN_MS;
    closeHubSocket(h);
    connectHub(h);
    return true;
  }

  function disconnectHub(hubKey) {
    const h = findHub(hubKey);
    if (!h) return false;
    closeHubSocket(h);
    h.status = "disconnected";
    notifyChange();
    return true;
  }

  function disconnectAll() {
    for (const h of hubs.values()) {
      closeHubSocket(h);
      if (h.status !== "unpaired") {
        h.status = "disconnected";
      }
    }
    notifyChange();
  }

  function reconnectAll() {
    for (const h of hubs.values()) {
      if (h.status === "unpaired") {
        h.status = "disconnected";
        h.unpairedReason = "";
      }
      h.backoffMs = BACKOFF_MIN_MS;
      closeHubSocket(h);
      connectHub(h);
    }
  }

  // The extension folder's version on each connected local hub, from its /discover (a hub that predates the field
  // gives none): the plugin's installer updates the folder while the hub runs on. True when one changed.
  async function refreshLocalVersions() {
    let changed = false;
    for (const h of hubs.values()) {
      if (!isLocalHub(h) || h.status !== "connected") continue;
      const base = hubHttpBase(h.address);
      if (!base) continue;
      try {
        const res = await fetchJsonWithTimeout(`${base}/discover`, {}, DISCOVER_TIMEOUT_MS);
        const v = res.ok && res.body && res.body.extension_version ? String(res.body.extension_version) : "";
        if (v && v !== h.extensionVersion) {
          h.extensionVersion = v;
          changed = true;
        }
      } catch (_err) {
        // The hub is restarting or busy: the next look (or its welcome) says.
      }
    }
    if (changed) notifyChange();
    return changed;
  }

  function hasLocalHub() {
    for (const h of hubs.values()) {
      if ((h.where === "local" || isLoopbackAddress(h.address)) && h.status !== "unpaired") {
        return true;
      }
    }
    return false;
  }

  function hasConnectedHub() {
    for (const h of hubs.values()) {
      if (h.status === "connected") return true;
    }
    return false;
  }

  function anyConnecting() {
    for (const h of hubs.values()) {
      if (h.status === "connecting") return true;
    }
    return false;
  }

  function ensureConnectedAll() {
    for (const h of hubs.values()) {
      if (h.token && h.address && h.status !== "unpaired") {
        if (!h.ws || h.ws.readyState === WebSocket.CLOSED) {
          connectHub(h);
        }
      }
    }
  }

  function publicHubRecord(h) {
    return {
      hub_id: hubKeyOf(h),
      name: h.name,
      address: h.address,
      host: h.host,
      where: h.where,
      status: h.status,
      lastError: h.lastError,
      unpairedReason: h.unpairedReason,
      antigravity: h.antigravity,
      extensionVersion: h.extensionVersion || "",
      you: h.you,
    };
  }

  function publicHubs() {
    const out = [];
    for (const h of hubs.values()) {
      out.push(publicHubRecord(h));
    }
    out.sort((a, b) => {
      if (a.where === "local" && b.where !== "local") return -1;
      if (b.where === "local" && a.where !== "local") return 1;
      return a.name.localeCompare(b.name);
    });
    return out;
  }

  return {
    loadHubs,
    discoverLocalHubs,
    pairHub,
    forgetHub,
    reconnectHub,
    reconnectAll,
    disconnectHub,
    disconnectAll,
    ensureConnectedAll,
    sendToHub,
    sendStateToAll,
    findHub,
    hasLocalHub,
    refreshLocalVersions,
    hasConnectedHub,
    anyConnecting,
    publicHubs,
  };
}
