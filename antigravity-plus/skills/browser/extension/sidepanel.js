// Antigravity Plus — Side Panel Chat Controller.
// Zero innerHTML of untrusted text: all message rendering uses DOM APIs and md.js.

import {
  applyTheme,
  demoThemeOverride,
  formatClearedSummary,
  formatDuration,
  formatTime,
  formatWorkedSummary,
  isDemoMode,
  localizeStaticDom,
  msg,
} from "./i18n.js";
import { renderMarkdown } from "./md.js";
import { siteKey } from "./site.js";

const $ = (id) => document.getElementById(id);
const SITE_WORKSPACES_STORAGE_KEY = "siteWorkspaces";

const MODEL_TIERS = [
  { id: "fast", labelKey: "tierFast" },
  { id: "standard", labelKey: "tierStandard" },
  { id: "strong", labelKey: "tierStrong" },
  { id: "ultra", labelKey: "tierUltra" },
  { id: "claude", labelKey: "tierClaude" },
];

const DEMO_DATA = {
  state: {
    status: "connected",
    theme: "dark",
    tabAccess: "agent",
    allowChatTab: true,
    allowedTabs: [812],
    hubs: [
      {
        hub_id: "hub-local-1",
        name: "Workstation",
        address: "127.0.0.1:8765",
        host: "127.0.0.1",
        where: "local",
        status: "connected",
        antigravity: {
          desktop: { running: true, version: "2.35.1" },
          cli: { installed: true, version: "2.35.1" },
          default: "desktop",
        },
      },
      {
        hub_id: "hub-remote-2",
        name: "DESK-PC",
        address: "192.168.1.10:8765",
        host: "192.168.1.10",
        where: "remote",
        status: "connected",
        antigravity: {
          desktop: { running: true, version: "2.35.1" },
          cli: { installed: false, version: "" },
          default: "desktop",
        },
      },
    ],
  },
  meta: {
    sites_root: "/Users/dev/.gemini/antigravity-plus/browser-sites",
    workspaces: [
      { path: "/projects/web-app", name: "web-app", recent: true },
      { path: "/projects/api-service", name: "api-service", recent: true },
    ],
    models: [
      { id: "gemini-4-hydrogen-med", label: "Hydrogen (Medium)", tier: "standard" },
      { id: "gemini-4-neon-med", label: "Neon (Medium)", tier: "strong" },
      { id: "claude-sonnet-5-5", label: "Claude Sonnet 5.5", tier: "claude" },
    ],
    default_model: "standard",
  },
  activeUrl: "http://localhost:3000/checkout",
  threads: [
    { thread: "t-demo-1", title: "Fix overlapping header on checkout", updated: Date.now() - 120000, state: "waiting", via: "desktop", site: "localhost" },
    { thread: "t-demo-2", title: "Check console errors on /settings", updated: Date.now() - 3600000, state: "idle", via: "desktop", site: "github.com" },
    { thread: "t-demo-3", title: "Explain asyncio task groups", updated: Date.now() - 86400000, state: "idle", via: "desktop", site: "docs.python.org" },
  ],
  conversation: {
    hubId: "hub-local-1",
    thread: "t-demo-1",
    via: "desktop",
    model: "standard",
    workspace: "site",
    site: "localhost",
    state: "running",
    turnStarted: true,
    turnStartedAt: Date.now() - 12000,
    items: [
      // Turn 1: finished, collapsed ("Worked for 41s · 3 steps ›")
      {
        type: "message",
        role: "user",
        text: "Fix the overlapping header on /checkout and check for console errors.",
        context: {
          tabId: 812,
          url: "http://localhost:3000/checkout",
          title: "Checkout — Demo Shop",
          hasScreenshot: true,
          hasSelection: false,
        },
        startedAt: Date.now() - 161000,
        doneAt: Date.now() - 120000,
        time: Date.now() - 161000,
      },
      {
        type: "step",
        kind: "browse",
        activity: "page_read",
        target: "tree",
        summary: "tree",
        status: "done",
        ts: Date.now() - 155000,
        time: Date.now() - 155000,
      },
      {
        type: "step",
        kind: "edit",
        activity: "edit",
        target: "CheckoutHeader.css",
        summary: "CheckoutHeader.css",
        status: "done",
        ts: Date.now() - 140000,
        time: Date.now() - 140000,
      },
      {
        type: "step",
        kind: "command",
        activity: "command",
        target: "npm test -- checkout",
        summary: "npm test -- checkout",
        status: "done",
        ts: Date.now() - 125000,
        time: Date.now() - 125000,
      },
      {
        type: "message",
        role: "agent",
        final: true,
        text: [
          "Raised `.checkout-header` to `z-index: 30` and added `min-width: 0` on the flex title so the price badge no longer overlaps on narrow viewports.",
          "",
          "Verified with `npm test -- checkout` (12 passed) — no console errors.",
        ].join("\n"),
        time: Date.now() - 120000,
      },
      // Turn 2: finished, expanded by default in demo, includes an error step
      {
        type: "message",
        role: "user",
        text: "Click Submit and verify the checkout e2e test.",
        startedAt: Date.now() - 95000,
        doneAt: Date.now() - 71000,
        demoExpanded: true,
        time: Date.now() - 95000,
      },
      {
        type: "step",
        kind: "read",
        activity: "read",
        target: "browser.py",
        summary: "browser.py",
        status: "done",
        ts: Date.now() - 90000,
        time: Date.now() - 90000,
      },
      {
        type: "step",
        kind: "command",
        activity: "command",
        target: "npm run test:e2e -- --grep checkout",
        summary: "npm run test:e2e -- --grep checkout",
        status: "error",
        error: "TimeoutError: locator('button[type=submit]') timed out after 5000ms",
        ts: Date.now() - 82000,
        time: Date.now() - 82000,
      },
      {
        type: "step",
        kind: "browse",
        activity: "page_act",
        target: "click Submit",
        summary: "click Submit",
        status: "done",
        ts: Date.now() - 75000,
        time: Date.now() - 75000,
      },
      {
        type: "message",
        role: "agent",
        final: true,
        text: "The first e2e run timed out waiting for the button; after clicking `Submit` directly, the confirmation state rendered cleanly.",
        time: Date.now() - 71000,
      },
      // Turn 3: running turn with completed step + live status line & ticking timer
      {
        type: "message",
        role: "user",
        text: "Check if any console errors appeared after submitting.",
        startedAt: Date.now() - 12000,
        time: Date.now() - 12000,
      },
      {
        type: "step",
        kind: "browse",
        activity: "page_read",
        target: "console",
        summary: "console",
        status: "done",
        ts: Date.now() - 7000,
        time: Date.now() - 7000,
      },
    ],
  },
};

