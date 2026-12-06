// Antigravity Plus Chrome Extension — MV3 Module Service Worker.
// Connects to one or more local/LAN hubs via hubs.js, manages Antigravity agent chat
// via chat.js, enforces user controls / tab-group / approved-site boundaries, and
// dispatches browser automation ops.

import { AgentTabs, TabQueues, cleanOwner, pickTab, routeCommand } from "./agent_tabs.js";
import * as cdp from "./cdp.js";
import * as gesture from "./gesture.js";
import { createChatManager } from "./chat.js";
import { createHubManager, selectHubUpdate } from "./hubs.js";
import {
  JS_MODES,
  checkJsAllowed,
  matchesSiteList,
  migrateJsSettings,
  normalizeSiteEntry,
  normalizeSiteList,
} from "./js_policy.js";
import { parseKeyCombo, parseModifiers } from "./keys.js";
import { SELF_UPDATE_KEY, SETTLE_MS, selfUpdatePlan } from "./self_update.js";
import { mountOrUpdateOverlay, unmountOverlay } from "./overlay.js";
import {
  armClickProbe,
  awaitClickProbe,
  checkTextPresence,
  collectSnapshot,
  domClick,
  domGesture,
  domHover,
  domKey,
  domScroll,
  domType,
  dragPage,
  getViewportCenter,
  resolveRef,
  selectOption,
} from "./page.js";
import {
  loadPendingTabs,
  markPendingTabUsed,
  planPanelAttach,
  planPanelClose,
  serializePendingTabs,
  shouldUngroupPendingTab,
} from "./panel_group.js";

const GROUP_TITLE = "Antigravity";
const ALARM_RECONNECT = "agp-reconnect";
const CTX_ASK_SELECTION = "agp-ask-selection";
const PANEL_PORT_NAME = "agp-sidepanel";
const MAX_ACTIONS = 20;
const OPEN_TIMEOUT_MS = 20000;
const OVERLAY_HOLD_MS = 8000;
const MISSED_CLICK_NOTE =
  "the real click didn't reach the element (it moved or something else took the click), so DOM events were used (untrusted)";
const DOM_FALLBACK_NOTE =
  "this background tab didn't take real input in time, so DOM events were used (untrusted); if the page ignores " +
  "them, browser_act activate shows the tab in its window (it switches the user's tab: only then)";

const RESTRICTED_PREFIXES = [
  "chrome://",
  "chrome-extension://",
  "chrome-search://",
  "chrome-untrusted://",
  "devtools://",
  "edge://",
  "moz-extension://",
  "view-source:",
  "javascript:",
];

const WEBSTORE_HOSTS = new Set([
  "chromewebstore.google.com",
]);

class OpError extends Error {
  constructor(code, message) {
    super(message);
    this.code = code;
  }
}

let state = {
  browserId: "",
  name: "",
  allowed: true,
  tabAccess: "agent",
  allowChatTab: true,
  jsMode: "off",
  jsSites: [],
  openMode: "tab",
  approvedSites: [],
  notifications: false,
  theme: "system",
  actions: [],
  agentWindowId: null,
  lastAgentTabId: null,
};

let activeOps = 0;
let queuedOps = 0;  // agent commands queued or running in tabQueues
const tabQueues = new TabQueues();  // one queue per tab: agents in different tabs don't wait for each other
let agentTabs = new AgentTabs();  // which agent (owner) worked in which tab
let windowLock = Promise.resolve();  // commands run side by side now: one Antigravity group / agent window at a time
let selfUpdateWhy = "";  // why a newer folder isn't loaded yet: "busy" | "open" | "settle" | "tried" | ""
let updateSeen = { version: "", at: 0 };
let selfUpdateTimer = null;
let panelOpQueue = Promise.resolve();
let initPromise = null;

// Per-tab session state:
// - allowedTabs: tabs explicitly granted for this browser session (persisted in chrome.storage.session keyed by tab id)
// - pausedTabs: user clicked Stop on that tab (persisted in chrome.storage.session)
// - pendingPanelTabs: tabId -> windowId for tabs provisionally added to the Antigravity group on side-panel activation
// - openPanels: windowId -> Set<chrome.runtime.Port> of connected side panels
// - activeOpTabs: tabId -> count of ops currently executing
// - activeChatTabs: Set<tabId> with a running chat turn
// - overlayHoldTimers: tabId -> timeout handle for the ~8s post-op glow
const allowedTabs = new Set();
const pausedTabs = new Set();
const pendingPanelTabs = new Map();
const openPanels = new Map();
const activeOpTabs = new Map();
const activeChatTabs = new Set();
const overlayHoldTimers = new Map();
const screenshotInFlightTabs = new Set();
const overlaySyncInFlight = new Map();

function overlayLogoUrl() {
  try {
    return chrome.runtime.getURL("icons/logo.svg");
  } catch (_err) {
    return "";
  }
}

function isTabOverlayActive(tabId) {
  return (activeOpTabs.get(tabId) || 0) > 0 || activeChatTabs.has(tabId) || overlayHoldTimers.has(tabId);
}

async function syncTabOverlay(tabId) {
  if (tabId == null) return;
  const numId = Number(tabId);
  if (screenshotInFlightTabs.has(numId)) return;
  const run = (async () => {
    let tab;
    try {
      tab = await chrome.tabs.get(numId);
    } catch (_err) {
      return;
    }
    const url = tab.url || tab.pendingUrl || "";
    if (!url || isRestrictedUrl(url)) return;
    if (screenshotInFlightTabs.has(numId)) return;

    if (pausedTabs.has(numId)) {
      await chrome.scripting.executeScript({
        target: { tabId: numId, allFrames: false },
        func: mountOrUpdateOverlay,
        args: [{
          mode: "paused",
          label: chrome.i18n.getMessage("overlayPaused") || "Paused",
          buttonText: chrome.i18n.getMessage("overlayResume") || "Resume",
          logoUrl: overlayLogoUrl(),
        }],
      }).catch(() => {});
      return;
    }

    if (isTabOverlayActive(numId)) {
      await chrome.scripting.executeScript({
        target: { tabId: numId, allFrames: false },
        func: mountOrUpdateOverlay,
        args: [{
          mode: "working",
          label: chrome.i18n.getMessage("overlayWorking") || "Antigravity is working here",
          buttonText: chrome.i18n.getMessage("overlayStop") || "Stop",
          logoUrl: overlayLogoUrl(),
        }],
      }).catch(() => {});
      return;
    }

    await chrome.scripting.executeScript({
      target: { tabId: numId, allFrames: false },
      func: unmountOverlay,
      args: [],
    }).catch(() => {});
  })();
  overlaySyncInFlight.set(numId, run);
  try {
    await run;
  } finally {
    if (overlaySyncInFlight.get(numId) === run) {
      overlaySyncInFlight.delete(numId);
    }
  }
}

function markTabOpStart(tabId) {
  if (tabId == null) return;
  const numId = Number(tabId);
  if (overlayHoldTimers.has(numId)) {
    clearTimeout(overlayHoldTimers.get(numId));
    overlayHoldTimers.delete(numId);
  }
  activeOpTabs.set(numId, (activeOpTabs.get(numId) || 0) + 1);
  syncTabOverlay(numId).catch(() => {});
}

function markTabOpEnd(tabId) {
  if (tabId == null) return;
  const numId = Number(tabId);
  const next = Math.max(0, (activeOpTabs.get(numId) || 1) - 1);
  if (next === 0) activeOpTabs.delete(numId);
  else activeOpTabs.set(numId, next);

  if (overlayHoldTimers.has(numId)) {
    clearTimeout(overlayHoldTimers.get(numId));
  }
  const timer = setTimeout(() => {
    overlayHoldTimers.delete(numId);
    syncTabOverlay(numId).catch(() => {});
  }, OVERLAY_HOLD_MS);
  overlayHoldTimers.set(numId, timer);
  syncTabOverlay(numId).catch(() => {});
}

function getPlatform() {
  if (navigator.userAgentData && navigator.userAgentData.platform) {
    return navigator.userAgentData.platform;
  }
  const ua = navigator.userAgent || "";
  if (ua.includes("Windows")) return "Windows";
  if (ua.includes("Mac OS X")) return "macOS";
  if (ua.includes("CrOS")) return "ChromeOS";
  if (ua.includes("Linux")) return "Linux";
  return "Unknown";
}

function defaultBrowserName() {
  return `Chrome (${getPlatform()})`;
}

function randomBrowserId() {
  if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") {
    return crypto.randomUUID();
  }
  const bytes = new Uint8Array(16);
  crypto.getRandomValues(bytes);
  return Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("");
}

function isApprovedSite(url) {
  return matchesSiteList(url, state.approvedSites);
}

function isRestrictedUrl(url) {
  const raw = String(url || "").trim();
  if (!raw) return false;
  const lower = raw.toLowerCase();
  for (const prefix of RESTRICTED_PREFIXES) {
    if (lower.startsWith(prefix)) return true;
  }
  try {
    const parsed = new URL(raw);
    const host = parsed.hostname.toLowerCase();
    if (WEBSTORE_HOSTS.has(host)) return true;
    if (host === "chrome.google.com" && parsed.pathname.startsWith("/webstore")) {
      return true;
    }
  } catch (_err) {
    // Non-URL strings are not matched here.
  }
  return false;
}

const hubManager = createHubManager({
  getBrowserInfo: () => ({
    browserId: state.browserId,
    name: state.name,
    ua: navigator.userAgent || "",
    platform: getPlatform(),
    version: chrome.runtime.getManifest().version,
  }),
  getStateFrame: () => ({
    type: "state",
    allowed: Boolean(state.allowed),
    tab_access: state.tabAccess === "all" ? "all" : "agent",
    allowed_tabs: Array.from(allowedTabs),
    all_tabs: state.tabAccess === "all",
    allow_js: state.jsMode === "everywhere",
    js_mode: state.jsMode,
    js_sites: state.jsSites,
    name: state.name,
  }),
  onCommand: (_hubId, msg, sendReply) => {
    msg.receivedAt = Date.now();  // the hub's time limit runs from here, queue wait included
    if (msg.op === "tabs") {
      runCommand(msg, sendReply, null).catch(() => {});
    } else {
      // The queue of the tab it is going to work in, picked now — before any command that arrives after it.
      const route = routeCommand(msg, { agentTabs, lastAgentTabId: state.lastAgentTabId, queues: tabQueues });
      queuedOps += 1;
      tabQueues.run(route.key, () => runCommand(msg, sendReply, route)).finally(() => {
        queuedOps = Math.max(0, queuedOps - 1);
        if (queuedOps === 0) scheduleSelfUpdateCheck(1000);
      });
    }
  },
  onChatMessage: (hubId, msg) => {
    chatManager.handleHubMessage(hubId, msg);
  },
  onChange: () => {
    updateBadge();
    broadcastState();
    scheduleSelfUpdateCheck(1000);
  },
});