let demo = false;
let extState = { status: "disconnected", hubs: [], theme: "system" };
let selectedHubId = "";
let selectedVia = "auto";
let selectedWorkspace = "site";
let currentSiteKey = "other";
let currentTabId = null;
let currentTabAllowed = false;
let currentTabRestricted = false;
let siteWorkspaces = {};
let selectedModel = "standard";
let activeThread = null;
let currentConversation = null;
let metaByHub = new Map();
let threadsByHub = new Map();
let attachScreenshot = false;
let attachSelection = "";
let clearToastTimer = null;
let confirmHandler = null;
const expandedTurns = new Set();
const expandedErrorSteps = new Set();
let liveTimerId = null;
let liveTimerEl = null;
let liveTurnStartMs = 0;
let panelPort = null;
let panelWindowId = null;
let panelUnloading = false;
let panelReconnectTimer = null;

function connectPanelPort() {
  if (demo || panelUnloading || panelPort) return;
  if (typeof chrome === "undefined" || !chrome.runtime || typeof chrome.runtime.connect !== "function") return;
  try {
    const port = chrome.runtime.connect({ name: "agp-sidepanel" });
    panelPort = port;
    port.onDisconnect.addListener(() => {
      if (panelPort === port) panelPort = null;
      if (!panelUnloading) {
        if (panelReconnectTimer) clearTimeout(panelReconnectTimer);
        panelReconnectTimer = setTimeout(() => {
          panelReconnectTimer = null;
          connectPanelPort();
        }, 150);
      }
    });
    if (panelWindowId != null) {
      port.postMessage({
        type: "panelAttach",
        windowId: panelWindowId,
        ...(currentTabId != null ? { tabId: currentTabId } : {}),
      });
    }
  } catch (_err) {
    panelPort = null;
  }
}

function notifyPanelTab(tabId = null) {
  if (demo || panelUnloading || panelWindowId == null) return;
  if (!panelPort) connectPanelPort();
  if (!panelPort) return;
  try {
    panelPort.postMessage({
      type: "panelTab",
      windowId: panelWindowId,
      ...(tabId != null ? { tabId } : {}),
    });
  } catch (_err) {
    panelPort = null;
  }
}

function sendBg(payload) {
  if (demo) return Promise.resolve({ ok: false });
  return chrome.runtime.sendMessage(payload);
}

async function loadSiteWorkspaces() {
  if (demo || typeof chrome === "undefined" || !chrome.storage || !chrome.storage.local) return;
  try {
    const stored = await chrome.storage.local.get([SITE_WORKSPACES_STORAGE_KEY]);
    if (stored && stored[SITE_WORKSPACES_STORAGE_KEY] && typeof stored[SITE_WORKSPACES_STORAGE_KEY] === "object") {
      siteWorkspaces = { ...stored[SITE_WORKSPACES_STORAGE_KEY] };
    }
  } catch (_err) {
    // Ignore storage read errors.
  }
}

function saveSiteWorkspace(site, workspace) {
  if (!site) return;
  siteWorkspaces[site] = workspace || "site";
  if (demo || typeof chrome === "undefined" || !chrome.storage || !chrome.storage.local) return;
  chrome.storage.local.set({ [SITE_WORKSPACES_STORAGE_KEY]: siteWorkspaces }).catch(() => {});
}

function resolveWorkspaceForSite(site, workspaces) {
  const saved = site ? siteWorkspaces[site] : "";
  if (!saved || saved === "site") return "site";
  if (Array.isArray(workspaces) && workspaces.length > 0) {
    return workspaces.some((w) => w.path === saved) ? saved : "site";
  }
  return saved;
}

function renderAllowTabMenuItem() {
  const btn = $("menuAllowTab");
  if (!btn) return;
  const allTabsMode = extState && extState.tabAccess === "all";
  if (currentTabRestricted) {
    btn.disabled = true;
    btn.setAttribute("aria-checked", "false");
    btn.title = msg("menuAllowTabRestrictedHint");
    return;
  }
  if (allTabsMode) {
    btn.disabled = true;
    btn.setAttribute("aria-checked", "true");
    btn.title = msg("menuAllowTabAllHint");
    return;
  }
  btn.disabled = !demo && currentTabId == null;
  btn.setAttribute("aria-checked", currentTabAllowed ? "true" : "false");
  btn.title = "";
}

async function refreshActiveSite() {
  if (demo) {
    renderAllowTabMenuItem();
    return;
  }
  const res = await sendBg({ type: "getActiveTabContext", includeSelection: false }).catch(() => null);
  const ctx = res && res.ok && res.context ? res.context : null;
  currentTabId = ctx && ctx.tabId != null ? Number(ctx.tabId) : null;
  currentTabAllowed = Boolean(ctx && ctx.tabAllowed);
  currentTabRestricted = Boolean(ctx && ctx.restricted);
  renderAllowTabMenuItem();
  const url = ctx ? ctx.url : "";
  const nextKey = siteKey(url);
  if (nextKey !== currentSiteKey) {
    currentSiteKey = nextKey;
    const meta = metaByHub.get(selectedHubId) || {};
    selectedWorkspace = resolveWorkspaceForSite(currentSiteKey, meta.workspaces);
    renderTargetControls();
  }
}

function showClearToast(text) {
  const el = $("clearToast");
  if (!el) return;
  el.textContent = text;
  el.classList.remove("hidden");
  if (clearToastTimer) clearTimeout(clearToastTimer);
  clearToastTimer = setTimeout(() => {
    el.classList.add("hidden");
    clearToastTimer = null;
  }, 4500);
}

function openConfirmModal({ title, body, onConfirm }) {
  $("confirmTitle").textContent = title;
  $("confirmBody").textContent = body;
  confirmHandler = onConfirm || null;
  $("confirmModal").classList.remove("hidden");
}

function closeConfirmModal() {
  $("confirmModal").classList.add("hidden");
  confirmHandler = null;
}

function closeAllPopovers(exceptEl = null) {
  for (const id of ["moreMenu", "attachMenu", "targetPopover", "modelPopover"]) {
    const el = $(id);
    if (el && el !== exceptEl) el.classList.add("hidden");
  }
}

function togglePopover(el) {
  const willOpen = el.classList.contains("hidden");
  closeAllPopovers(willOpen ? el : null);
  el.classList.toggle("hidden", !willOpen);
}

function getSelectedHub() {
  const hubs = Array.isArray(extState.hubs) ? extState.hubs : [];
  if (selectedHubId) {
    const found = hubs.find((h) => h.hub_id === selectedHubId);
    if (found) return found;
  }
  const connectedLocal = hubs.find((h) => h.status === "connected" && h.where === "local");
  const connectedAny = hubs.find((h) => h.status === "connected");
  const fallback = connectedLocal || connectedAny || hubs[0] || null;
  if (fallback) selectedHubId = fallback.hub_id;
  return fallback;
}

function hubDisplayName(hub) {
  if (!hub) return msg("thisComputer");
  if (hub.where === "local") return msg("thisComputer");
  const ip = hub.host || hub.address || "";
  return ip ? `${hub.name} · ${ip}` : hub.name;
}

function resolveEngineLabel(hub, via) {
  if (via === "desktop") return msg("engineDesktop");
  if (via === "cli") return msg("engineCli");
  const ag = hub && hub.antigravity;
  if (ag && ag.default === "desktop") return msg("engineDesktop");
  if (ag && ag.default === "cli") return msg("engineCli");
  return msg("engineAuto");
}

function resolveModelLabel(modelId) {
  const tier = MODEL_TIERS.find((t) => t.id === modelId);
  if (tier) return msg(tier.labelKey);
  const meta = metaByHub.get(selectedHubId);
  if (meta && Array.isArray(meta.models)) {
    const found = meta.models.find((m) => m.id === modelId);
    if (found) return found.label || found.id;
  }
  return modelId || msg("tierStandard");
}

function renderHeaderAndBanner() {
  const hubs = Array.isArray(extState.hubs) ? extState.hubs : [];
  const anyConnected = hubs.some((h) => h.status === "connected");
  const status = anyConnected ? "connected" : (extState.status || "disconnected");

  const dot = $("headerDot");
  dot.className = `dot dot-${status}`;
  dot.title = msg(
    status === "connected"
      ? "statusConnected"
      : status === "connecting"
        ? "statusConnecting"
        : status === "unpaired"
          ? "statusUnpaired"
          : "statusDisconnected",
  );

  $("connBanner").classList.toggle("hidden", anyConnected);
  $("updateBanner").classList.toggle("hidden", !extState.updateAvailable);
  $("menuReconnect").classList.toggle("hidden", anyConnected || hubs.length === 0);
  $("menuDisconnect").classList.toggle("hidden", !anyConnected);
  const clearBtn = $("menuClearSite");
  if (clearBtn) {
    const sel = getSelectedHub();
    clearBtn.disabled = !demo && (!sel || sel.status !== "connected");
  }
  if (!demo && currentTabId != null && Array.isArray(extState.allowedTabs)) {
    currentTabAllowed = extState.allowedTabs.includes(currentTabId);
  }
  renderAllowTabMenuItem();
}

function renderTargetControls() {
  const hubs = Array.isArray(extState.hubs) ? extState.hubs : [];
  const hub = getSelectedHub();
  const meta = metaByHub.get(selectedHubId) || {};
  const ag = (meta && meta.antigravity) || (hub && hub.antigravity) || null;

  const targetDot = $("targetDot");
  targetDot.className = `chip-dot dot dot-${hub ? hub.status : "disconnected"}`;
  const engineLbl = resolveEngineLabel(hub, selectedVia);
  $("targetLabel").textContent = hub ? `${hubDisplayName(hub)} · ${engineLbl}` : msg("thisComputer");
  const wsTitle = selectedWorkspace === "site"
    ? msg("workspaceThisSite", [currentSiteKey])
    : selectedWorkspace;
  $("targetChip").title = wsTitle || "";

  // Machine picker
  const hubPicker = $("hubPicker");
  hubPicker.textContent = "";
  if (hubs.length === 0) {
    const empty = document.createElement("div");
    empty.className = "pop-opt-sub";
    empty.textContent = msg("hubBannerDisconnected");
    hubPicker.appendChild(empty);
  } else {
    for (const h of hubs) {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = `pop-opt${h.hub_id === selectedHubId ? " active" : ""}`;
      const left = document.createElement("span");
      left.textContent = hubDisplayName(h);
      const right = document.createElement("span");
      right.className = `dot dot-${h.status}`;
      btn.appendChild(left);
      btn.appendChild(right);
      btn.addEventListener("click", () => {
        selectedHubId = h.hub_id;
        activeThread = null;
        currentConversation = null;
        if (!demo && h.status === "connected") {
          sendBg({ type: "chatMeta", hubId: selectedHubId }).catch(() => {});
          sendBg({ type: "chatThreads", hubId: selectedHubId }).catch(() => {});
        }
        renderAll();
      });
      hubPicker.appendChild(btn);
    }
  }

  // Engine picker
  const enginePicker = $("enginePicker");
  enginePicker.textContent = "";
  const engines = [
    { id: "auto", label: msg("engineAuto"), enabled: true },
    { id: "desktop", label: msg("engineDesktop"), enabled: !ag || Boolean(ag.desktop && ag.desktop.running) },
    { id: "cli", label: msg("engineCli"), enabled: !ag || Boolean(ag.cli && ag.cli.installed) },
  ];
  for (const eng of engines) {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = `seg-btn${selectedVia === eng.id ? " active" : ""}`;
    btn.textContent = eng.label;
    btn.disabled = !eng.enabled;
    btn.addEventListener("click", () => {
      selectedVia = eng.id;
      renderTargetControls();
    });
    enginePicker.appendChild(btn);
  }

  // Workspace select: first & default option is "This site · <site key>",
  // followed by Antigravity's recent projects under a "Projects" optgroup.
  const wsSelect = $("workspaceSelect");
  wsSelect.textContent = "";
  const workspaces = Array.isArray(meta.workspaces) ? meta.workspaces : [];

  if (!selectedWorkspace) {
    selectedWorkspace = resolveWorkspaceForSite(currentSiteKey, workspaces);
  } else if (
    selectedWorkspace !== "site" &&
    workspaces.length > 0 &&
    !workspaces.some((w) => w.path === selectedWorkspace)
  ) {
    selectedWorkspace = "site";
  }

  const siteOpt = document.createElement("option");
  siteOpt.value = "site";
  siteOpt.textContent = msg("workspaceThisSite", [currentSiteKey]);
  if (selectedWorkspace === "site") siteOpt.selected = true;
  wsSelect.appendChild(siteOpt);

  if (workspaces.length > 0) {
    const group = document.createElement("optgroup");
    group.label = msg("workspaceProjectsGroup");
    for (const ws of workspaces) {
      const opt = document.createElement("option");
      opt.value = ws.path;
      opt.textContent = ws.name ? `${ws.name} (${ws.path})` : ws.path;
      if (ws.path === selectedWorkspace) opt.selected = true;
      group.appendChild(opt);
    }
    wsSelect.appendChild(group);
  }
  wsSelect.value = selectedWorkspace;
}

function renderModelControls() {
  $("modelLabel").textContent = resolveModelLabel(selectedModel);
  const tierPicker = $("tierPicker");
  tierPicker.textContent = "";
  for (const t of MODEL_TIERS) {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = `pop-opt${selectedModel === t.id ? " active" : ""}`;
    btn.textContent = msg(t.labelKey);
    btn.addEventListener("click", () => {
      selectedModel = t.id;
      renderModelControls();
      closeAllPopovers();
    });
    tierPicker.appendChild(btn);
  }

  const meta = metaByHub.get(selectedHubId);
  const liveModels = meta && Array.isArray(meta.models) ? meta.models : [];
  const liveSection = $("liveModelsSection");
  const livePicker = $("liveModelPicker");
  livePicker.textContent = "";
  liveSection.classList.toggle("hidden", liveModels.length === 0);

  for (const m of liveModels) {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = `pop-opt${selectedModel === m.id ? " active" : ""}`;
    const nameEl = document.createElement("span");
    nameEl.textContent = m.label || m.id;
    const tierEl = document.createElement("span");
    tierEl.className = "pop-opt-sub";
    tierEl.textContent = m.tier || "";
    btn.appendChild(nameEl);
    btn.appendChild(tierEl);
    btn.addEventListener("click", () => {
      selectedModel = m.id;
      renderModelControls();
      closeAllPopovers();
    });
    livePicker.appendChild(btn);
  }
}