const chatManager = createChatManager({
  sendToHub: (hubId, obj) => hubManager.sendToHub(hubId, obj),
  onTabStateChange: (tabId, running) => {
    if (tabId == null) return;
    const numId = Number(tabId);
    if (running) {
      activeChatTabs.add(numId);
    } else {
      activeChatTabs.delete(numId);
    }
    syncTabOverlay(numId).catch(() => {});
  },
  onUpdate: (payload) => {
    chrome.runtime.sendMessage({ type: "chatUpdate", ...payload }).catch(() => {
      // Side panel is not open.
    });
    if (selfUpdateWhy === "busy") scheduleSelfUpdateCheck(2000);  // a newer version waited for this turn
  },
  onNotify: ({ event, title, text }) => {
    if (!state.notifications) return;
    if (!chrome.notifications || typeof chrome.notifications.create !== "function") return;
    let heading = chrome.i18n.getMessage("notifDoneTitle") || "Antigravity finished";
    if (event === "question") {
      heading = chrome.i18n.getMessage("notifQuestionTitle") || "Antigravity has a question";
    } else if (event === "approval") {
      heading = chrome.i18n.getMessage("notifApprovalTitle") || "Approval needed in Antigravity";
    } else if (event === "error") {
      heading = chrome.i18n.getMessage("notifErrorTitle") || "Antigravity chat error";
    }
    const body = (text || title || "").slice(0, 180);
    chrome.notifications.create({
      type: "basic",
      iconUrl: chrome.runtime.getURL("icons/icon128.png"),
      title: heading,
      message: body || title || "Antigravity Plus",
    });
  },
});

function serializeAllowedTabs() {
  const out = {};
  for (const id of allowedTabs) {
    out[String(id)] = true;
  }
  return out;
}

function loadAllowedTabsFromSession(raw) {
  allowedTabs.clear();
  if (!raw) return;
  if (Array.isArray(raw)) {
    for (const id of raw) {
      const n = Number(id);
      if (Number.isFinite(n)) allowedTabs.add(n);
    }
    return;
  }
  if (typeof raw === "object") {
    for (const [k, v] of Object.entries(raw)) {
      if (!v) continue;
      const n = Number(k);
      if (Number.isFinite(n)) allowedTabs.add(n);
    }
  }
}

function tabHostFromUrl(url) {
  try {
    const u = new URL(String(url || ""));
    return u.port ? `${u.hostname}:${u.port}` : u.hostname;
  } catch (_err) {
    return "";
  }
}

async function loadState() {
  const stored = await chrome.storage.local.get([
    "browserId",
    "name",
    "allowed",
    "tabAccess",
    "onlyGroup",
    "allowChatTab",
    "jsMode",
    "jsSites",
    "allowJs",
    "openMode",
    "approvedSites",
    "notifications",
    "theme",
    "actions",
  ]);
  const sessionStored = chrome.storage.session
    ? await chrome.storage.session.get([
        "agentWindowId",
        "lastAgentTabId",
        "agentTabs",
        "pausedTabs",
        "allowedTabs",
        "pendingPanelTabs",
      ]).catch(() => ({}))
    : {};

  state.browserId = stored.browserId || randomBrowserId();
  state.name = stored.name || defaultBrowserName();
  state.allowed = stored.allowed !== undefined ? Boolean(stored.allowed) : true;
  let migratedTabAccess = false;
  if (stored.tabAccess === "all" || stored.tabAccess === "agent") {
    state.tabAccess = stored.tabAccess;
  } else if (stored.onlyGroup === false) {
    state.tabAccess = "all";
    migratedTabAccess = true;
  } else {
    state.tabAccess = "agent";
    if (stored.onlyGroup !== undefined) migratedTabAccess = true;
  }
  state.allowChatTab = stored.allowChatTab !== undefined ? Boolean(stored.allowChatTab) : true;
  const jsMigrated = migrateJsSettings(stored);
  state.jsMode = jsMigrated.jsMode;
  state.jsSites = jsMigrated.jsSites;
  state.openMode = stored.openMode === "window" ? "window" : "tab";
  state.approvedSites = normalizeSiteList(stored.approvedSites);
  state.notifications = stored.notifications !== undefined ? Boolean(stored.notifications) : false;
  state.theme = stored.theme === "dark" || stored.theme === "light" ? stored.theme : "system";
  state.actions = Array.isArray(stored.actions) ? stored.actions.slice(0, MAX_ACTIONS) : [];
  state.agentWindowId = sessionStored.agentWindowId != null ? Number(sessionStored.agentWindowId) : null;
  state.lastAgentTabId = sessionStored.lastAgentTabId != null ? Number(sessionStored.lastAgentTabId) : null;
  agentTabs = AgentTabs.from(sessionStored.agentTabs);
  pausedTabs.clear();
  if (Array.isArray(sessionStored.pausedTabs)) {
    for (const id of sessionStored.pausedTabs) {
      if (id != null) pausedTabs.add(Number(id));
    }
  }
  loadAllowedTabsFromSession(sessionStored.allowedTabs);
  loadPendingTabs(sessionStored.pendingPanelTabs, pendingPanelTabs);

  await hubManager.loadHubs();

  if (!stored.browserId || !stored.name || migratedTabAccess || jsMigrated.migrated) {
    await saveState();
  }
}

async function saveSessionState() {
  if (!chrome.storage.session) return;
  try {
    await chrome.storage.session.set({
      agentWindowId: state.agentWindowId,
      lastAgentTabId: state.lastAgentTabId,
      agentTabs: agentTabs.toJSON(),
      pausedTabs: Array.from(pausedTabs),
      allowedTabs: serializeAllowedTabs(),
      pendingPanelTabs: serializePendingTabs(pendingPanelTabs),
    });
  } catch (_err) {
    // Ignore session storage errors.
  }
}

async function saveState() {
  await chrome.storage.local.set({
    browserId: state.browserId,
    name: state.name,
    allowed: state.allowed,
    tabAccess: state.tabAccess,
    allowChatTab: state.allowChatTab,
    jsMode: state.jsMode,
    jsSites: state.jsSites,
    allowJs: state.jsMode === "everywhere",
    openMode: state.openMode,
    approvedSites: state.approvedSites,
    notifications: state.notifications,
    theme: state.theme,
    actions: state.actions,
  });
}

function overallStatus() {
  if (hubManager.hasConnectedHub()) return "connected";
  if (hubManager.anyConnecting()) return "connecting";
  const all = hubManager.publicHubs();
  if (all.length > 0 && all.every((h) => h.status === "unpaired")) return "unpaired";
  return "disconnected";
}

function publicState() {
  const hubs = hubManager.publicHubs();
  const currentVersion = chrome.runtime.getManifest().version || "";
  const update = selectHubUpdate(hubs, currentVersion);
  return {
    hubs,
    paired: hubs.length > 0,
    status: overallStatus(),
    version: currentVersion,
    updateAvailable: update.version,
    updateSource: update.source,
    updateDownloadUrl: update.downloadUrl,
    selfUpdate: update.version ? selfUpdateWhy : "",
    name: state.name,
    allowed: state.allowed,
    tabAccess: state.tabAccess,
    allowChatTab: state.allowChatTab,
    allowedTabs: Array.from(allowedTabs),
    jsMode: state.jsMode,
    jsSites: state.jsSites,
    allowJs: state.jsMode === "everywhere",
    openMode: state.openMode,
    approvedSites: state.approvedSites,
    notifications: state.notifications,
    theme: state.theme,
    actions: state.actions,
  };
}

function broadcastState() {
  chrome.runtime.sendMessage({ type: "stateUpdate", state: publicState() }).catch(() => {
    // No UI page is open.
  });
}

function updateBadge() {
  if (activeOps > 0) {
    chrome.action.setBadgeText({ text: "AG" });
    chrome.action.setBadgeBackgroundColor({ color: "#4f46e5" });
    return;
  }
  if (hubManager.hasConnectedHub() && state.allowed) {
    chrome.action.setBadgeText({ text: "●" });
    chrome.action.setBadgeBackgroundColor({ color: "#10b981" });
    return;
  }
  chrome.action.setBadgeText({ text: "●" });
  chrome.action.setBadgeBackgroundColor({ color: "#64748b" });
}

async function recordAction(op, tabId, url, ok, error) {
  if (op === "tabs") return;
  const entry = {
    time: Date.now(),
    op,
    tabId: tabId != null ? tabId : null,
    url: url || "",
    ok: Boolean(ok),
    ...(error ? { error: String(error).slice(0, 140) } : {}),
  };
  state.actions.unshift(entry);
  if (state.actions.length > MAX_ACTIONS) {
    state.actions = state.actions.slice(0, MAX_ACTIONS);
  }
  saveActionsSoon();
  broadcastState();
}

// The recent-actions log goes to storage at most once a second, and alone: it used to rewrite every setting after every
// op, and the next op on the same tab waited for that write (the per-tab queue runs runCommand to its end).
const ACTIONS_SAVE_MS = 1000;
let actionsSaveTimer = null;

function saveActionsSoon() {
  if (actionsSaveTimer) return;
  actionsSaveTimer = setTimeout(() => {
    actionsSaveTimer = null;
    chrome.storage.local.set({ actions: state.actions }).catch(() => {});
  }, ACTIONS_SAVE_MS);
}

async function getAgentGroupIds() {
  const groups = await chrome.tabGroups.query({ title: GROUP_TITLE });
  return new Set(groups.map((g) => g.id));
}

// Runs fn after the previous one: two agents' `open` at once would otherwise make two Antigravity groups in a window,
// or two agent windows.
function withWindowLock(fn) {
  const run = windowLock.then(() => fn());
  windowLock = run.catch(() => {});
  return run;
}

function ensureInAntigravityGroup(tab) {
  return withWindowLock(() => groupIntoAntigravity(tab));
}

async function groupIntoAntigravity(tab) {
  const existing = await chrome.tabGroups.query({
    windowId: tab.windowId,
    title: GROUP_TITLE,
  });
  if (existing.length > 0) {
    await chrome.tabs.group({ tabIds: [tab.id], groupId: existing[0].id });
    return existing[0].id;
  }
  const groupId = await chrome.tabs.group({
    tabIds: [tab.id],
    createProperties: { windowId: tab.windowId },
  });
  await chrome.tabGroups.update(groupId, { title: GROUP_TITLE, color: "blue" });
  return groupId;
}

function enqueuePanelOp(fn) {
  panelOpQueue = panelOpQueue.then(fn).catch(() => {});
  return panelOpQueue;
}

function hasOpenPanel(windowId) {
  const ports = openPanels.get(Number(windowId));
  return Boolean(ports && ports.size > 0);
}

async function ungroupIfStillPendingInAgentGroup(tabId, agentGroupIds) {
  try {
    const tab = await chrome.tabs.get(Number(tabId));
    if (shouldUngroupPendingTab(tab, agentGroupIds)) {
      await chrome.tabs.ungroup(tab.id);
    }
  } catch (_err) {
    // Tab may have closed or already been ungrouped.
  }
}

async function handlePanelAttach(windowId, explicitTabId = null) {
  await init();
  const winId = Number(windowId);
  if (!Number.isFinite(winId) || !hasOpenPanel(winId)) return;

  let tab = null;
  if (explicitTabId != null && Number.isFinite(Number(explicitTabId))) {
    try {
      const candidate = await chrome.tabs.get(Number(explicitTabId));
      if (candidate && candidate.windowId === winId) {
        tab = candidate;
      }
    } catch (_err) {
      tab = null;
    }
  }
  if (!tab) {
    try {
      const tabs = await chrome.tabs.query({ active: true, windowId: winId });
      tab = (tabs && tabs[0]) || null;
    } catch (_err) {
      tab = null;
    }
  }

  const agentGroupIds = await getAgentGroupIds();
  const tabInfo = tab
    ? {
        id: tab.id,
        windowId: tab.windowId,
        groupId: tab.groupId,
        restricted: isRestrictedUrl(tab.url || tab.pendingUrl || ""),
      }
    : null;

  const plan = planPanelAttach(pendingPanelTabs, {
    windowId: winId,
    tab: tabInfo,
    agentGroupIds,
  });

  let changed = false;
  if (plan.action === "group" && tab) {
    try {
      const gid = await ensureInAntigravityGroup(tab);
      agentGroupIds.add(gid);
      pendingPanelTabs.set(tab.id, winId);
      changed = true;
    } catch (_err) {
      // Tab may have closed or be un-groupable (e.g. pinned).
    }
  } else if (plan.action === "skip" && tab && pendingPanelTabs.delete(tab.id)) {
    changed = true;
  }

  if (plan.ungroupTabIds.length > 0) {
    for (const oldTabId of plan.ungroupTabIds) {
      await ungroupIfStillPendingInAgentGroup(oldTabId, agentGroupIds);
      if (pendingPanelTabs.delete(oldTabId)) {
        changed = true;
      }
    }
  }

  if (changed) {
    await saveSessionState();
  }
}