function renderAttachments() {
  const strip = $("attachStrip");
  strip.textContent = "";
  const hasAny = attachScreenshot || Boolean(attachSelection);
  strip.classList.toggle("hidden", !hasAny);
  if (!hasAny) return;

  if (attachScreenshot) {
    strip.appendChild(makeAttachPill(msg("attachedScreenshot"), () => {
      attachScreenshot = false;
      renderAttachments();
    }));
  }
  if (attachSelection) {
    const preview = attachSelection.length > 36 ? `${attachSelection.slice(0, 36)}…` : attachSelection;
    strip.appendChild(makeAttachPill(`${msg("attachedSelection")}: "${preview}"`, () => {
      attachSelection = "";
      renderAttachments();
    }));
  }
}

function makeAttachPill(label, onRemove) {
  const pill = document.createElement("span");
  pill.className = "attach-pill";
  const txt = document.createElement("span");
  txt.className = "attach-pill-text";
  txt.textContent = label;
  const x = document.createElement("button");
  x.type = "button";
  x.className = "attach-pill-x";
  x.textContent = "×";
  x.addEventListener("click", onRemove);
  pill.appendChild(txt);
  pill.appendChild(x);
  return pill;
}

const SVG_NS = "http://www.w3.org/2000/svg";

function makeSvgIcon(activity) {
  const svg = document.createElementNS(SVG_NS, "svg");
  svg.setAttribute("viewBox", "0 0 16 16");
  svg.setAttribute("class", "step-icon");
  svg.setAttribute("aria-hidden", "true");

  const add = (tag, attrs) => {
    const el = document.createElementNS(SVG_NS, tag);
    for (const [k, v] of Object.entries(attrs)) {
      el.setAttribute(k, v);
    }
    svg.appendChild(el);
  };

  if (activity === "read") {
    add("path", { d: "M4 2.5h5.5L13 6v7.5H4z" });
    add("path", { d: "M9.5 2.5V6H13" });
  } else if (activity === "edit") {
    add("path", { d: "M11.2 2.8l2 2L6 12H4v-2z" });
  } else if (activity === "command") {
    add("path", { d: "M3.5 5l3 3-3 3" });
    add("path", { d: "M8 11h4.5" });
  } else if (activity === "search") {
    add("circle", { cx: "7", cy: "7", r: "4" });
    add("path", { d: "M10.2 10.2L13.5 13.5" });
  } else if (activity === "web") {
    add("circle", { cx: "8", cy: "8", r: "5.5" });
    add("path", { d: "M2.5 8h11" });
    add("path", { d: "M8 2.5c1.8 1.8 1.8 9.2 0 11" });
    add("path", { d: "M8 2.5c-1.8 1.8-1.8 9.2 0 11" });
  } else if (activity === "page_read") {
    add("path", { d: "M1.8 8s2.4-4 6.2-4 6.2 4 6.2 4-2.4 4-6.2 4-6.2-4-6.2-4z" });
    add("circle", { cx: "8", cy: "8", r: "1.6" });
  } else if (activity === "page_act") {
    add("path", { d: "M4 2.5l8 5.2-3.6.7-1.7 3.4z" });
  } else {
    add("circle", { cx: "8", cy: "8", r: "2.5" });
  }
  return svg;
}

function resolveStepActivity(item) {
  if (item.activity) return String(item.activity);
  const k = String(item.kind || "other");
  if (k === "read" || k === "edit" || k === "command" || k === "search") return k;
  if (k === "browse") return "page_read";
  return "other";
}

function formatStepText(item) {
  const act = resolveStepActivity(item);
  const target = String(item.target || "").trim();
  const summary = String(item.summary || "").trim();

  if (act === "read") {
    const file = target || (summary && summary !== "read file" ? summary : "");
    return { label: file ? msg("stepReadFile", [file]) : msg("stepReadGeneric"), code: "" };
  }
  if (act === "edit") {
    const file = target || (summary && summary !== "edit file" ? summary : "");
    return { label: file ? msg("stepEditFile", [file]) : msg("stepEditGeneric"), code: "" };
  }
  if (act === "page_read") {
    return { label: msg("stepViewedPage"), code: "" };
  }
  if (act === "page_act") {
    const t = target || summary;
    const clickMatch = t.match(/^click\s+(.+)$/i);
    if (clickMatch) {
      return { label: msg("stepClicked", [clickMatch[1].trim()]), code: "" };
    }
    const openMatch = t.match(/^open\s+(.+)$/i);
    if (openMatch) {
      return { label: msg("stepOpened", [openMatch[1].trim()]), code: "" };
    }
    return { label: msg("stepActedPage"), code: "" };
  }
  if (act === "command") {
    const cmd = target || (summary && summary !== "run command" ? summary : "");
    return { label: msg("stepRanCommand"), code: cmd };
  }
  if (act === "search") {
    const q = target || (summary && summary !== "search" ? summary : "");
    return { label: q ? msg("stepSearchedQuery", [q]) : msg("stepSearched"), code: "" };
  }
  if (act === "web") {
    const q = target || (summary && summary !== "search" ? summary : "");
    return { label: q ? msg("stepSearchedWebQuery", [q]) : msg("stepSearchedWeb"), code: "" };
  }
  return { label: summary || msg("stepOther"), code: "" };
}

function formatLiveStatusVerb(conv, runningStep, isApprovalWaiting) {
  if (isApprovalWaiting) return msg("statusApproval");
  if (!runningStep) {
    if (conv && conv.turnStarted === false) return msg("statusStarting");
    return msg("statusThinking");
  }
  const act = resolveStepActivity(runningStep);
  const target = String(runningStep.target || "").trim();
  if (act === "page_read") return msg("statusPageRead");
  if (act === "page_act") return msg("statusPageAct");
  if (act === "read") return target ? msg("statusReadFile", [target]) : msg("statusReadGeneric");
  if (act === "edit") return target ? msg("statusEditFile", [target]) : msg("statusEditGeneric");
  if (act === "command") return msg("statusCommand");
  if (act === "search") return msg("statusSearch");
  if (act === "web") return msg("statusWeb");
  if (act === "approval") return msg("statusApproval");
  if (act === "thinking") return msg("statusThinking");
  return msg("statusWorking");
}

function renderStepItem(item, stepKey) {
  const wrap = document.createElement("div");
  wrap.className = "step-wrap";

  const act = resolveStepActivity(item);
  const isErr = item.status === "error" || item.status === "failed";
  const { label, code } = formatStepText(item);

  const line = document.createElement("div");
  line.className = `step-line${isErr ? " step-clickable" : ""}`;
  line.appendChild(makeSvgIcon(act));

  const labelEl = document.createElement("span");
  labelEl.className = "step-label";
  labelEl.textContent = label;
  labelEl.title = code ? `${label} ${code}` : label;
  line.appendChild(labelEl);

  if (code) {
    const chip = document.createElement("code");
    chip.className = "step-code-chip";
    chip.textContent = code;
    chip.title = code;
    line.appendChild(chip);
  }

  let errDetail = null;
  if (isErr) {
    const dot = document.createElement("span");
    dot.className = "step-err-dot";
    line.appendChild(dot);

    const reason = String(item.error || item.summary || "").trim();
    if (reason) {
      errDetail = document.createElement("div");
      errDetail.className = `step-err-detail${expandedErrorSteps.has(stepKey) ? "" : " hidden"}`;
      errDetail.textContent = reason;
      line.addEventListener("click", () => {
        const open = errDetail.classList.toggle("hidden");
        if (open) {
          expandedErrorSteps.delete(stepKey);
        } else {
          expandedErrorSteps.add(stepKey);
        }
      });
    }
  }

  wrap.appendChild(line);
  if (errDetail) wrap.appendChild(errDetail);
  return wrap;
}

function partitionTurns(items) {
  const turns = [];
  let cur = null;
  for (let i = 0; i < items.length; i += 1) {
    const item = items[i];
    if (item.type === "message" && item.role === "user") {
      cur = {
        id: `turn-${i}-${item.time || 0}`,
        user: item,
        steps: [],
        bodyItems: [],
        startedAt: Number(item.startedAt || item.time || 0),
        doneAt: Number(item.doneAt || 0),
        demoExpanded: Boolean(item.demoExpanded),
      };
      turns.push(cur);
      continue;
    }
    if (!cur) {
      cur = {
        id: `turn-init-${i}`,
        user: null,
        steps: [],
        bodyItems: [],
        startedAt: Number(item.ts || item.time || 0),
        doneAt: 0,
        demoExpanded: false,
      };
      turns.push(cur);
    }
    if (item.type === "step") {
      cur.steps.push(item);
    } else {
      cur.bodyItems.push(item);
    }
  }
  return turns;
}

function computeTurnDurationSec(turn) {
  let start = turn.startedAt || 0;
  let end = turn.doneAt || 0;
  if (!start && turn.steps.length > 0) {
    start = Number(turn.steps[0].ts || turn.steps[0].time || 0);
  }
  if (!end) {
    const lastBody = turn.bodyItems[turn.bodyItems.length - 1];
    const lastStep = turn.steps[turn.steps.length - 1];
    end = Number((lastBody && lastBody.time) || (lastStep && (lastStep.ts || lastStep.time)) || 0);
  }
  if (start > 0 && end >= start) {
    return Math.max(1, Math.round((end - start) / 1000));
  }
  return null;
}

function stopLiveTimer() {
  if (liveTimerId !== null) {
    clearInterval(liveTimerId);
    liveTimerId = null;
  }
  liveTimerEl = null;
  liveTurnStartMs = 0;
}

function startLiveTimer(timerEl, startMs) {
  stopLiveTimer();
  liveTimerEl = timerEl;
  liveTurnStartMs = startMs || Date.now();
  const tick = () => {
    if (!liveTimerEl || !liveTimerEl.isConnected) {
      stopLiveTimer();
      return;
    }
    const elapsedSec = Math.max(0, Math.floor((Date.now() - liveTurnStartMs) / 1000));
    liveTimerEl.textContent = formatDuration(elapsedSec);
  };
  tick();
  liveTimerId = setInterval(tick, 1000);
}

// The status line lives outside #messagesList, which is rebuilt on every chat event: a new element would restart
// the shimmer each time (the stutter seen live). Here only its text changes; the timer restarts only for a new turn.
function showLiveStatus(verb, knownStartMs) {
  const text = $("liveStatusText");
  if (text.textContent !== verb) text.textContent = verb;
  $("liveStatus").classList.remove("hidden");
  const start = knownStartMs || (liveTimerId !== null ? liveTurnStartMs : Date.now());
  if (liveTimerId === null || liveTurnStartMs !== start) startLiveTimer($("liveStatusTimer"), start);
}

function hideLiveStatus() {
  stopLiveTimer();
  $("liveStatus").classList.add("hidden");
}

function renderUserRow(item) {
  const row = document.createElement("div");
  row.className = "msg-user-row";

  const bubble = document.createElement("div");
  bubble.className = "msg-user-bubble";
  bubble.textContent = item.text || "";
  row.appendChild(bubble);

  if (item.context && (item.context.hasScreenshot || item.context.hasSelection)) {
    const badges = document.createElement("div");
    badges.className = "msg-user-badges";
    if (item.context.hasScreenshot) {
      const b = document.createElement("span");
      b.className = "ctx-badge";
      b.textContent = msg("attachedScreenshot");
      badges.appendChild(b);
    }
    if (item.context.hasSelection) {
      const b = document.createElement("span");
      b.className = "ctx-badge";
      b.textContent = msg("attachedSelection");
      badges.appendChild(b);
    }
    row.appendChild(badges);
  }
  return row;
}

function renderBodyItem(item) {
  if (item.type === "message") {
    const row = document.createElement("div");
    row.className = "msg-agent-row";
    const body = document.createElement("div");
    body.className = "md-body";
    body.appendChild(renderMarkdown(item.text || "", {
      copyLabel: msg("copyButton"),
      copiedLabel: msg("copiedButton"),
    }));
    row.appendChild(body);
    return row;
  }

  if (item.type === "question") {
    const card = document.createElement("div");
    card.className = "event-card card-question";
    const head = document.createElement("div");
    head.className = "event-card-head";
    head.textContent = msg("questionCardTitle");
    const body = document.createElement("div");
    body.className = "event-card-body md-body";
    body.appendChild(renderMarkdown(item.text || "", {
      copyLabel: msg("copyButton"),
      copiedLabel: msg("copiedButton"),
    }));
    card.appendChild(head);
    card.appendChild(body);
    return card;
  }

  if (item.type === "approval") {
    const card = document.createElement("div");
    card.className = "event-card card-approval";
    const head = document.createElement("div");
    head.className = "event-card-head";
    head.textContent = msg("waitingApprovalTitle");
    const body = document.createElement("div");
    body.className = "event-card-body md-body";
    body.appendChild(renderMarkdown(item.text || "", {
      copyLabel: msg("copyButton"),
      copiedLabel: msg("copiedButton"),
    }));
    card.appendChild(head);
    card.appendChild(body);
    return card;
  }

  if (item.type === "error") {
    const box = document.createElement("div");
    box.className = "error-banner";
    box.textContent = item.message || "Error";
    return box;
  }
  return null;
}