async function handlePanelClosed(windowId) {
  await init();
  const winId = windowId != null && Number.isFinite(Number(windowId)) ? Number(windowId) : null;
  if (winId != null && hasOpenPanel(winId)) return;
  const toLeave = planPanelClose(pendingPanelTabs, winId);
  if (toLeave.length === 0) return;

  const agentGroupIds = await getAgentGroupIds();
  let changed = false;
  for (const tabId of toLeave) {
    await ungroupIfStillPendingInAgentGroup(tabId, agentGroupIds);
    if (pendingPanelTabs.delete(tabId)) {
      changed = true;
    }
  }
  if (changed) {
    await saveSessionState();
  }
}

function markPanelTabUsed(tabId) {
  const numId = Number(tabId);
  if (!Number.isFinite(numId)) return;
  enqueuePanelOp(async () => {
    await init();
    if (markPendingTabUsed(pendingPanelTabs, numId)) {
      await saveSessionState();
    }
  });
}

function isTabAllowedByPolicy(tab, groupIds) {
  const url = tab.url || tab.pendingUrl || "";
  if (isRestrictedUrl(url)) return false;
  if (state.tabAccess === "all") return true;
  if (groupIds.has(tab.groupId)) return true;
  if (allowedTabs.has(tab.id)) return true;
  if (isApprovedSite(url)) return true;
  return false;
}

async function ensureTabAllowed(tabId) {
  let tab;
  try {
    tab = await chrome.tabs.get(Number(tabId));
  } catch (_err) {
    throw new OpError("no_tab", `Tab ${tabId} does not exist.`);
  }
  if (pausedTabs.has(tab.id)) {
    throw new OpError("not_allowed", "the user paused agents on this tab");
  }
  const url = tab.url || tab.pendingUrl || "";
  if (isRestrictedUrl(url)) {
    throw new OpError("not_allowed", `Cannot access restricted browser or extension page (${url}).`);
  }
  if (state.tabAccess !== "all") {
    const groupIds = await getAgentGroupIds();
    if (!groupIds.has(tab.groupId) && !allowedTabs.has(tab.id) && !isApprovedSite(url)) {
      throw new OpError(
        "not_allowed",
        `Tab ${tab.id} is not allowed: the user can allow this tab (side panel … → Let agents use this tab) or all tabs in the extension's Permissions.`,
      );
    }
  }
  return tab;
}

function describeTabs(tabs, max = 4) {
  const list = tabs.slice(0, max).map((t) => `${t.id} ${tabHostFromUrl(t.url || t.pendingUrl || "") || t.url || ""}`.trim());
  return list.join(", ") + (tabs.length > max ? ", …" : "");
}

// The tab for a command without a tab id: the agent's own (ctx.owner), see agent_tabs.js pickTab.
async function resolveTargetTab(rawTabId, ctx = {}) {
  if (rawTabId !== undefined && rawTabId !== null && rawTabId !== "") {
    return ensureTabAllowed(Number(rawTabId));
  }
  const groupIds = await getAgentGroupIds();
  const allTabs = await chrome.tabs.query({});
  const candidates = allTabs.filter((t) => isTabAllowedByPolicy(t, groupIds));
  if (candidates.length === 0) {
    throw new OpError(
      "no_tab",
      state.tabAccess !== "all"
        ? `No accessible tabs in the "${GROUP_TITLE}" tab group, allowed tabs, or approved sites. Open a page first with open, or the user can allow a tab (side panel … → Let agents use this tab) or all tabs in the extension's Permissions.`
        : "No accessible tabs found.",
    );
  }
  const owner = cleanOwner(ctx.owner);
  let focusedWindowId = null;
  if (owner) {
    try {
      const win = await chrome.windows.getLastFocused({ windowTypes: ["normal"] });
      focusedWindowId = win && win.id != null ? win.id : null;
    } catch (_err) {
      // No normal window has had focus.
    }
  }
  const picked = pickTab(candidates, {
    owner,
    parent: ctx.parent,
    lastAgentTabId: state.lastAgentTabId,
    agentTabs,
    focusedWindowId,
  });
  if (!picked.tab) {
    const others = candidates.filter((t) => picked.others.includes(t.id));
    const free = candidates.filter((t) => !picked.others.includes(t.id));
    throw new OpError(
      "no_tab",
      "No tab of yours yet: open a page (browser_act open) or pass tab." +
        (others.length ? ` Other agents work in tab${others.length > 1 ? "s" : ""} ${describeTabs(others)}.` : "") +
        (free.length ? ` Free: ${describeTabs(free)}.` : ""),
    );
  }
  const chosen = picked.tab;
  if (pausedTabs.has(chosen.id)) {
    throw new OpError("not_allowed", "the user paused agents on this tab");
  }
  return chosen;
}

// After a command: the tab is now the owner's (and, for a caller that can't tell who it is, the browser's last agent
// tab — the one its next command without a tab goes to) — unless another agent works there (AgentTabs.claim).
async function rememberAgentTab(tabId, owner = "") {
  if (tabId == null) return;
  const o = cleanOwner(owner);
  if (agentTabs.claimedByOther(tabId, o)) return;
  let changed = agentTabs.claim(o, tabId);
  try {
    const tab = await chrome.tabs.get(Number(tabId));
    const groupIds = await getAgentGroupIds();
    if (!o && groupIds.has(tab.groupId) && state.lastAgentTabId !== tab.id) {
      state.lastAgentTabId = tab.id;
      changed = true;
    }
  } catch (_err) {
    changed = agentTabs.forgetTab(tabId) || changed;  // Tab may have closed.
  }
  if (changed) await saveSessionState();
}

async function getActiveChatWindowId() {
  const tabIds = Array.from(activeChatTabs);
  for (let i = tabIds.length - 1; i >= 0; i -= 1) {
    try {
      const tab = await chrome.tabs.get(tabIds[i]);
      if (!tab || tab.windowId == null) continue;
      const win = await chrome.windows.get(tab.windowId);
      if (win && win.id != null && win.type === "normal") {
        return win.id;
      }
    } catch (_err) {
      // Chat tab or its window may have closed.
    }
  }
  return null;
}

function getTargetWindowForTabMode(focus) {
  return withWindowLock(() => targetWindowForTabMode(focus));
}

async function targetWindowForTabMode(focus) {
  const chatWinId = await getActiveChatWindowId();
  if (chatWinId != null) {
    return { windowId: chatWinId, created: false, initialTabId: null };
  }
  try {
    const lastWin = await chrome.windows.getLastFocused({ windowTypes: ["normal"] });
    if (lastWin && lastWin.id != null && lastWin.type === "normal") {
      return { windowId: lastWin.id, created: false, initialTabId: null };
    }
  } catch (_err) {
    // No focused normal window; fall back to querying all normal windows.
  }
  try {
    const wins = await chrome.windows.getAll({ windowTypes: ["normal"] });
    if (Array.isArray(wins) && wins.length > 0) {
      const chosen = wins.find((w) => w.focused) || wins.find((w) => w.state !== "minimized") || wins[0];
      if (chosen && chosen.id != null) {
        return { windowId: chosen.id, created: false, initialTabId: null };
      }
    }
  } catch (_err) {
    // Fall through to creating a new normal window.
  }
  const win = await chrome.windows.create({
    url: "about:blank",
    focused: Boolean(focus),
    type: "normal",
  });
  const initialTabId = win.tabs && win.tabs[0] ? win.tabs[0].id : null;
  return { windowId: win.id, created: true, initialTabId };
}

function getOrCreateAgentWindow(focus) {
  return withWindowLock(() => agentWindow(focus));
}

async function agentWindow(focus) {
  if (state.agentWindowId != null) {
    try {
      const existing = await chrome.windows.get(state.agentWindowId);
      if (existing && existing.id != null) {
        if (focus) {
          await chrome.windows.update(existing.id, {
            ...(existing.state === "minimized" ? { state: "normal" } : {}),
            focused: true,
          });
        }
        return { windowId: existing.id, created: false, initialTabId: null };
      }
    } catch (_err) {
      state.agentWindowId = null;
    }
  }
  const win = await chrome.windows.create({
    url: "about:blank",
    focused: Boolean(focus),
    type: "normal",
  });
  state.agentWindowId = win.id;
  await saveSessionState();
  const initialTabId = win.tabs && win.tabs[0] ? win.tabs[0].id : null;
  return { windowId: win.id, created: true, initialTabId };
}

function prepareTabComplete(tabId, { expectNavigation = false, prevUrl = "", timeoutMs = OPEN_TIMEOUT_MS } = {}) {
  return new Promise((resolve) => {
    let settled = false;
    let sawLoading = !expectNavigation;
    let settleTimer = null;

    const finish = (status) => {
      if (settled) return;
      settled = true;
      clearTimeout(timer);
      if (settleTimer) clearTimeout(settleTimer);
      offDialog();
      chrome.tabs.onUpdated.removeListener(onUpdated);
      chrome.tabs.onRemoved.removeListener(onRemoved);
      resolve(status);
    };

    const onUpdated = (updatedId, info, tab) => {
      if (updatedId !== tabId) return;
      if (info.status === "loading") {
        sawLoading = true;
        if (settleTimer) {
          clearTimeout(settleTimer);
          settleTimer = null;
        }
        return;
      }
      if (info.url && info.url !== prevUrl && tab && tab.status === "complete") {
        finish("complete");
        return;
      }
      if (info.status === "complete" && sawLoading) {
        finish("complete");
      }
    };

    const onRemoved = (removedId) => {
      if (removedId === tabId) {
        finish("closed");
      }
    };

    const timer = setTimeout(() => finish("timeout"), timeoutMs);
    const offDialog = cdp.onDialog((id) => {
      if (id === tabId) finish("dialog");
    });
    chrome.tabs.onUpdated.addListener(onUpdated);
    chrome.tabs.onRemoved.addListener(onRemoved);

    if (expectNavigation) {
      settleTimer = setTimeout(() => {
        if (settled || sawLoading) return;
        chrome.tabs.get(tabId).then((t) => {
          if (t && t.status === "complete") {
            finish("complete");
          }
        }).catch(() => finish("closed"));
      }, 1500);
    }
  });
}

async function execInTopFrame(tabId, func, args = [], { timeoutMs = 0 } = {}) {
  const open = cdp.getOpenDialog(tabId);
  if (open) throw cdp.dialogError(tabId, open);
  const ms = Number(timeoutMs) > 0 ? Number(timeoutMs) : cdp.limits.scriptMs;
  let results;
  try {
    results = await cdp.withTimeout(
      chrome.scripting.executeScript({ target: { tabId, allFrames: false }, func, args }),
      ms,
      "page script timed out",
    );
  } catch (err) {
    if (String(err && err.message) !== "page script timed out") throw err;
    const d = cdp.getOpenDialog(tabId);
    throw d ? cdp.dialogError(tabId, d) : new OpError(
      "page_busy",
      `Tab ${tabId} didn't run a page script in ${cdp.formatMs(ms)}: a dialog, a long script or a frozen ` +
        "tab. Look at it (browser_page shot), answer a dialog with browser_act dialog, or open the page in a new tab " +
        "(new: true).",
    );
  }
  if (!results || results.length === 0) {
    throw new OpError("failed", `Could not run page script on tab ${tabId}.`);
  }
  return results[0].result;
}