function renderMessages() {
  let liveShown = false;
  const list = $("messagesList");
  const empty = $("emptyState");
  const items = currentConversation && Array.isArray(currentConversation.items)
    ? currentConversation.items
    : [];

  if (items.length === 0) {
    empty.classList.remove("hidden");
    list.classList.add("hidden");
    list.textContent = "";
    hideLiveStatus();
    updateSendButton();
    return;
  }

  empty.classList.add("hidden");
  list.classList.remove("hidden");
  list.textContent = "";

  const isConvRunning = Boolean(currentConversation && currentConversation.state === "running");
  const isConvWaiting = Boolean(currentConversation && currentConversation.state === "waiting");
  const turns = partitionTurns(items);

  for (let tIdx = 0; tIdx < turns.length; tIdx += 1) {
    const turn = turns[tIdx];
    const isLastTurn = tIdx === turns.length - 1;
    const isTurnRunning = isLastTurn && isConvRunning;

    if (turn.user) {
      list.appendChild(renderUserRow(turn.user));
    }

    if (isTurnRunning) {
      const completedSteps = turn.steps.filter((s) => s.status !== "running");
      if (completedSteps.length > 0) {
        const work = document.createElement("div");
        work.className = "turn-work";
        const stepsWrap = document.createElement("div");
        stepsWrap.className = "turn-steps";
        completedSteps.forEach((st, sIdx) => {
          stepsWrap.appendChild(renderStepItem(st, `${turn.id}-s-${sIdx}`));
        });
        work.appendChild(stepsWrap);
        list.appendChild(work);
      }
    } else if (turn.steps.length > 0) {
      const work = document.createElement("div");
      work.className = "turn-work";

      if (turn.demoExpanded && !expandedTurns.has(turn.id)) {
        expandedTurns.add(turn.id);
        turn.demoExpanded = false;
      }
      const isExpanded = expandedTurns.has(turn.id);

      const durSec = computeTurnDurationSec(turn);
      const summaryBtn = document.createElement("button");
      summaryBtn.type = "button";
      summaryBtn.className = `turn-summary-btn${isExpanded ? " expanded" : ""}`;
      summaryBtn.setAttribute("aria-expanded", String(isExpanded));

      const summaryTxt = document.createElement("span");
      summaryTxt.textContent = formatWorkedSummary(durSec, turn.steps.length);
      const chev = document.createElement("span");
      chev.className = "turn-summary-chevron";
      chev.textContent = "›";
      summaryBtn.appendChild(summaryTxt);
      summaryBtn.appendChild(chev);

      const stepsWrap = document.createElement("div");
      stepsWrap.className = `turn-steps${isExpanded ? "" : " collapsed"}`;
      turn.steps.forEach((st, sIdx) => {
        stepsWrap.appendChild(renderStepItem(st, `${turn.id}-s-${sIdx}`));
      });

      summaryBtn.addEventListener("click", () => {
        const nowCollapsed = stepsWrap.classList.toggle("collapsed");
        summaryBtn.classList.toggle("expanded", !nowCollapsed);
        summaryBtn.setAttribute("aria-expanded", String(!nowCollapsed));
        if (nowCollapsed) {
          expandedTurns.delete(turn.id);
        } else {
          expandedTurns.add(turn.id);
        }
      });

      work.appendChild(summaryBtn);
      work.appendChild(stepsWrap);
      list.appendChild(work);
    }

    for (const bodyItem of turn.bodyItems) {
      const node = renderBodyItem(bodyItem);
      if (node) list.appendChild(node);
    }

    if (isLastTurn) {
      const lastBody = turn.bodyItems[turn.bodyItems.length - 1];
      const isApprovalWaiting = isConvWaiting && lastBody && lastBody.type === "approval";
      if (isTurnRunning || isApprovalWaiting) {
        const runningStep = [...turn.steps].reverse().find((s) => s.status === "running") || null;
        const verb = formatLiveStatusVerb(currentConversation, runningStep, isApprovalWaiting);
        const startMs = Number((currentConversation && currentConversation.turnStartedAt) || turn.startedAt || 0);
        showLiveStatus(verb, startMs);
        liveShown = true;
      }
    }
  }

  if (!liveShown) hideLiveStatus();
  updateSendButton();
  const scroll = $("chatScroll");
  scroll.scrollTop = scroll.scrollHeight;
}

function renderHistoryList() {
  const container = $("historyList");
  container.textContent = "";
  const threads = threadsByHub.get(selectedHubId) || [];
  if (threads.length === 0) {
    const empty = document.createElement("div");
    empty.className = "pop-opt-sub";
    empty.style.padding = "14px";
    empty.textContent = msg("noThreads");
    container.appendChild(empty);
    return;
  }
  for (const t of threads) {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "history-item";
    const title = document.createElement("div");
    title.className = "history-item-title";
    title.textContent = t.title || t.thread;
    const meta = document.createElement("div");
    meta.className = "history-item-meta";
    const left = document.createElement("div");
    left.className = "history-item-meta-left";
    if (t.site) {
      const siteEl = document.createElement("span");
      siteEl.className = "history-item-site";
      siteEl.textContent = t.site;
      siteEl.title = t.site;
      left.appendChild(siteEl);
      if (t.via) {
        const sep = document.createElement("span");
        sep.className = "history-item-sep";
        sep.textContent = "·";
        left.appendChild(sep);
      }
    }
    if (t.via) {
      const via = document.createElement("span");
      via.textContent = t.via;
      left.appendChild(via);
    }
    const time = document.createElement("span");
    time.textContent = t.updated ? formatTime(t.updated) : "";
    meta.appendChild(left);
    meta.appendChild(time);
    btn.appendChild(title);
    btn.appendChild(meta);
    btn.addEventListener("click", () => {
      activeThread = t.thread;
      $("historyDrawer").classList.add("hidden");
      if (!demo) {
        sendBg({ type: "chatHistory", hubId: selectedHubId, thread: activeThread }).catch(() => {});
      }
    });
    container.appendChild(btn);
  }
}

function updateSendButton() {
  const running = Boolean(currentConversation && currentConversation.state === "running");
  const btn = $("sendBtn");
  btn.classList.toggle("running", running);
  const tip = msg(running ? "stopTooltip" : "sendTooltip");
  btn.title = tip;
  btn.setAttribute("aria-label", tip);
  $("sendIcon").classList.toggle("hidden", running);
  $("stopIcon").classList.toggle("hidden", !running);
  const hasText = Boolean($("composerInput").value.trim());
  btn.disabled = !running && !hasText;
}

function autoResizeInput() {
  const ta = $("composerInput");
  ta.style.height = "auto";
  ta.style.height = `${Math.min(140, ta.scrollHeight)}px`;
  updateSendButton();
}

async function handleSend() {
  const running = Boolean(currentConversation && currentConversation.state === "running");
  if (running) {
    if (!demo && activeThread) {
      await sendBg({ type: "chatCancel", hubId: selectedHubId, thread: activeThread });
    }
    return;
  }

  const text = $("composerInput").value.trim();
  if (!text) return;

  if (demo) {
    if (!currentConversation) {
      currentConversation = { hubId: selectedHubId, thread: "t-demo-new", state: "idle", items: [] };
    }
    currentConversation.items.push({
      type: "message",
      role: "user",
      text,
      context: { hasScreenshot: attachScreenshot, hasSelection: Boolean(attachSelection) },
      time: Date.now(),
    });
    $("composerInput").value = "";
    attachScreenshot = false;
    attachSelection = "";
    autoResizeInput();
    renderAttachments();
    renderMessages();
    return;
  }

  const hub = getSelectedHub();
  if (!hub || hub.status !== "connected") {
    return;
  }

  let context = null;
  const tabRes = await sendBg({ type: "getActiveTabContext", includeSelection: false }).catch(() => null);
  if (tabRes && tabRes.ok && tabRes.context) {
    context = { ...tabRes.context };
    if (attachSelection) context.selection = attachSelection;
    if (attachScreenshot) context.screenshot = true;
  }

  $("composerInput").value = "";
  attachScreenshot = false;
  attachSelection = "";
  autoResizeInput();
  renderAttachments();

  await sendBg({
    type: "chatSend",
    hubId: hub.hub_id,
    thread: activeThread,
    text,
    workspace: selectedWorkspace || "site",
    model: selectedModel,
    via: selectedVia,
    context,
  });
}