async function resolveCoordinates(tabId, args) {
  if (args.ref) {
    const res = await execInTopFrame(tabId, resolveRef, [args.ref]);
    if (!res || !res.ok) {
      throw new OpError("failed", (res && res.error) || `Element "${args.ref}" not found.`);
    }
    return { x: res.x, y: res.y };
  }
  if (args.x != null && args.y != null) {
    return { x: Number(args.x), y: Number(args.y) };
  }
  throw new OpError("failed", "Either ref or x,y coordinates must be provided.");
}

function tabResult(tab, extra = {}) {
  return {
    data: { tabId: tab.id, url: tab.url || "", title: tab.title || "", ...extra },
    tabId: tab.id,
    url: tab.url || "",
    title: tab.title || "",
  };
}

// Real input (CDP: trusted events) works in a background tab and a minimized window too — no need to show the tab.
// In a hidden tab each event gets a short limit; if Chrome doesn't deliver it there in time, `dom()` (DOM events,
// untrusted) does the job instead. A page that runs no script at all, or shows a dialog, fails as it is.
// Hidden = what Chrome shows, not what the page says: focus emulation (cdp.js) makes every attached page say "visible".
async function realInput(tab, real, dom) {
  let hidden = !tab.active;
  if (!hidden && tab.windowId != null) {
    const win = await chrome.windows.get(tab.windowId).catch(() => null);
    hidden = Boolean(win && win.state === "minimized");
  }
  if (!hidden) return real(0);
  try {
    return await real(cdp.limits.hiddenInputMs);
  } catch (err) {
    const inputStuck = err && err.code === "page_busy" && String(err.method || "").startsWith("Input.");
    if (!inputStuck || cdp.getOpenDialog(tab.id)) throw err;
    return dom();
  }
}

// Keys held during a click, drag or hold ("shift", "alt+shift"…): an unknown word fails the op with the known ones.
function modifierKeys(spec) {
  try {
    return parseModifiers(spec);
  } catch (err) {
    throw new OpError("failed", String(err && err.message ? err.message : err));
  }
}

// Where a drag goes: `to` is an element ref or a point "x,y" (or toX / toY); `path` is points "x,y x,y …" or [[x, y]…].
function dragEnds(args) {
  const pt = /^\s*(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)\s*$/;
  const to = typeof args.to === "string" ? args.to.trim() : "";
  const m = to.match(pt);
  let via = [];
  if (Array.isArray(args.path)) {
    via = args.path.map((p) => (Array.isArray(p) ? [Number(p[0]), Number(p[1])] : [Number(p && p.x), Number(p && p.y)]));
  } else if (typeof args.path === "string" && args.path.trim()) {
    via = args.path.trim().split(/\s+/).map((w) => {
      const pm = w.match(pt);
      return pm ? [Number(pm[1]), Number(pm[2])] : [NaN, NaN];
    });
  }
  return {
    toRef: m ? "" : to,
    toX: m ? Number(m[1]) : args.toX,
    toY: m ? Number(m[2]) : args.toY,
    via,
  };
}

function clampMs(value, min, max, fallback) {
  const n = Number(value);
  return Number.isFinite(n) && value !== "" && value != null ? Math.max(min, Math.min(max, Math.round(n))) : fallback;
}