function renderAll() {
  renderHeaderAndBanner();
  renderTargetControls();
  renderModelControls();
  renderAttachments();
  renderMessages();
  renderHistoryList();
}

// Event listeners
document.addEventListener("click", (e) => {
  if (!e.target.closest(".menu-anchor")) {
    closeAllPopovers();
  }
});

$("moreBtn").addEventListener("click", (e) => {
  e.stopPropagation();
  if (!demo) refreshActiveSite().catch(() => {});
  togglePopover($("moreMenu"));
});

$("attachBtn").addEventListener("click", (e) => {
  e.stopPropagation();
  togglePopover($("attachMenu"));
});

$("targetChip").addEventListener("click", (e) => {
  e.stopPropagation();
  if (!demo) refreshActiveSite().catch(() => {});
  togglePopover($("targetPopover"));
});

$("modelChip").addEventListener("click", (e) => {
  e.stopPropagation();
  togglePopover($("modelPopover"));
});

$("historyBtn").addEventListener("click", () => {
  closeAllPopovers();
  const drawer = $("historyDrawer");
  const open = drawer.classList.contains("hidden");
  drawer.classList.toggle("hidden", !open);
  if (open && !demo && selectedHubId) {
    sendBg({ type: "chatThreads", hubId: selectedHubId }).catch(() => {});
  }
  renderHistoryList();
});

$("closeHistoryBtn").addEventListener("click", () => {
  $("historyDrawer").classList.add("hidden");
});

$("newChatBtn").addEventListener("click", () => {
  activeThread = null;
  currentConversation = null;
  $("historyDrawer").classList.add("hidden");
  renderMessages();
  $("composerInput").focus();
});

$("menuAllowTab").addEventListener("click", async (e) => {
  e.stopPropagation();
  if (currentTabRestricted || (extState && extState.tabAccess === "all")) return;
  if (demo) {
    currentTabAllowed = !currentTabAllowed;
    renderAllowTabMenuItem();
    return;
  }
  if (currentTabId == null) {
    await refreshActiveSite().catch(() => {});
  }
  if (currentTabId == null || currentTabRestricted) return;
  const next = !currentTabAllowed;
  const res = await sendBg({ type: "setTabAllowed", tabId: currentTabId, allowed: next }).catch(() => null);
  if (res && res.ok) {
    currentTabAllowed = Boolean(res.allowed);
    if (res.state) extState = res.state;
    renderAllowTabMenuItem();
  }
});

$("menuSettings").addEventListener("click", () => {
  closeAllPopovers();
  if (!demo) sendBg({ type: "openOptions" }).catch(() => {});
});

$("menuClearSite").addEventListener("click", async () => {
  closeAllPopovers();
  if (!demo) {
    await refreshActiveSite().catch(() => {});
  }
  const site = currentSiteKey || "other";
  openConfirmModal({
    title: msg("clearSiteConfirmTitle", [site]),
    body: msg("clearSiteConfirmBody", [site]),
    onConfirm: async () => {
      if (demo) {
        const list = threadsByHub.get(selectedHubId) || [];
        const removed = list.filter((t) => t.site === site).length;
        threadsByHub.set(selectedHubId, list.filter((t) => t.site !== site));
        if (currentConversation && currentConversation.site === site) {
          activeThread = null;
          currentConversation = null;
        }
        renderAll();
        showClearToast(formatClearedSummary({
          conversations_deleted: Math.max(1, removed),
          bytes_freed: 1258291,
        }));
        return;
      }
      const hub = getSelectedHub();
      if (!hub || hub.status !== "connected") return;
      await sendBg({ type: "chatClearSite", hubId: hub.hub_id, site }).catch(() => {});
    },
  });
});

$("confirmCancelBtn").addEventListener("click", () => {
  closeConfirmModal();
});

$("confirmOkBtn").addEventListener("click", () => {
  const fn = confirmHandler;
  closeConfirmModal();
  if (typeof fn === "function") {
    Promise.resolve(fn()).catch(() => {});
  }
});

$("confirmModal").addEventListener("click", (e) => {
  if (e.target === $("confirmModal")) {
    closeConfirmModal();
  }
});

$("menuReconnect").addEventListener("click", () => {
  closeAllPopovers();
  if (!demo) sendBg({ type: "reconnect" }).catch(() => {});
});

$("menuDisconnect").addEventListener("click", () => {
  closeAllPopovers();
  if (!demo) sendBg({ type: "disconnect" }).catch(() => {});
});

$("bannerFindBtn").addEventListener("click", async () => {
  const btn = $("bannerFindBtn");
  btn.disabled = true;
  btn.textContent = msg("findingStatus");
  try {
    if (!demo) {
      const res = await sendBg({ type: "findHubs" });
      if (res && res.state) {
        extState = res.state;
        renderAll();
      }
    }
  } finally {
    btn.disabled = false;
    btn.textContent = msg("findButton");
  }
});

$("bannerPairBtn").addEventListener("click", () => {
  if (!demo) sendBg({ type: "openOptions", section: "connections" }).catch(() => {});
});

$("reloadExtBtn").addEventListener("click", () => {
  if (!demo && typeof chrome !== "undefined" && chrome.runtime && typeof chrome.runtime.reload === "function") {
    chrome.runtime.reload();
  }
});

$("attachShotBtn").addEventListener("click", () => {
  attachScreenshot = true;
  closeAllPopovers();
  renderAttachments();
});

$("attachSelBtn").addEventListener("click", async () => {
  closeAllPopovers();
  if (demo) {
    attachSelection = "Selected snippet from the page";
    renderAttachments();
    return;
  }
  const res = await sendBg({ type: "getActiveTabContext", includeSelection: true }).catch(() => null);
  if (res && res.ok && res.context && res.context.selection) {
    attachSelection = res.context.selection;
    renderAttachments();
  }
});

$("workspaceSelect").addEventListener("change", (e) => {
  selectedWorkspace = e.target.value || "site";
  saveSiteWorkspace(currentSiteKey, selectedWorkspace);
  renderTargetControls();
});

$("composerInput").addEventListener("input", autoResizeInput);
$("composerInput").addEventListener("keydown", (e) => {
  if (e.key === "Enter" && !e.shiftKey) {
    e.preventDefault();
    handleSend().catch(() => {});
  }
});

$("sendBtn").addEventListener("click", () => {
  handleSend().catch(() => {});
});

for (const chip of document.querySelectorAll(".suggestion-chip")) {
  chip.addEventListener("click", () => {
    $("composerInput").value = chip.textContent.trim();
    autoResizeInput();
    handleSend().catch(() => {});
  });
}

async function init() {
  demo = isDemoMode();
  localizeStaticDom();

  if (demo) {
    const themeOverride = demoThemeOverride();
    applyTheme(themeOverride || DEMO_DATA.state.theme);
    const params = new URLSearchParams(window.location.search || "");
    const demoW = Number(params.get("w") || 0);
    if (demoW >= 280 && demoW <= 1200) {
      document.documentElement.style.width = `${demoW}px`;
      document.body.style.width = `${demoW}px`;
    }
    extState = DEMO_DATA.state;
    selectedHubId = DEMO_DATA.state.hubs[0].hub_id;
    currentSiteKey = siteKey(DEMO_DATA.activeUrl);
    currentTabId = 812;
    currentTabAllowed = true;
    currentTabRestricted = false;
    selectedWorkspace = "site";
    metaByHub.set(selectedHubId, DEMO_DATA.meta);
    threadsByHub.set(selectedHubId, DEMO_DATA.threads);
    if (params.get("empty") !== "1") {
      activeThread = DEMO_DATA.conversation.thread;
      currentConversation = DEMO_DATA.conversation;
    }
    renderAll();
    if (params.get("target") === "1") {
      $("targetPopover").classList.remove("hidden");
    } else if (params.get("menu") === "1") {
      $("moreMenu").classList.remove("hidden");
    } else if (params.get("history") === "1") {
      $("historyDrawer").classList.remove("hidden");
    } else if (params.get("confirm") === "1") {
      openConfirmModal({
        title: msg("clearSiteConfirmTitle", [currentSiteKey]),
        body: msg("clearSiteConfirmBody", [currentSiteKey]),
      });
    }
    return;
  }

  chrome.runtime.onMessage.addListener((m) => {
    if (!m || typeof m !== "object") return;
    if (m.type === "stateUpdate" && m.state) {
      const prevConnected = Boolean(getSelectedHub() && getSelectedHub().status === "connected");
      extState = m.state;
      applyTheme(extState.theme);
      const hub = getSelectedHub();
      if (hub && hub.status === "connected" && !prevConnected) {
        sendBg({ type: "chatMeta", hubId: hub.hub_id }).catch(() => {});
        sendBg({ type: "chatThreads", hubId: hub.hub_id }).catch(() => {});
      }
      renderAll();
      return;
    }
    if (m.type === "attachSelection" && m.selection) {
      attachSelection = String(m.selection);
      renderAttachments();
      $("composerInput").focus();
      return;
    }
    if (m.type === "chatUpdate") {
      if (m.kind === "meta" && m.meta) {
        metaByHub.set(m.hubId, m.meta);
        if (m.hubId === selectedHubId) {
          selectedWorkspace = resolveWorkspaceForSite(currentSiteKey, m.meta.workspaces);
        }
        if (m.meta.default_model && !selectedModel) {
          selectedModel = m.meta.default_model;
        }
        renderTargetControls();
        renderModelControls();
      } else if (m.kind === "threads" && Array.isArray(m.threads)) {
        threadsByHub.set(m.hubId, m.threads);
        renderHistoryList();
      } else if (m.kind === "cleared" && m.hubId === selectedHubId) {
        if (
          currentConversation &&
          (m.site === "*" || !m.site || currentConversation.site === m.site)
        ) {
          activeThread = null;
          currentConversation = null;
          renderMessages();
        }
        showClearToast(formatClearedSummary(m));
      } else if (m.kind === "conversation" && m.conversation) {
        if (m.hubId === selectedHubId && (!activeThread || activeThread === m.thread || m.conversation.thread === activeThread)) {
          activeThread = m.conversation.thread;
          currentConversation = m.conversation;
          renderMessages();
        }
      } else if (m.kind === "error" && m.hubId === selectedHubId) {
        if (!currentConversation) {
          currentConversation = { hubId: selectedHubId, thread: null, state: "error", items: [] };
        }
        currentConversation.items.push({ type: "error", message: m.message || "Chat error", time: Date.now() });
        currentConversation.state = "error";
        renderMessages();
      }
    }
  });

  const closePanelPort = () => {
    panelUnloading = true;
    if (panelReconnectTimer) {
      clearTimeout(panelReconnectTimer);
      panelReconnectTimer = null;
    }
    if (panelPort) {
      try {
        panelPort.disconnect();
      } catch (_err) {
        // Ignore disconnect errors during unload.
      }
      panelPort = null;
    }
  };
  window.addEventListener("pagehide", closePanelPort);
  window.addEventListener("beforeunload", closePanelPort);

  if (typeof chrome !== "undefined" && chrome.windows && typeof chrome.windows.getCurrent === "function") {
    try {
      const win = await chrome.windows.getCurrent();
      if (win && win.id != null) panelWindowId = win.id;
    } catch (_err) {
      // Ignore window lookup errors.
    }
  }
  connectPanelPort();

  await loadSiteWorkspaces();
  await refreshActiveSite();

  if (typeof chrome !== "undefined" && chrome.tabs) {
    chrome.tabs.onActivated.addListener((activeInfo) => {
      if (activeInfo && panelWindowId != null && activeInfo.windowId === panelWindowId) {
        notifyPanelTab(activeInfo.tabId);
      }
      refreshActiveSite().catch(() => {});
    });
    chrome.tabs.onUpdated.addListener((_tabId, changeInfo, tab) => {
      if (tab && tab.active && changeInfo.url) {
        refreshActiveSite().catch(() => {});
      }
    });
  }
  if (typeof chrome !== "undefined" && chrome.windows && chrome.windows.onFocusChanged) {
    chrome.windows.onFocusChanged.addListener(() => {
      refreshActiveSite().catch(() => {});
    });
  }

  const res = await sendBg({ type: "getState" }).catch(() => null);
  if (res && res.ok && res.state) {
    extState = res.state;
    applyTheme(extState.theme);
  }

  const pendingRes = await sendBg({ type: "consumePendingSelection" }).catch(() => null);
  if (pendingRes && pendingRes.ok && pendingRes.pending && pendingRes.pending.selection) {
    attachSelection = String(pendingRes.pending.selection);
  }

  const hub = getSelectedHub();
  if (hub && hub.status === "connected") {
    const snap = await sendBg({ type: "chatState", hubId: hub.hub_id }).catch(() => null);
    if (snap && snap.ok && snap.snapshot) {
      if (snap.snapshot.meta) metaByHub.set(hub.hub_id, snap.snapshot.meta);
      if (Array.isArray(snap.snapshot.threads)) threadsByHub.set(hub.hub_id, snap.snapshot.threads);
    }
    sendBg({ type: "chatMeta", hubId: hub.hub_id }).catch(() => {});
    sendBg({ type: "chatThreads", hubId: hub.hub_id }).catch(() => {});
  }

  renderAll();
}

init().catch(() => {});