// ctx: { owner: who sent the command ("" unknown), parent: a subagent's parent agent, route: routeCommand()'s answer
// (agent_tabs.js) }.
async function dispatchOp(op, args, onTabActive = null, budgetMs = 0, ctx = {}) {
  if (!state.allowed) {
    throw new OpError(
      "not_allowed",
      'Agent control is disabled in the Antigravity Plus extension. Enable "Agents may control this browser" in extension settings.',
    );
  }
  const markActive = (tab) => {
    if (typeof onTabActive === "function" && tab && tab.id != null) {
      onTabActive(tab.id);
    }
  };

  switch (op) {
    case "tabs": {
      const groupIds = await getAgentGroupIds();
      const allTabs = await chrome.tabs.query({});
      const owner = cleanOwner(ctx.owner);
      const own = agentTabs.lastTab(owner);
      const tabs = [];
      for (const t of allTabs) {
        const isAgent = groupIds.has(t.groupId);
        const url = t.url || t.pendingUrl || "";
        if (isRestrictedUrl(url)) continue;
        if (state.tabAccess !== "all" && !isAgent && !allowedTabs.has(t.id) && !isApprovedSite(url)) continue;
        tabs.push({
          tabId: t.id,
          windowId: t.windowId,
          url,
          title: t.title || "",
          active: Boolean(t.active),
          agent: isAgent,
          ...(own === t.id ? { mine: true } : {}),
          ...(agentTabs.claimedByOther(t.id, owner) ? { otherAgent: true } : {}),
        });
      }
      return { data: { tabs }, tabId: null, url: "" };
    }

    case "open": {
      const targetUrl = String(args.url || "").trim();
      if (!targetUrl) {
        throw new OpError("failed", "URL is required for open.");
      }
      if (isRestrictedUrl(targetUrl)) {
        throw new OpError("not_allowed", `Cannot open restricted browser or extension URL (${targetUrl}).`);
      }
      // The page opens in the background: the user's tab stays as it is and no window is raised, unless `focus`.
      // Agents read, click and take screenshots in a background tab just as well.
      const focus = Boolean(args.focus);
      const owner = cleanOwner(ctx.owner);
      const route = ctx.route || {};
      const hasExplicitTab = args.tabId != null && args.tabId !== "";
      let tab = null;
      let prevUrl = "about:blank";

      let skipped = null;
      if (hasExplicitTab) {
        tab = await ensureTabAllowed(Number(args.tabId));
        const open = cdp.getOpenDialog(tab.id);
        if (open) throw cdp.dialogError(tab.id, open, `before going to ${targetUrl}`);
        prevUrl = tab.url || "";
        await cdp.ensureAttached(tab.id);
      } else if (!args.newTab && !route.newTab) {
        // Reuse the agent's own tab (a caller that can't tell who it is: the browser's last agent tab, unless another
        // agent works there now).
        const reuseId = owner ? agentTabs.lastTab(owner) : state.lastAgentTabId;
        if (reuseId != null && (owner || !agentTabs.claimedByOther(reuseId, ""))) {
          try {
            const candidate = await chrome.tabs.get(reuseId);
            const groupIds = await getAgentGroupIds();
            const candUrl = (candidate && (candidate.url || candidate.pendingUrl)) || "";
            if (candidate && cdp.getOpenDialog(candidate.id)) {
              skipped = candidate.id;  // it waits on a dialog: the page goes to a new tab, the dialog stays for the user
            } else if (candidate && groupIds.has(candidate.groupId) && !isRestrictedUrl(candUrl) && !pausedTabs.has(candidate.id)) {
              await cdp.ensureAttached(candidate.id);
              tab = candidate;
              prevUrl = candUrl;
            }
          } catch (_err) {
            tab = null;
            if (agentTabs.forgetTab(reuseId) || state.lastAgentTabId === reuseId) {
              if (state.lastAgentTabId === reuseId) state.lastAgentTabId = null;
              await saveSessionState();
            }
          }
        }
      }

      if (!tab) {
        const useSeparateWindow = state.openMode === "window";
        const winInfo = useSeparateWindow
          ? await getOrCreateAgentWindow(focus)
          : await getTargetWindowForTabMode(focus);
        if (winInfo.created && winInfo.initialTabId != null) {
          tab = await chrome.tabs.get(winInfo.initialTabId);
        } else {
          // The separate agent window shows the newest page, unless the user is working in that window right now.
          let showInAgentWindow = false;
          if (useSeparateWindow) {
            const win = await chrome.windows.get(winInfo.windowId).catch(() => null);
            showInAgentWindow = Boolean(win && !win.focused);
          }
          tab = await chrome.tabs.create({
            windowId: winInfo.windowId,
            url: "about:blank",
            active: focus || showInAgentWindow,
          });
        }
        await ensureInAntigravityGroup(tab);
        await cdp.ensureAttached(tab.id);
      }
      markActive(tab);

      const waitNav = prepareTabComplete(tab.id, {
        expectNavigation: true,
        prevUrl,
        timeoutMs: OPEN_TIMEOUT_MS,
      });
      await chrome.tabs.update(tab.id, {
        url: targetUrl,
        ...(focus ? { active: true } : {}),
      });
      if (focus && tab.windowId != null) {
        const win = await chrome.windows.get(tab.windowId);
        await chrome.windows.update(tab.windowId, {
          ...(win.state === "minimized" ? { state: "normal" } : {}),
          focused: true,
        });
      }
      const loadStatus = await waitNav;
      if (loadStatus === "closed") {
        throw new OpError("no_tab", `Tab ${tab.id} was closed while loading ${targetUrl}.`);
      }
      if (loadStatus === "dialog") {
        throw cdp.dialogError(tab.id, cdp.getOpenDialog(tab.id) || { type: "beforeunload", message: "" },
          `while opening ${targetUrl}`);
      }
      let finalTab;
      try {
        finalTab = await chrome.tabs.get(tab.id);
      } catch (_err) {
        throw new OpError("no_tab", `Tab ${tab.id} was closed while loading ${targetUrl}.`);
      }
      await rememberAgentTab(finalTab.id, owner);
      let note = "";
      if (skipped != null) {
        note = `tab ${skipped} shows a dialog (browser_act dialog with tab ${skipped} answers it), so this opened in a new tab`;
      } else if (route.busyTab != null && route.busyTab !== finalTab.id) {
        note = `tab ${route.busyTab} is busy with another command (another agent's), so this opened in a new tab; ` +
          `pass tab ${finalTab.id} in your next calls`;
      }
      return {
        data: {
          tabId: finalTab.id,
          url: finalTab.url || targetUrl,
          title: finalTab.title || "",
          status: loadStatus,
          ...(note ? { note } : {}),
        },
        tabId: finalTab.id,
        url: finalTab.url || targetUrl,
        title: finalTab.title || "",
      };
    }

    case "close": {
      const tab = await resolveTargetTab(args.tabId, ctx);
      await cdp.detachTab(tab.id);
      cdp.clearTabData(tab.id);
      if (agentTabs.forgetTab(tab.id) || state.lastAgentTabId === tab.id) {
        if (state.lastAgentTabId === tab.id) state.lastAgentTabId = null;
        await saveSessionState();
      }
      await chrome.tabs.remove(tab.id);
      return {
        data: { tabId: tab.id, url: tab.url || "", title: tab.title || "", closed: true },
        tabId: tab.id,
        url: tab.url || "",
        title: tab.title || "",
      };
    }

    case "activate": {
      // Shows the tab in its window. Raising the window too (focus) is for the user's explicit request only: on
      // Windows another app keeps the focus and Chrome just flashes on the taskbar.
      const tab = await resolveTargetTab(args.tabId, ctx);
      await chrome.tabs.update(tab.id, { active: true });
      if (args.focus && tab.windowId != null) {
        const win = await chrome.windows.get(tab.windowId);
        await chrome.windows.update(tab.windowId, {
          ...(win.state === "minimized" ? { state: "normal" } : {}),
          focused: true,
        });
      }
      return {
        data: { tabId: tab.id, windowId: tab.windowId, url: tab.url || "", title: tab.title || "", active: true },
        tabId: tab.id,
        url: tab.url || "",
        title: tab.title || "",
      };
    }

    case "back":
    case "forward":
    case "reload": {
      const tab = await resolveTargetTab(args.tabId, ctx);
      const open = cdp.getOpenDialog(tab.id);
      if (open) throw cdp.dialogError(tab.id, open);
      await cdp.ensureAttached(tab.id).catch(() => {});  // its dialog events say why a navigation stalls
      const waitNav = prepareTabComplete(tab.id, {
        expectNavigation: true,
        prevUrl: tab.url || "",
        timeoutMs: 15000,
      });
      if (op === "back") await chrome.tabs.goBack(tab.id);
      else if (op === "forward") await chrome.tabs.goForward(tab.id);
      else await chrome.tabs.reload(tab.id);
      const loadStatus = await waitNav;
      if (loadStatus === "closed") {
        throw new OpError("no_tab", `Tab ${tab.id} was closed during ${op}.`);
      }
      if (loadStatus === "dialog") {
        throw cdp.dialogError(tab.id, cdp.getOpenDialog(tab.id) || { type: "beforeunload", message: "" }, op);
      }
      let updated;
      try {
        updated = await chrome.tabs.get(tab.id);
      } catch (_err) {
        throw new OpError("no_tab", `Tab ${tab.id} was closed during ${op}.`);
      }
      return {
        data: { tabId: updated.id, url: updated.url || "", title: updated.title || "", status: loadStatus },
        tabId: updated.id,
        url: updated.url || "",
        title: updated.title || "",
      };
    }

    case "snapshot": {
      const tab = await resolveTargetTab(args.tabId, ctx);
      await cdp.ensureAttached(tab.id);
      const data = await execInTopFrame(tab.id, collectSnapshot, [{
        mode: args.mode === "text" ? "text" : "tree",
        all: Boolean(args.all),
        find: args.find || "",
        maxChars: args.maxChars || 20000,
      }]);
      return {
        data: { tabId: tab.id, ...data },
        tabId: tab.id,
        url: data.url || tab.url || "",
        title: data.title || tab.title || "",
      };
    }

    case "screenshot": {
      const tab = await resolveTargetTab(args.tabId, ctx);
      screenshotInFlightTabs.add(tab.id);
      let shot;
      try {
        const pendingSync = overlaySyncInFlight.get(tab.id);
        if (pendingSync) await pendingSync.catch(() => {});
        shot = await cdp.captureScreenshot(tab.id, {
          full: Boolean(args.full),
          quality: args.quality || 70,
          focus: Boolean(args.focus),
        });
      } finally {
        screenshotInFlightTabs.delete(tab.id);
      }
      markActive(tab);
      return {
        data: { tabId: tab.id, url: tab.url || "", title: tab.title || "", ...shot },
        tabId: tab.id,
        url: tab.url || "",
        title: tab.title || "",
      };
    }

    case "click": {
      const tab = await resolveTargetTab(args.tabId, ctx);
      const button = args.button === "right" ? "right" : "left";
      const dbl = Boolean(args.double);
      const mods = modifierKeys(args.modifiers);
      const viaDom = async (note) => {
        const res = await execInTopFrame(tab.id, domClick, [{
          ref: args.ref || "",
          x: args.x,
          y: args.y,
          button,
          double: dbl,
          flags: mods.flags,
        }]);
        if (!res || !res.ok) {
          throw new OpError("failed", (res && res.error) || "DOM click failed.");
        }
        return tabResult(tab, { x: res.x, y: res.y, input: "dom", note });
      };
      return realInput(tab, async (timeoutMs) => {
        const { x, y } = await resolveCoordinates(tab.id, args);
        const armed = args.ref
          ? await execInTopFrame(tab.id, armClickProbe, [args.ref, button]).catch(() => null)
          : null;
        await cdp.mouseClick(tab.id, x, y, { button, double: dbl, modifiers: mods.mask, timeoutMs });
        if (armed && armed.ok) {
          let probe = { hit: true, covered: false, elRemoved: false, disabled: false };
          try {
            probe = await execInTopFrame(tab.id, awaitClickProbe, [300]);
          } catch (_err) {
            probe = { hit: true, covered: false, elRemoved: false, disabled: false };
          }
          if (probe && !probe.hit && !probe.elRemoved && !probe.disabled) {
            return viaDom(probe.covered
              ? "element was covered by an overlay at its center, so DOM events were used (untrusted); dismiss the overlay if the page ignores them"
              : MISSED_CLICK_NOTE);
          }
        }
        return tabResult(tab, { x, y, input: "cdp" });
      }, () => viaDom(DOM_FALLBACK_NOTE));
    }

    case "hover": {
      const tab = await resolveTargetTab(args.tabId, ctx);
      return realInput(tab, async (timeoutMs) => {
        const { x, y } = await resolveCoordinates(tab.id, args);
        await cdp.mouseMove(tab.id, x, y, { timeoutMs });
        return tabResult(tab, { x, y, input: "cdp" });
      }, async () => {
        const res = await execInTopFrame(tab.id, domHover, [{ ref: args.ref || "", x: args.x, y: args.y }]);
        if (!res || !res.ok) {
          throw new OpError("failed", (res && res.error) || "DOM hover failed.");
        }
        return tabResult(tab, { x: res.x, y: res.y, input: "dom", note: DOM_FALLBACK_NOTE });
      });
    }

    case "drag": {
      const tab = await resolveTargetTab(args.tabId, ctx);
      const button = args.button === "right" ? "right" : "left";
      const mods = modifierKeys(args.modifiers);
      const holdMs = clampMs(args.hold, 0, 10000, 0);
      const { toRef, toX, toY, via } = dragEnds(args);
      const plan = await execInTopFrame(tab.id, dragPage, [{
        mode: "plan",
        ref: args.ref || "",
        x: args.x,
        y: args.y,
        toRef,
        toX,
        toY,
        dx: args.dx,
        dy: args.dy,
        via,
      }]);
      if (!plan || !plan.ok) throw new OpError("failed", (plan && plan.error) || "Drag failed.");
      const deadline = Date.now() + (budgetMs > 0 ? Math.max(1000, budgetMs - 500) : 30000);
      const label = toRef ? `Element "${toRef}"` : "";
      return realInput(tab, async (timeoutMs) => {
        const io = {
          ...cdp.gestureIO(tab.id, { timeoutMs }),
          dragStarted: async () => {
            const res = await execInTopFrame(tab.id, dragPage, [{ mode: "probe" }]).catch(() => null);
            return Boolean(res && res.started);
          },
          locate: () => execInTopFrame(tab.id, dragPage, [{ mode: "locate", ref: toRef }]),
        };
        const res = await cdp.withClickThrough(tab.id, () => gesture.drag(io, {
          from: plan.from,
          to: plan.to,
          via: plan.via,
          aim: plan.aim,
          locate: toRef ? io.locate : null,
          label,
          button,
          modifiers: mods.mask,
          hold: holdMs,
          steps: args.steps,
          deadline,
        }));
        return tabResult(tab, {
          from: res.from,
          to: res.to,
          drag: res.kind,
          moves: res.moves,
          ...(res.scrolled ? { scrolled: true } : {}),
          input: "cdp",
          ...(res.note ? { note: res.note } : {}),
        });
      }, async () => {
        if (toRef && !plan.toVisible) {
          throw new OpError(
            "failed",
            `Element "${toRef}" is out of view, and this background tab doesn't take real input in time (DOM ` +
              "events can't make the page scroll while dragging): scroll so both ends fit (browser_act scroll), or " +
              "browser_act activate shows the tab in its window (it switches the user's tab: only then).",
          );
        }
        const res = await execInTopFrame(tab.id, domGesture, [{
          kind: "drag",
          from: plan.from,
          to: plan.to || plan.aim,
          via: plan.via,
          button,
          flags: mods.flags,
          hold: holdMs,
        }], { timeoutMs: holdMs + cdp.limits.scriptMs });
        if (!res || !res.ok) throw new OpError("failed", (res && res.error) || "DOM drag failed.");
        return tabResult(tab, {
          from: plan.from,
          to: { x: res.x, y: res.y },
          drag: res.kind,
          input: "dom",
          note: [DOM_FALLBACK_NOTE, res.note].filter(Boolean).join("; "),
        });
      });
    }

    case "hold": {
      const tab = await resolveTargetTab(args.tabId, ctx);
      const button = args.button === "right" ? "right" : "left";
      const mods = modifierKeys(args.modifiers);
      const ms = clampMs(args.ms, 1, 60000, 1000);
      if (budgetMs > 0 && ms > budgetMs - 1000) {
        throw new OpError("failed", `A ${ms} ms hold doesn't fit in the call's time; pass a longer timeout.`);
      }
      return realInput(tab, async (timeoutMs) => {
        const { x, y } = await resolveCoordinates(tab.id, args);
        const io = cdp.gestureIO(tab.id, { timeoutMs });
        const res = await cdp.withClickThrough(tab.id, () => gesture.hold(io, {
          x, y, ms, button, modifiers: mods.mask,
        }));
        return tabResult(tab, { x: res.x, y: res.y, heldMs: res.heldMs, input: "cdp" });
      }, async () => {
        const { x, y } = await resolveCoordinates(tab.id, args);
        const res = await execInTopFrame(tab.id, domGesture, [{
          kind: "hold", from: { x, y }, button, flags: mods.flags, ms,
        }], { timeoutMs: ms + cdp.limits.scriptMs });
        if (!res || !res.ok) throw new OpError("failed", (res && res.error) || "DOM hold failed.");
        return tabResult(tab, { x: res.x, y: res.y, heldMs: res.heldMs, input: "dom", note: DOM_FALLBACK_NOTE });
      });
    }

    case "type": {
      const tab = await resolveTargetTab(args.tabId, ctx);
      return realInput(tab, async (timeoutMs) => {
        if (args.ref) {
          const { x, y } = await resolveCoordinates(tab.id, { ref: args.ref });
          await cdp.mouseClick(tab.id, x, y, { button: "left", double: false, timeoutMs });
        }
        await cdp.insertText(tab.id, args.text ?? "", { timeoutMs });
        if (args.submit) {
          await cdp.pressKey(tab.id, "Enter", { timeoutMs });
        }
        return tabResult(tab, { typed: String(args.text ?? "").length, input: "cdp" });
      }, async () => {
        const res = await execInTopFrame(tab.id, domType, [{
          ref: args.ref || "",
          text: args.text ?? "",
          submit: Boolean(args.submit),
        }]);
        if (!res || !res.ok) {
          throw new OpError("failed", (res && res.error) || "DOM type failed.");
        }
        return tabResult(tab, { typed: res.typed, input: "dom", note: DOM_FALLBACK_NOTE });
      });
    }

    case "key": {
      const tab = await resolveTargetTab(args.tabId, ctx);
      const keys = String(args.keys || "");
      return realInput(tab, async (timeoutMs) => {
        await cdp.pressKey(tab.id, args.keys, { timeoutMs });
        return tabResult(tab, { keys, input: "cdp" });
      }, async () => {
        const res = await execInTopFrame(tab.id, domKey, [parseKeyCombo(args.keys)]);
        if (!res || !res.ok) {
          throw new OpError("failed", (res && res.error) || "DOM key failed.");
        }
        return tabResult(tab, { keys, input: "dom", note: DOM_FALLBACK_NOTE });
      });
    }

    case "scroll": {
      const tab = await resolveTargetTab(args.tabId, ctx);
      const dx = Number(args.dx || 0);
      const dy = args.dy != null ? Number(args.dy) : (dx === 0 ? 500 : 0);
      return realInput(tab, async (timeoutMs) => {
        const coords = args.ref
          ? await resolveCoordinates(tab.id, { ref: args.ref })
          : await execInTopFrame(tab.id, getViewportCenter, []);
        await cdp.mouseWheel(tab.id, coords.x, coords.y, dx, dy, { timeoutMs });
        return tabResult(tab, { dx, dy, input: "cdp" });
      }, async () => {
        const res = await execInTopFrame(tab.id, domScroll, [{ ref: args.ref || "", dx, dy }]);
        if (!res || !res.ok) {
          throw new OpError("failed", (res && res.error) || "DOM scroll failed.");
        }
        return tabResult(tab, { dx, dy, input: "dom", note: DOM_FALLBACK_NOTE });
      });
    }

    case "select": {
      const tab = await resolveTargetTab(args.tabId, ctx);
      await cdp.ensureAttached(tab.id);
      const res = await execInTopFrame(tab.id, selectOption, [args.ref, args.value]);
      if (!res || !res.ok) {
        throw new OpError("failed", (res && res.error) || "Select failed.");
      }
      return {
        data: { tabId: tab.id, url: tab.url || "", title: tab.title || "", value: res.value, label: res.label },
        tabId: tab.id,
        url: tab.url || "",
        title: tab.title || "",
      };
    }

    case "wait": {
      const tab = await resolveTargetTab(args.tabId, ctx);
      markActive(tab);
      const timeoutMs = Math.max(100, Math.min(60000, Number(args.timeout || 10000)));
      if (args.ms != null) {
        const delay = Math.max(0, Math.min(timeoutMs, Number(args.ms)));
        await new Promise((r) => setTimeout(r, delay));
        const cur = await chrome.tabs.get(tab.id).catch(() => tab);
        return {
          data: { tabId: cur.id, url: cur.url || "", title: cur.title || "", waitedMs: delay },
          tabId: cur.id,
          url: cur.url || "",
          title: cur.title || "",
        };
      }
      if (args.text != null || args.gone != null) {
        const wantPresent = args.text != null;
        const needle = String(wantPresent ? args.text : args.gone);
        const deadline = Date.now() + timeoutMs;
        while (Date.now() <= deadline) {
          if (!state.allowed) {
            throw new OpError(
              "not_allowed",
              'Agent control is disabled in the Antigravity Plus extension. Enable "Agents may control this browser" in extension settings.',
            );
          }
          await ensureTabAllowed(tab.id);
          try {
            const res = await execInTopFrame(tab.id, checkTextPresence, [needle], {
              timeoutMs: Math.max(500, deadline - Date.now()),
            });
            if (Boolean(res && res.present) === wantPresent) {
              const cur = await chrome.tabs.get(tab.id).catch(() => tab);
              return {
                data: { tabId: cur.id, url: cur.url || "", title: cur.title || "", matched: true },
                tabId: cur.id,
                url: cur.url || "",
                title: cur.title || "",
              };
            }
          } catch (err) {
            if (err && err.code === "dialog") throw err;
            // Page may be navigating; keep polling until deadline.
          }
          await new Promise((r) => setTimeout(r, 200));
        }
        throw new OpError(
          "timeout",
          wantPresent
            ? `Timed out after ${timeoutMs} ms waiting for text "${needle}".`
            : `Timed out after ${timeoutMs} ms waiting for text "${needle}" to disappear.`,
        );
      }
      throw new OpError("failed", "wait requires ms, text, or gone.");
    }

    case "console": {
      const tab = await resolveTargetTab(args.tabId, ctx);
      await cdp.ensureAttached(tab.id);
      const entries = cdp.getConsoleEntries(tab.id, {
        errors: Boolean(args.errors),
        limit: args.limit || 50,
      });
      return {
        data: { tabId: tab.id, url: tab.url || "", title: tab.title || "", entries },
        tabId: tab.id,
        url: tab.url || "",
        title: tab.title || "",
      };
    }

    case "network": {
      const tab = await resolveTargetTab(args.tabId, ctx);
      await cdp.ensureAttached(tab.id);
      const entries = cdp.getNetworkEntries(tab.id, {
        limit: args.limit || 50,
      });
      return {
        data: { tabId: tab.id, url: tab.url || "", title: tab.title || "", entries },
        tabId: tab.id,
        url: tab.url || "",
        title: tab.title || "",
      };
    }

    case "eval": {
      if (state.jsMode === "off") {
        const check = checkJsAllowed(state.jsMode, state.jsSites, "");
        throw new OpError("not_allowed", check.error);
      }
      const tab = await resolveTargetTab(args.tabId, ctx);
      const jsCheck = checkJsAllowed(state.jsMode, state.jsSites, tab.url || "");
      if (!jsCheck.allowed) {
        throw new OpError("not_allowed", jsCheck.error);
      }
      const data = await cdp.evaluateJs(tab.id, args.expression, {
        timeoutMs: budgetMs > 2000 ? budgetMs - 1000 : 0,
      });
      return {
        data: { tabId: tab.id, url: tab.url || "", title: tab.title || "", ...data },
        tabId: tab.id,
        url: tab.url || "",
        title: tab.title || "",
      };
    }

    case "dialog": {
      const tab = await resolveTargetTab(args.tabId, ctx);
      markActive(tab);
      const accept = Boolean(args.accept);
      const answered = await cdp.handleDialog(tab.id, { accept, text: args.text });
      const cur = await chrome.tabs.get(tab.id).catch(() => tab);
      return {
        data: { tabId: cur.id, url: cur.url || "", title: cur.title || "", dialog: answered, accepted: accept },
        tabId: cur.id,
        url: cur.url || "",
        title: cur.title || "",
      };
    }

    default:
      throw new OpError("failed", `Unknown operation "${op}".`);
  }
}

const OP_DEADLINE = Symbol("op deadline");
const DIAGNOSE_MS = 1500;  // a look at a stuck op's tab
const REPLY_SLACK_MS = 1000;  // the reply's way back to the hub

// How long an op may run: the hub's limit (timeout_ms, from when the command arrived) minus the time to look at the
// tab and to reply. null: an older hub that sends no limit — the op runs as long as it takes.
function opBudgetMs(msg) {
  const limit = Number(msg.timeout_ms);
  if (!(limit > 0)) return null;
  const waited = msg.receivedAt ? Date.now() - msg.receivedAt : 0;
  return limit - waited - DIAGNOSE_MS - REPLY_SLACK_MS;
}

// Why an op ran out of time: a dialog in one of its tabs, a tab that doesn't answer, or just slow.
async function stuckOpError(op, args, markedTabs, routeTab = null) {
  const ids = [];
  for (const id of [args.tabId, ...markedTabs, routeTab]) {
    const n = id != null && id !== "" ? Number(id) : NaN;
    if (Number.isFinite(n) && !ids.includes(n)) ids.push(n);
  }
  for (const id of ids) {
    const d = cdp.getOpenDialog(id);
    if (d) return cdp.dialogError(id, d, `${op} is stuck behind it`);
  }
  const id = ids[0];
  let answers = false;
  if (id != null) {
    try {
      await cdp.withTimeout(
        chrome.scripting.executeScript({ target: { tabId: id, allFrames: false }, func: () => 1 }),
        DIAGNOSE_MS,
        "probe timed out",
      );
      answers = true;
    } catch (err) {
      if (String(err && err.message) === "probe timed out") {
        const d = cdp.getOpenDialog(id);
        return d ? cdp.dialogError(id, d, `${op} is stuck behind it`) : new OpError(
          "page_busy",
          `${op} didn't finish: tab ${id} doesn't answer — a dialog («Leave site?», alert), a long script or a frozen ` +
            "tab. Look at it (browser_page shot), answer a dialog with browser_act dialog, or open the page in a new " +
            "tab (new: true).",
        );
      }
    }
  }
  return new OpError("timeout", `${op} didn't finish in time${answers ? ` (tab ${id} answers)` : ""}; try again with a longer timeout.`);
}

async function runCommand(msg, sendReply, route = null) {
  const id = msg.id;
  const op = String(msg.op || "");
  const args = (msg.args && typeof msg.args === "object") ? msg.args : {};
  const owner = cleanOwner(msg.owner);
  const ctx = { owner, parent: owner ? cleanOwner(msg.parent) : "", route };
  const routeTab = route && /^tab:/.test(route.key) ? Number(route.key.slice(4)) : null;

  activeOps += 1;
  updateBadge();
  let tabId = args.tabId != null ? Number(args.tabId) : null;
  let url = "";
  const markedTabs = new Set();
  let finished = false;  // an op past its deadline may still run on: it no longer marks tabs as busy
  const onTabActive = (id) => {
    if (finished || op === "tabs" || op === "close" || id == null) return;
    const numId = Number(id);
    markPanelTabUsed(numId);
    if (!markedTabs.has(numId)) {
      markedTabs.add(numId);
      markTabOpStart(numId);
    }
  };

  const budgetMs = opBudgetMs(msg);
  let deadlineTimer = null;
  try {
    if (budgetMs !== null && budgetMs <= 0) {
      throw new OpError("timeout", `${op} waited too long behind the browser's previous command; the hub has given up on it.`);
    }
    const work = dispatchOp(op, args, onTabActive, budgetMs || 0, ctx);
    work.catch(() => {});  // after its deadline nobody awaits it
    const res = budgetMs === null ? await work : await Promise.race([
      work,
      new Promise((resolve) => {
        deadlineTimer = setTimeout(() => resolve(OP_DEADLINE), budgetMs);
      }),
    ]);
    if (res === OP_DEADLINE) {
      throw await stuckOpError(op, args, markedTabs, routeTab);
    }
    tabId = res.tabId;
    url = res.url;
    if (op !== "close" && op !== "tabs" && tabId != null) {
      await rememberAgentTab(tabId, owner);
      onTabActive(tabId);
    }
    sendReply({ type: "result", id, ok: true, data: res.data });
    await recordAction(op, tabId, url, true);
  } catch (err) {
    const code = err instanceof OpError || err instanceof cdp.CdpError ? err.code : "failed";
    const message = String(err && err.message ? err.message : err);
    sendReply({ type: "result", id, ok: false, error: message, code });
    await recordAction(op, tabId, url, false, message);
  } finally {
    finished = true;
    if (deadlineTimer) clearTimeout(deadlineTimer);
    for (const id of markedTabs) {
      markTabOpEnd(id);
    }
    activeOps = Math.max(0, activeOps - 1);
    updateBadge();
  }
}

async function enforceGroupDetachment() {
  if (state.tabAccess === "all") return;
  const groupIds = await getAgentGroupIds();
  const attachedIds = await cdp.listAttachedTabIds();
  for (const tabId of attachedIds) {
    try {
      const tab = await chrome.tabs.get(tabId);
      const url = tab.url || tab.pendingUrl || "";
      if (!groupIds.has(tab.groupId) && !allowedTabs.has(tab.id) && !isApprovedSite(url)) {
        await cdp.detachTab(tabId);
      }
    } catch (_err) {
      cdp.clearTabData(tabId);
    }
  }
}

async function listTabsForAccess() {
  const allTabs = await chrome.tabs.query({});
  const groupIds = await getAgentGroupIds();
  const openIds = new Set(allTabs.map((t) => t.id));
  let pruned = false;
  for (const id of Array.from(allowedTabs)) {
    if (!openIds.has(id)) {
      allowedTabs.delete(id);
      pruned = true;
    }
  }
  if (pruned) {
    await saveSessionState();
    hubManager.sendStateToAll();
  }

  const allowedList = [];
  const openList = [];
  for (const t of allTabs) {
    const url = t.url || t.pendingUrl || "";
    const restricted = isRestrictedUrl(url);
    const isAllowed = allowedTabs.has(t.id);
    const info = {
      tabId: t.id,
      title: t.title || url || `Tab ${t.id}`,
      url,
      host: tabHostFromUrl(url),
      favIconUrl: t.favIconUrl || "",
      active: Boolean(t.active),
      inGroup: groupIds.has(t.groupId),
      approvedSite: isApprovedSite(url),
      allowed: isAllowed,
      restricted,
    };
    if (isAllowed) {
      allowedList.push(info);
    } else if (!restricted) {
      openList.push(info);
    }
  }
  return { allowedTabs: allowedList, openTabs: openList };
}

async function getActiveTabContext({ includeSelection = false } = {}) {
  const tabs = await chrome.tabs.query({ active: true, lastFocusedWindow: true });
  const tab = tabs && tabs[0];
  if (!tab) return null;
  const url = tab.url || tab.pendingUrl || "";
  const groupIds = await getAgentGroupIds();
  const restricted = isRestrictedUrl(url);
  const inGroup = groupIds.has(tab.groupId);
  const approvedSite = isApprovedSite(url);
  const tabAllowed = allowedTabs.has(tab.id);
  const ctx = {
    tabId: tab.id,
    url,
    title: tab.title || "",
    restricted,
    inGroup,
    approvedSite,
    tabAllowed,
    canAccess: Boolean(
      state.allowed && !restricted && !pausedTabs.has(tab.id) &&
      (state.tabAccess === "all" || inGroup || tabAllowed || approvedSite),
    ),
  };
  if (includeSelection && !restricted) {
    try {
      const results = await chrome.scripting.executeScript({
        target: { tabId: tab.id, allFrames: false },
        func: () => String(window.getSelection ? window.getSelection() : "").trim().slice(0, 4096),
      });
      if (results && results[0] && results[0].result) {
        ctx.selection = String(results[0].result);
      }
    } catch (_err) {
      // Ignore pages where script injection is not permitted.
    }
  }
  return ctx;
}

function setupSidePanelAndMenus() {
  if (chrome.sidePanel && typeof chrome.sidePanel.setPanelBehavior === "function") {
    chrome.sidePanel.setPanelBehavior({ openPanelOnActionClick: true }).catch(() => {});
  }
  if (chrome.contextMenus && typeof chrome.contextMenus.removeAll === "function") {
    chrome.contextMenus.removeAll(() => {
      chrome.contextMenus.create({
        id: CTX_ASK_SELECTION,
        title: chrome.i18n.getMessage("ctxAskSelection") || "Ask Antigravity about this",
        contexts: ["selection"],
      });
    });
  }
}

if (chrome.contextMenus && chrome.contextMenus.onClicked) {
  chrome.contextMenus.onClicked.addListener((info, tab) => {
    if (info.menuItemId !== CTX_ASK_SELECTION || !tab) return;
    const payload = {
      selection: String(info.selectionText || "").trim().slice(0, 4096),
      tabId: tab.id,
      url: tab.url || "",
      title: tab.title || "",
      ts: Date.now(),
    };
    if (chrome.storage.session) {
      chrome.storage.session.set({ pendingSelection: payload }).catch(() => {});
    }
    chrome.runtime.sendMessage({ type: "attachSelection", ...payload }).catch(() => {});
    if (chrome.sidePanel && typeof chrome.sidePanel.open === "function" && tab.windowId != null) {
      chrome.sidePanel.open({ windowId: tab.windowId }).catch(() => {});
    }
  });
}

if (chrome.commands && chrome.commands.onCommand) {
  chrome.commands.onCommand.addListener(async (command) => {
    if (command !== "open-side-panel") return;
    if (!chrome.sidePanel || typeof chrome.sidePanel.open !== "function") return;
    try {
      const win = await chrome.windows.getLastFocused();
      if (win && win.id != null) {
        await chrome.sidePanel.open({ windowId: win.id });
      }
    } catch (_err) {
      // Ignore if no focused window.
    }
  });
}

if (chrome.runtime && chrome.runtime.onConnect) {
  chrome.runtime.onConnect.addListener((port) => {
    if (!port || port.name !== PANEL_PORT_NAME) return;
    let portWindowId = null;

    port.onMessage.addListener((msg) => {
      if (!msg || typeof msg !== "object") return;
      if (msg.type !== "panelAttach" && msg.type !== "panelTab") return;
      const winId = msg.windowId != null ? Number(msg.windowId) : NaN;
      if (!Number.isFinite(winId)) return;

      if (portWindowId != null && portWindowId !== winId) {
        const prevSet = openPanels.get(portWindowId);
        if (prevSet) {
          prevSet.delete(port);
          if (prevSet.size === 0) openPanels.delete(portWindowId);
        }
      }
      portWindowId = winId;
      let set = openPanels.get(winId);
      if (!set) {
        set = new Set();
        openPanels.set(winId, set);
      }
      set.add(port);

      const explicitTabId = msg.tabId != null ? Number(msg.tabId) : null;
      enqueuePanelOp(() => handlePanelAttach(winId, explicitTabId));
    });

    port.onDisconnect.addListener(() => {
      if (portWindowId == null) return;
      const winId = portWindowId;
      portWindowId = null;
      const set = openPanels.get(winId);
      if (set) {
        set.delete(port);
        if (set.size === 0) {
          openPanels.delete(winId);
        }
      }
      if (!hasOpenPanel(winId)) {
        enqueuePanelOp(() => handlePanelClosed(winId));
      }
      scheduleSelfUpdateCheck(1500);  // a newer version waited for the panel to close
    });
  });
}

if (chrome.sidePanel && chrome.sidePanel.onClosed && typeof chrome.sidePanel.onClosed.addListener === "function") {
  chrome.sidePanel.onClosed.addListener((info) => {
    const winId = info && info.windowId != null ? Number(info.windowId) : null;
    enqueuePanelOp(() => handlePanelClosed(winId));
  });
}

if (chrome.tabs && chrome.tabs.onActivated) {
  chrome.tabs.onActivated.addListener(({ tabId, windowId }) => {
    if (windowId == null) return;
    enqueuePanelOp(async () => {
      await init();
      if (hasOpenPanel(windowId)) {
        await handlePanelAttach(windowId, tabId);
      } else if (planPanelClose(pendingPanelTabs, windowId).length > 0) {
        await handlePanelClosed(windowId);
      }
    });
  });
}

chrome.runtime.onMessage.addListener((msg, sender, sendResponse) => {
  (async () => {
    await init();
    if (!msg || typeof msg !== "object") {
      sendResponse({ ok: false, error: "Invalid message" });
      return;
    }

    if (msg.type === "overlayPause") {
      const tabId = sender && sender.tab && sender.tab.id != null ? Number(sender.tab.id) : null;
      if (tabId != null) {
        pausedTabs.add(tabId);
        if (overlayHoldTimers.has(tabId)) {
          clearTimeout(overlayHoldTimers.get(tabId));
          overlayHoldTimers.delete(tabId);
        }
        await saveSessionState();
        chatManager.cancelByTab(tabId);
        await syncTabOverlay(tabId);
      }
      sendResponse({ ok: true });
      return;
    }

    if (msg.type === "overlayResume") {
      const tabId = sender && sender.tab && sender.tab.id != null ? Number(sender.tab.id) : null;
      if (tabId != null) {
        pausedTabs.delete(tabId);
        await saveSessionState();
        await syncTabOverlay(tabId);
      }
      sendResponse({ ok: true });
      return;
    }

    if (msg.type === "getState") {
      sendResponse({ ok: true, state: publicState() });
      return;
    }

    if (msg.type === "pair") {
      const res = await hubManager.pairHub({
        address: msg.address || msg.hubAddr,
        code: msg.code,
        name: msg.name,
      });
      if (res.ok && res.browserName && res.browserName !== state.name) {
        state.name = res.browserName;
        await saveState();
      }
      sendResponse({ ...res, state: publicState() });
      return;
    }

    if (msg.type === "findHubs") {
      const res = await hubManager.discoverLocalHubs();
      sendResponse({ ...res, state: publicState() });
      return;
    }

    if (msg.type === "forget") {
      const res = await hubManager.forgetHub(msg.hubId);
      if (!hubManager.hasConnectedHub()) {
        await cdp.detachAll();
      }
      sendResponse({ ...res, state: publicState() });
      return;
    }

    if (msg.type === "reconnect") {
      if (msg.hubId) {
        hubManager.reconnectHub(msg.hubId);
      } else {
        hubManager.reconnectAll();
      }
      sendResponse({ ok: true, state: publicState() });
      return;
    }

    if (msg.type === "disconnect") {
      if (msg.hubId) {
        hubManager.disconnectHub(msg.hubId);
      } else {
        hubManager.disconnectAll();
      }
      if (!hubManager.hasConnectedHub()) {
        await cdp.detachAll();
      }
      sendResponse({ ok: true, state: publicState() });
      return;
    }

    if (msg.type === "updateSettings") {
      if (msg.allowed !== undefined) state.allowed = Boolean(msg.allowed);
      if (msg.tabAccess === "all" || msg.tabAccess === "agent") {
        state.tabAccess = msg.tabAccess;
      } else if (msg.onlyGroup !== undefined) {
        state.tabAccess = msg.onlyGroup ? "agent" : "all";
      }
      if (msg.allowChatTab !== undefined) state.allowChatTab = Boolean(msg.allowChatTab);
      if (JS_MODES.has(msg.jsMode)) {
        state.jsMode = msg.jsMode;
      } else if (msg.allowJs !== undefined) {
        state.jsMode = msg.allowJs ? "everywhere" : "off";
      }
      if (Array.isArray(msg.jsSites)) {
        state.jsSites = normalizeSiteList(msg.jsSites);
      }
      if (msg.openMode === "tab" || msg.openMode === "window") {
        state.openMode = msg.openMode;
      }
      if (msg.notifications !== undefined) state.notifications = Boolean(msg.notifications);
      if (msg.theme === "system" || msg.theme === "dark" || msg.theme === "light") {
        state.theme = msg.theme;
      }
      if (Array.isArray(msg.approvedSites)) {
        const unique = [];
        const seen = new Set();
        for (const raw of msg.approvedSites) {
          const norm = normalizeSiteEntry(raw);
          if (norm && !seen.has(norm)) {
            seen.add(norm);
            unique.push(norm);
          }
        }
        state.approvedSites = unique;
      }
      if (msg.name !== undefined && String(msg.name).trim()) {
        state.name = String(msg.name).trim();
      }
      await saveState();
      if (!state.allowed) {
        await cdp.detachAll();
      } else if (state.tabAccess !== "all") {
        await enforceGroupDetachment();
      }
      hubManager.sendStateToAll();
      updateBadge();
      broadcastState();
      sendResponse({ ok: true, state: publicState() });
      return;
    }

    if (msg.type === "setTabAllowed") {
      const tabId = msg.tabId != null ? Number(msg.tabId) : NaN;
      if (!Number.isFinite(tabId)) {
        sendResponse({ ok: false, error: "Invalid tabId" });
        return;
      }
      const wantAllowed = Boolean(msg.allowed);
      if (wantAllowed) {
        let tab;
        try {
          tab = await chrome.tabs.get(tabId);
        } catch (_err) {
          sendResponse({ ok: false, error: `Tab ${tabId} does not exist.` });
          return;
        }
        const url = tab.url || tab.pendingUrl || "";
        if (isRestrictedUrl(url)) {
          sendResponse({ ok: false, error: `Cannot allow restricted page (${url}).` });
          return;
        }
        allowedTabs.add(tabId);
      } else {
        allowedTabs.delete(tabId);
        await enforceGroupDetachment();
      }
      await saveSessionState();
      hubManager.sendStateToAll();
      broadcastState();
      sendResponse({ ok: true, allowed: allowedTabs.has(tabId), state: publicState() });
      return;
    }

    if (msg.type === "listTabsForAccess") {
      const data = await listTabsForAccess();
      sendResponse({ ok: true, ...data, state: publicState() });
      return;
    }

    if (msg.type === "clearActions") {
      state.actions = [];
      await saveState();
      broadcastState();
      sendResponse({ ok: true, state: publicState() });
      return;
    }

    if (msg.type === "openConnect") {
      const addr = String(msg.hubAddr || "").trim();
      const targetUrl = chrome.runtime.getURL(
        addr ? `options.html?pair=${encodeURIComponent(addr)}` : "options.html",
      );
      await chrome.tabs.create({ url: targetUrl });
      sendResponse({ ok: true });
      return;
    }

    if (msg.type === "openOptions") {
      const section = msg.section ? `#${encodeURIComponent(msg.section)}` : "";
      const targetUrl = chrome.runtime.getURL(`options.html${section}`);
      await chrome.tabs.create({ url: targetUrl });
      sendResponse({ ok: true });
      return;
    }

    if (msg.type === "getActiveTabContext") {
      const ctx = await getActiveTabContext({ includeSelection: Boolean(msg.includeSelection) });
      sendResponse({ ok: true, context: ctx });
      return;
    }

    if (msg.type === "consumePendingSelection") {
      let pending = null;
      if (chrome.storage.session) {
        const res = await chrome.storage.session.get(["pendingSelection"]).catch(() => ({}));
        pending = res.pendingSelection || null;
        if (pending) {
          await chrome.storage.session.remove(["pendingSelection"]).catch(() => {});
        }
      }
      sendResponse({ ok: true, pending });
      return;
    }

    if (msg.type === "chatState") {
      sendResponse({ ok: true, snapshot: chatManager.getSnapshot(msg.hubId || "") });
      return;
    }

    if (msg.type === "chatMeta") {
      const sent = chatManager.requestMeta(msg.hubId);
      sendResponse({ ok: sent });
      return;
    }

    if (msg.type === "chatThreads") {
      const sent = chatManager.requestThreads(msg.hubId);
      sendResponse({ ok: sent });
      return;
    }

    if (msg.type === "chatHistory") {
      const sent = chatManager.requestHistory(msg.hubId, msg.thread);
      sendResponse({ ok: sent });
      return;
    }

    if (msg.type === "chatSend") {
      const ctx = msg.context && typeof msg.context === "object" ? { ...msg.context } : null;
      if (ctx && ctx.tabId != null) {
        const tabId = Number(ctx.tabId);
        const url = String(ctx.url || "");
        if (Number.isFinite(tabId)) {
          markPanelTabUsed(tabId);
        }
        if (state.allowChatTab && Number.isFinite(tabId) && !isRestrictedUrl(url)) {
          if (!allowedTabs.has(tabId)) {
            allowedTabs.add(tabId);
            await saveSessionState();
            hubManager.sendStateToAll();
            broadcastState();
          }
        }
        let tabAccessible = false;
        if (state.allowed && Number.isFinite(tabId) && !pausedTabs.has(tabId) && !isRestrictedUrl(url)) {
          if (state.tabAccess === "all" || allowedTabs.has(tabId) || isApprovedSite(url)) {
            tabAccessible = true;
          } else {
            try {
              const tab = await chrome.tabs.get(tabId);
              const groupIds = await getAgentGroupIds();
              if (groupIds.has(tab.groupId)) tabAccessible = true;
            } catch (_err) {
              // Tab may have closed.
            }
          }
        }
        ctx.tabAllowed = tabAccessible;
      }
      const res = chatManager.sendMessage(msg.hubId, {
        thread: msg.thread || null,
        text: msg.text,
        workspace: msg.workspace || "",
        model: msg.model || "",
        via: msg.via || "auto",
        context: ctx,
      });
      sendResponse(res);
      return;
    }

    if (msg.type === "chatCancel") {
      const sent = chatManager.cancelTurn(msg.hubId, msg.thread);
      sendResponse({ ok: sent });
      return;
    }

    if (msg.type === "chatSites") {
      const sent = chatManager.requestSites(msg.hubId);
      sendResponse({ ok: sent });
      return;
    }

    if (msg.type === "chatClearSite") {
      const sent = chatManager.clearSite(msg.hubId, msg.site);
      sendResponse({ ok: sent });
      return;
    }

    if (msg.type === "chatClearSites") {
      const sent = chatManager.clearSites(msg.hubId);
      sendResponse({ ok: sent });
      return;
    }

    sendResponse({ ok: false, error: "Unknown message type" });
  })().catch((err) => {
    sendResponse({ ok: false, error: String(err && err.message ? err.message : err) });
  });
  return true;
});

chrome.tabs.onRemoved.addListener((tabId) => {
  init().then(() => {
    cdp.clearTabData(tabId);
    activeOpTabs.delete(tabId);
    activeChatTabs.delete(tabId);
    if (overlayHoldTimers.has(tabId)) {
      clearTimeout(overlayHoldTimers.get(tabId));
      overlayHoldTimers.delete(tabId);
    }
    let sessionChanged = false;
    let accessChanged = false;
    if (allowedTabs.delete(tabId)) {
      sessionChanged = true;
      accessChanged = true;
    }
    if (pausedTabs.delete(tabId)) {
      sessionChanged = true;
    }
    if (pendingPanelTabs.delete(tabId)) {
      sessionChanged = true;
    }
    if (state.lastAgentTabId === tabId) {
      state.lastAgentTabId = null;
      sessionChanged = true;
    }
    if (agentTabs.forgetTab(tabId)) {
      sessionChanged = true;
    }
    if (sessionChanged) {
      return saveSessionState().then(() => {
        if (accessChanged) {
          hubManager.sendStateToAll();
          broadcastState();
        }
      });
    }
  }).catch(() => {});
});

chrome.tabs.onUpdated.addListener((tabId, changeInfo) => {
  if (changeInfo.groupId !== undefined || changeInfo.url !== undefined) {
    init().then(() => {
      if (state.tabAccess !== "all") {
        return enforceGroupDetachment();
      }
    }).catch(() => {});
  }
  if (changeInfo.status === "complete") {
    init().then(() => {
      if (pausedTabs.has(tabId) || isTabOverlayActive(tabId)) {
        return syncTabOverlay(tabId);
      }
    }).catch(() => {});
  }
});

chrome.windows.onRemoved.addListener((windowId) => {
  openPanels.delete(windowId);
  init().then(() => {
    let changed = false;
    if (state.agentWindowId === windowId) {
      state.agentWindowId = null;
      changed = true;
    }
    for (const tabId of planPanelClose(pendingPanelTabs, windowId)) {
      if (pendingPanelTabs.delete(tabId)) {
        changed = true;
      }
    }
    if (changed) {
      return saveSessionState();
    }
  }).catch(() => {});
});

chrome.alarms.onAlarm.addListener(async (alarm) => {
  if (alarm.name !== ALARM_RECONNECT) return;
  await init();
  hubManager.ensureConnectedAll();
  if (!hubManager.hasLocalHub()) {
    await hubManager.discoverLocalHubs();
  }
  await hubManager.refreshLocalVersions().catch(() => false);
  await checkSelfUpdate().catch(() => {});
});

// ── Self-update (self_update.js): load the newer copy of this folder that the plugin's installer put there ──

function scheduleSelfUpdateCheck(delayMs) {
  if (selfUpdateTimer) clearTimeout(selfUpdateTimer);
  selfUpdateTimer = setTimeout(() => {
    selfUpdateTimer = null;
    checkSelfUpdate().catch(() => {});
  }, delayMs);
}

async function openViewCount() {
  try {
    const views = await chrome.runtime.getContexts({ contextTypes: ["SIDE_PANEL", "TAB", "POPUP"] });
    return views.length;
  } catch (_err) {
    return openPanels.size;
  }
}

async function checkSelfUpdate() {
  const currentVersion = chrome.runtime.getManifest().version || "";
  const update = selectHubUpdate(hubManager.publicHubs(), currentVersion);
  if (update.version !== updateSeen.version) {
    updateSeen = { version: update.version, at: update.version ? Date.now() : 0 };
  }
  let installType = "";
  try {
    installType = (await chrome.management.getSelf()).installType || "";
  } catch (_err) {
    installType = "";
  }
  const stored = await chrome.storage.local.get(SELF_UPDATE_KEY);
  const plan = selfUpdatePlan({
    update,
    currentVersion,
    installType,
    busy: activeOps > 0 || queuedOps > 0 || chatManager.isBusy(),
    openViews: update.version ? await openViewCount() : 0,
    tried: stored[SELF_UPDATE_KEY] || null,
    seenAt: updateSeen.at,
  });
  const why = plan.action === "wait" || plan.why === "tried" ? plan.why : "";
  if (why !== selfUpdateWhy) {
    selfUpdateWhy = why;
    broadcastState();
  }
  if (plan.action === "reload") {
    await chrome.storage.local.set({ [SELF_UPDATE_KEY]: { from: currentVersion, to: update.version, at: Date.now() } });
    chrome.runtime.reload();
  } else if (plan.action === "wait" && plan.why === "settle") {
    scheduleSelfUpdateCheck(SETTLE_MS + 500);
  }
}

chrome.runtime.onInstalled.addListener((details) => {
  chrome.alarms.create(ALARM_RECONNECT, { periodInMinutes: 0.5 });
  setupSidePanelAndMenus();
  init().then(() => announceUpdate(details)).catch(() => {});
});

// After a reload into a newer version (by itself or by Reload): one notification, when notifications are on.
async function announceUpdate(details) {
  if (!details || details.reason !== "update") return;
  const now = chrome.runtime.getManifest().version || "";
  const before = String(details.previousVersion || "");
  if (!before || before === now) return;
  const stored = await chrome.storage.local.get(SELF_UPDATE_KEY);
  if (stored[SELF_UPDATE_KEY] && stored[SELF_UPDATE_KEY].to === now) {
    await chrome.storage.local.remove(SELF_UPDATE_KEY);
  }
  if (!state.notifications || !chrome.notifications || typeof chrome.notifications.create !== "function") return;
  chrome.notifications.create({
    type: "basic",
    iconUrl: chrome.runtime.getURL("icons/icon128.png"),
    title: chrome.i18n.getMessage("notifUpdatedTitle") || "Antigravity Plus updated",
    message: chrome.i18n.getMessage("notifUpdatedText", [before, now]) || `${before} → ${now}`,
  });
}

chrome.runtime.onStartup.addListener(() => {
  chrome.alarms.create(ALARM_RECONNECT, { periodInMinutes: 0.5 });
  setupSidePanelAndMenus();
  init().catch(() => {});
});

function init() {
  if (initPromise) return initPromise;
  initPromise = (async () => {
    cdp.initDebuggerListeners();
    await loadState();
    setupSidePanelAndMenus();
    chrome.alarms.create(ALARM_RECONNECT, { periodInMinutes: 0.5 });
    updateBadge();
    hubManager.ensureConnectedAll();
    if (!hubManager.hasLocalHub()) {
      hubManager.discoverLocalHubs().catch(() => {});
    }
  })().catch((err) => {
    initPromise = null;
    throw err;
  });
  return initPromise;
}

init().catch(() => {});
