// Antigravity Plus — Settings Page Controller.
// Supports live Chrome mode and standalone ?demo=1 preview mode.

import {
  applyTheme,
  bindUpdateBannerActions,
  demoThemeOverride,
  formatBytes,
  formatClearedSummary,
  formatConversationsCount,
  formatRelativeTime,
  formatTime,
  isDemoMode,
  localizeStaticDom,
  msg,
  renderUpdateBanner,
} from "./i18n.js";
import { normalizeJsMode, normalizeSiteEntry } from "./js_policy.js";

const $ = (id) => document.getElementById(id);

const DEMO_STATE = {
  status: "connected",
  name: "Workstation Chrome",
  allowed: true,
  tabAccess: "agent",
  allowChatTab: true,
  allowedTabs: [101, 102],
  jsMode: "off",
  jsSites: ["localhost:3000"],
  allowJs: false,
  openMode: "tab",
  approvedSites: ["localhost:3000", "staging.example.com"],
  notifications: false,
  theme: "dark",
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
    {
      hub_id: "hub-remote-3",
      name: "MacBook-Pro",
      address: "192.168.1.24:8765",
      host: "192.168.1.24",
      where: "remote",
      status: "disconnected",
      lastError: "Connection closed",
      antigravity: null,
    },
  ],
  actions: [
    { time: Date.now() - 45000, op: "snapshot", tabId: 812, url: "http://localhost:3000/checkout", ok: true },
    { time: Date.now() - 95000, op: "screenshot", tabId: 812, url: "http://localhost:3000/checkout", ok: true },
    { time: Date.now() - 210000, op: "eval", tabId: 812, url: "http://localhost:3000/checkout", ok: false, error: "JavaScript evaluation is disabled." },
  ],
};

const DEMO_SITES = {
  "hub-local-1": {
    root: "/Users/dev/.gemini/antigravity-plus/browser-sites",
    loaded: true,
    sites: [
      {
        site: "github.com",
        path: "/Users/dev/.gemini/antigravity-plus/browser-sites/github.com",
        threads: 5,
        conversations: 4,
        bytes: 1258291,
        last_used: Math.floor(Date.now() / 1000) - 2 * 3600,
      },
      {
        site: "localhost",
        path: "/Users/dev/.gemini/antigravity-plus/browser-sites/localhost",
        threads: 3,
        conversations: 3,
        bytes: 432128,
        last_used: Math.floor(Date.now() / 1000) - 3 * 86400,
      },
      {
        site: "docs.python.org",
        path: "/Users/dev/.gemini/antigravity-plus/browser-sites/docs.python.org",
        threads: 1,
        conversations: 1,
        bytes: 86016,
        last_used: Math.floor(Date.now() / 1000) - 12 * 86400,
      },
    ],
  },
  "hub-remote-2": {
    root: "/home/dev/.gemini/antigravity-plus/browser-sites",
    loaded: true,
    sites: [],
  },
};

const DEMO_ALLOWED_TABS = [
  {
    tabId: 101,
    title: "antigravity-plus — Pull requests · GitHub",
    url: "https://github.com/example/antigravity-plus/pulls",
    host: "github.com",
    favIconUrl: "",
  },
  {
    tabId: 102,
    title: "asyncio — Asynchronous I/O — Python 3.13 documentation",
    url: "https://docs.python.org/3/library/asyncio.html",
    host: "docs.python.org",
    favIconUrl: "",
  },
];

const DEMO_OPEN_TABS = [
  {
    tabId: 103,
    title: "Checkout — Demo Shop",
    url: "http://localhost:3000/checkout",
    host: "localhost:3000",
    favIconUrl: "",
  },
  {
    tabId: 104,
    title: "MDN Web Docs — chrome.storage.session",
    url: "https://developer.chrome.com/docs/extensions/reference/api/storage",
    host: "developer.chrome.com",
    favIconUrl: "",
  },
];

let demo = false;
let currentState = null;
let allowedTabsList = [];
let openTabsList = [];
const armedForgets = new Map();
const sitesByHub = new Map();
const clearedNoticeByHub = new Map();
let confirmHandler = null;

function sendBg(payload) {
  if (demo) return Promise.resolve({ ok: true, state: currentState });
  return chrome.runtime.sendMessage(payload);
}

function openConfirmModal({ title, body, confirmLabel, onConfirm }) {
  $("confirmTitle").textContent = title;
  $("confirmBody").textContent = body;
  $("confirmOkBtn").textContent = confirmLabel || msg("clearButton");
  confirmHandler = onConfirm || null;
  $("confirmModal").classList.remove("hidden");
}

function closeConfirmModal() {
  $("confirmModal").classList.add("hidden");
  confirmHandler = null;
}

function requestSitesForHubs(hubs) {
  if (demo || !Array.isArray(hubs)) return;
  for (const h of hubs) {
    if (h.status === "connected") {
      sendBg({ type: "chatSites", hubId: h.hub_id }).catch(() => {});
    }
  }
}

function selectSection(name) {
  const valid = ["connections", "sites", "permissions", "shortcuts", "options"];
  const target = valid.includes(name) ? name : "connections";
  for (const btn of document.querySelectorAll(".nav-item")) {
    btn.classList.toggle("active", btn.getAttribute("data-section") === target);
  }
  for (const sec of valid) {
    $(`sec-${sec}`).classList.toggle("hidden", sec !== target);
  }
  if (target === "sites" && currentState) {
    requestSitesForHubs(currentState.hubs || []);
  } else if (target === "permissions") {
    refreshTabsForAccess().catch(() => {});
  }
}

function formatAntigravityPills(ag) {
  const pills = [];
  if (!ag) return pills;
  if (ag.desktop && ag.desktop.running) {
    const v = ag.desktop.version ? ` v${ag.desktop.version}` : "";
    pills.push({ text: `${msg("engineDesktop")}${v}`, ok: true });
  }
  if (ag.cli && ag.cli.installed) {
    const v = ag.cli.version ? ` v${ag.cli.version}` : "";
    pills.push({ text: `${msg("engineCli")}${v}`, ok: true });
  }
  if (pills.length === 0) {
    pills.push({ text: msg("engineNone"), ok: false });
  }
  return pills;
}

function statusPillClass(status) {
  if (status === "connected") return "pill pill-ok";
  if (status === "connecting") return "pill pill-warn";
  if (status === "unpaired") return "pill pill-danger";
  return "pill";
}

function statusLabel(status) {
  if (status === "connected") return msg("statusConnected");
  if (status === "connecting") return msg("statusConnecting");
  if (status === "unpaired") return msg("statusUnpaired");
  return msg("statusDisconnected");
}

function renderSidebarStatus(st) {
  const dot = $("sidebarStatusDot");
  const txt = $("sidebarStatusText");
  const status = st.status || "disconnected";
  dot.className = `dot dot-${status}`;
  txt.textContent = statusLabel(status);
}

function renderHubs(hubs) {
  const list = $("hubsList");
  const empty = $("hubsEmpty");
  list.textContent = "";

  if (!Array.isArray(hubs) || hubs.length === 0) {
    empty.classList.remove("hidden");
    return;
  }
  empty.classList.add("hidden");

  for (const hub of hubs) {
    const card = document.createElement("div");
    card.className = "hub-card";

    const info = document.createElement("div");
    info.className = "hub-info";

    const titleRow = document.createElement("div");
    titleRow.className = "hub-title-row";

    const dot = document.createElement("span");
    dot.className = `dot dot-${hub.status || "disconnected"}`;

    const name = document.createElement("span");
    name.className = "hub-name";
    name.textContent = hub.name || hub.address;

    const statusBadge = document.createElement("span");
    statusBadge.className = statusPillClass(hub.status);
    statusBadge.textContent = statusLabel(hub.status);

    titleRow.appendChild(dot);
    titleRow.appendChild(name);
    titleRow.appendChild(statusBadge);
    info.appendChild(titleRow);

    const metaRow = document.createElement("div");
    metaRow.className = "hub-meta-row";

    const whereEl = document.createElement("span");
    if (hub.where === "local") {
      whereEl.textContent = `${msg("thisComputer")} · ${hub.address}`;
    } else {
      whereEl.textContent = `${msg("anotherDevice")} · ${hub.host || hub.address}`;
    }
    metaRow.appendChild(whereEl);

    for (const p of formatAntigravityPills(hub.antigravity)) {
      const badge = document.createElement("span");
      badge.className = p.ok ? "pill pill-ok" : "pill";
      badge.textContent = p.text;
      metaRow.appendChild(badge);
    }
    info.appendChild(metaRow);

    const errText = hub.unpairedReason || (hub.status !== "connected" ? hub.lastError : "");
    if (errText) {
      const errEl = document.createElement("div");
      errEl.className = "hub-err";
      errEl.textContent = errText;
      info.appendChild(errEl);
    }

    const actions = document.createElement("div");
    actions.className = "hub-actions";

    if (hub.status !== "connected" && hub.status !== "connecting") {
      const reconBtn = document.createElement("button");
      reconBtn.type = "button";
      reconBtn.className = "btn btn-sm";
      reconBtn.textContent = msg("reconnectButton");
      reconBtn.addEventListener("click", async () => {
        if (demo) {
          hub.status = "connected";
          hub.lastError = "";
          render(currentState);
          return;
        }
        const res = await sendBg({ type: "reconnect", hubId: hub.hub_id });
        if (res && res.state) render(res.state);
      });
      actions.appendChild(reconBtn);
    }

    const forgetBtn = document.createElement("button");
    forgetBtn.type = "button";
    forgetBtn.className = "btn btn-sm btn-danger";
    forgetBtn.textContent = armedForgets.has(hub.hub_id) ? msg("forgetConfirm") : msg("forgetButton");
    forgetBtn.addEventListener("click", async () => {
      if (!armedForgets.has(hub.hub_id)) {
        const timer = setTimeout(() => {
          armedForgets.delete(hub.hub_id);
          if (currentState) renderHubs(currentState.hubs);
        }, 3500);
        armedForgets.set(hub.hub_id, timer);
        forgetBtn.textContent = msg("forgetConfirm");
        return;
      }
      clearTimeout(armedForgets.get(hub.hub_id));
      armedForgets.delete(hub.hub_id);
      if (demo) {
        currentState.hubs = currentState.hubs.filter((h) => h.hub_id !== hub.hub_id);
        render(currentState);
        return;
      }
      const res = await sendBg({ type: "forget", hubId: hub.hub_id });
      if (res && res.state) render(res.state);
    });
    actions.appendChild(forgetBtn);

    card.appendChild(info);
    card.appendChild(actions);
    list.appendChild(card);
  }
}

function createTabFavicon(tab) {
  const host = String((tab && tab.host) || "");
  const fallbackChar = (host.replace(/^www\./, "")[0] || "•").toUpperCase();
  const makeFallback = () => {
    const badge = document.createElement("span");
    badge.className = "tab-favicon-fallback";
    badge.textContent = fallbackChar;
    badge.setAttribute("aria-hidden", "true");
    return badge;
  };
  const iconUrl = String((tab && tab.favIconUrl) || "");
  if (!iconUrl || (!iconUrl.startsWith("http://") && !iconUrl.startsWith("https://") && !iconUrl.startsWith("data:image/"))) {
    return makeFallback();
  }
  const img = document.createElement("img");
  img.className = "tab-favicon";
  img.src = iconUrl;
  img.alt = "";
  img.addEventListener("error", () => {
    img.replaceWith(makeFallback());
  }, { once: true });
  return img;
}

function renderAllowedTabs(tabs) {
  const list = $("allowedTabsList");
  const empty = $("allowedTabsEmpty");
  if (!list || !empty) return;
  list.textContent = "";

  if (!Array.isArray(tabs) || tabs.length === 0) {
    empty.classList.remove("hidden");
    return;
  }
  empty.classList.add("hidden");

  for (const tab of tabs) {
    const row = document.createElement("div");
    row.className = "tab-row";

    const main = document.createElement("div");
    main.className = "tab-row-main";
    main.appendChild(createTabFavicon(tab));

    const info = document.createElement("div");
    info.className = "tab-row-info";

    const titleEl = document.createElement("div");
    titleEl.className = "tab-row-title";
    titleEl.textContent = tab.title || tab.url || `#${tab.tabId}`;
    titleEl.title = tab.url || tab.title || "";

    const hostEl = document.createElement("div");
    hostEl.className = "tab-row-host";
    hostEl.textContent = tab.host || tab.url || "";

    info.appendChild(titleEl);
    info.appendChild(hostEl);
    main.appendChild(info);

    const rmBtn = document.createElement("button");
    rmBtn.type = "button";
    rmBtn.className = "btn btn-sm btn-ghost";
    rmBtn.textContent = msg("removeTabButton");
    rmBtn.addEventListener("click", async () => {
      if (demo) {
        allowedTabsList = allowedTabsList.filter((t) => t.tabId !== tab.tabId);
        if (!openTabsList.some((t) => t.tabId === tab.tabId)) {
          openTabsList.push(tab);
        }
        renderAllowedTabs(allowedTabsList);
        renderOpenTabsPicker(openTabsList);
        return;
      }
      const res = await sendBg({ type: "setTabAllowed", tabId: tab.tabId, allowed: false });
      if (res && res.state) render(res.state);
      await refreshTabsForAccess();
    });

    row.appendChild(main);
    row.appendChild(rmBtn);
    list.appendChild(row);
  }
}

function renderOpenTabsPicker(tabs) {
  const list = $("openTabsList");
  const empty = $("openTabsEmpty");
  if (!list || !empty) return;
  list.textContent = "";

  if (!Array.isArray(tabs) || tabs.length === 0) {
    empty.classList.remove("hidden");
    return;
  }
  empty.classList.add("hidden");

  for (const tab of tabs) {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "tab-pick-btn";
    btn.appendChild(createTabFavicon(tab));

    const info = document.createElement("div");
    info.className = "tab-row-info";

    const titleEl = document.createElement("div");
    titleEl.className = "tab-row-title";
    titleEl.textContent = tab.title || tab.url || `#${tab.tabId}`;

    const hostEl = document.createElement("div");
    hostEl.className = "tab-row-host";
    hostEl.textContent = tab.host || tab.url || "";

    info.appendChild(titleEl);
    info.appendChild(hostEl);
    btn.appendChild(info);

    btn.addEventListener("click", async () => {
      if (demo) {
        openTabsList = openTabsList.filter((t) => t.tabId !== tab.tabId);
        if (!allowedTabsList.some((t) => t.tabId === tab.tabId)) {
          allowedTabsList.push(tab);
        }
        $("tabPicker").classList.add("hidden");
        renderAllowedTabs(allowedTabsList);
        renderOpenTabsPicker(openTabsList);
        return;
      }
      const res = await sendBg({ type: "setTabAllowed", tabId: tab.tabId, allowed: true });
      $("tabPicker").classList.add("hidden");
      if (res && res.state) render(res.state);
      await refreshTabsForAccess();
    });

    list.appendChild(btn);
  }
}

async function refreshTabsForAccess() {
  if (demo) {
    renderAllowedTabs(allowedTabsList);
    renderOpenTabsPicker(openTabsList);
    return;
  }
  const res = await sendBg({ type: "listTabsForAccess" }).catch(() => null);
  if (res && res.ok) {
    allowedTabsList = Array.isArray(res.allowedTabs) ? res.allowedTabs : [];
    openTabsList = Array.isArray(res.openTabs) ? res.openTabs : [];
    renderAllowedTabs(allowedTabsList);
    renderOpenTabsPicker(openTabsList);
  }
}

function renderApprovedSites(sites) {
  const list = $("sitesList");
  const empty = $("sitesEmpty");
  list.textContent = "";

  if (!Array.isArray(sites) || sites.length === 0) {
    empty.classList.remove("hidden");
    return;
  }
  empty.classList.add("hidden");

  for (const site of sites) {
    const chip = document.createElement("span");
    chip.className = "site-chip";
    const label = document.createElement("span");
    label.textContent = site;
    const rm = document.createElement("button");
    rm.type = "button";
    rm.className = "site-remove";
    rm.title = msg("removeButton");
    rm.textContent = "×";
    rm.addEventListener("click", async () => {
      const next = (currentState.approvedSites || []).filter((s) => s !== site);
      if (demo) {
        currentState.approvedSites = next;
        render(currentState);
        return;
      }
      const res = await sendBg({ type: "updateSettings", approvedSites: next });
      if (res && res.state) render(res.state);
    });
    chip.appendChild(label);
    chip.appendChild(rm);
    list.appendChild(chip);
  }
}

function renderActions(actions) {
  const list = $("actionsList");
  const empty = $("actionsEmpty");
  list.textContent = "";

  if (!Array.isArray(actions) || actions.length === 0) {
    empty.classList.remove("hidden");
    return;
  }
  empty.classList.add("hidden");

  for (const act of actions) {
    const li = document.createElement("li");
    li.className = "action-item";

    const head = document.createElement("div");
    head.className = "action-head";

    const opSpan = document.createElement("span");
    opSpan.className = `action-op${act.ok ? "" : " failed"}`;
    const tabPart = act.tabId != null ? ` #${act.tabId}` : "";
    opSpan.textContent = `${act.op}${tabPart}`;

    const timeSpan = document.createElement("span");
    timeSpan.className = "action-meta";
    timeSpan.textContent = formatTime(act.time);

    head.appendChild(opSpan);
    head.appendChild(timeSpan);
    li.appendChild(head);

    if (act.url || act.error) {
      const meta = document.createElement("div");
      meta.className = "action-meta";
      meta.textContent = act.ok ? act.url : (act.error || act.url);
      meta.title = meta.textContent;
      li.appendChild(meta);
    }

    list.appendChild(li);
  }
}

function renderThemePicker(theme) {
  for (const btn of document.querySelectorAll(".theme-seg[data-theme-val]")) {
    btn.classList.toggle("active", btn.getAttribute("data-theme-val") === (theme || "system"));
  }
}

function renderTabAccessPicker(tabAccess) {
  const mode = tabAccess === "all" ? "all" : "agent";
  for (const btn of document.querySelectorAll(".tab-access-seg")) {
    const active = btn.getAttribute("data-tab-access") === mode;
    btn.classList.toggle("active", active);
    btn.setAttribute("aria-pressed", active ? "true" : "false");
  }
}

function renderJsModePicker(jsMode) {
  const mode = normalizeJsMode(jsMode);
  for (const btn of document.querySelectorAll(".js-mode-seg")) {
    const active = btn.getAttribute("data-js-mode") === mode;
    btn.classList.toggle("active", active);
    btn.setAttribute("aria-pressed", active ? "true" : "false");
  }
  const panel = $("jsSitesPanel");
  if (panel) {
    panel.classList.toggle("hidden", mode !== "sites");
  }
}

function renderJsSites(sites) {
  const list = $("jsSitesList");
  const empty = $("jsSitesEmpty");
  if (!list || !empty) return;
  list.textContent = "";

  if (!Array.isArray(sites) || sites.length === 0) {
    empty.classList.remove("hidden");
    return;
  }
  empty.classList.add("hidden");

  for (const site of sites) {
    const chip = document.createElement("span");
    chip.className = "site-chip";
    const label = document.createElement("span");
    label.textContent = site;
    const rm = document.createElement("button");
    rm.type = "button";
    rm.className = "site-remove";
    rm.title = msg("removeButton");
    rm.textContent = "×";
    rm.addEventListener("click", async () => {
      const next = (currentState.jsSites || []).filter((s) => s !== site);
      if (demo) {
        currentState.jsSites = next;
        render(currentState);
        return;
      }
      const res = await sendBg({ type: "updateSettings", jsSites: next });
      if (res && res.state) render(res.state);
    });
    chip.appendChild(label);
    chip.appendChild(rm);
    list.appendChild(chip);
  }
}

function renderOpenModePicker(openMode) {
  const mode = openMode === "window" ? "window" : "tab";
  for (const btn of document.querySelectorAll(".open-mode-seg")) {
    const active = btn.getAttribute("data-open-mode") === mode;
    btn.classList.toggle("active", active);
    btn.setAttribute("aria-pressed", active ? "true" : "false");
  }
}

function renderHubSites(hubs) {
  const list = $("hubSitesList");
  const empty = $("hubSitesEmpty");
  list.textContent = "";

  if (!Array.isArray(hubs) || hubs.length === 0) {
    empty.classList.remove("hidden");
    return;
  }
  empty.classList.add("hidden");

  for (const hub of hubs) {
    const isConnected = hub.status === "connected";
    const entry = sitesByHub.get(hub.hub_id) || null;
    const sites = entry && Array.isArray(entry.sites) ? entry.sites : [];

    const card = document.createElement("div");
    card.className = `card hub-sites-card${isConnected ? "" : " hub-sites-offline"}`;

    const head = document.createElement("div");
    head.className = "hub-sites-head";

    const info = document.createElement("div");
    info.className = "hub-info";

    const titleRow = document.createElement("div");
    titleRow.className = "hub-title-row";

    const dot = document.createElement("span");
    dot.className = `dot dot-${hub.status || "disconnected"}`;

    const name = document.createElement("span");
    name.className = "hub-name";
    name.textContent = hub.name || hub.address;

    const statusBadge = document.createElement("span");
    statusBadge.className = statusPillClass(hub.status);
    statusBadge.textContent = statusLabel(hub.status);

    titleRow.appendChild(dot);
    titleRow.appendChild(name);
    titleRow.appendChild(statusBadge);
    info.appendChild(titleRow);

    const metaRow = document.createElement("div");
    metaRow.className = "hub-meta-row";
    const whereEl = document.createElement("span");
    whereEl.textContent = hub.where === "local"
      ? `${msg("thisComputer")} · ${hub.address}`
      : `${msg("anotherDevice")} · ${hub.host || hub.address}`;
    metaRow.appendChild(whereEl);
    info.appendChild(metaRow);

    const clearAllBtn = document.createElement("button");
    clearAllBtn.type = "button";
    clearAllBtn.className = "btn btn-sm btn-danger";
    clearAllBtn.textContent = msg("clearAllButton");
    clearAllBtn.disabled = !isConnected || sites.length === 0;
    clearAllBtn.addEventListener("click", () => {
      const hubLabel = hub.name || hub.address || hub.hub_id;
      openConfirmModal({
        title: msg("clearAllSitesConfirmTitle", [hubLabel]),
        body: msg("clearAllSitesConfirmBody", [hubLabel]),
        confirmLabel: msg("clearAllButton"),
        onConfirm: async () => {
          if (demo) {
            const totalConvs = sites.reduce((acc, s) => acc + (Number(s.conversations) || 0), 0);
            const totalBytes = sites.reduce((acc, s) => acc + (Number(s.bytes) || 0), 0);
            sitesByHub.set(hub.hub_id, { root: (entry && entry.root) || "", sites: [], loaded: true });
            clearedNoticeByHub.set(hub.hub_id, formatClearedSummary({
              conversations_deleted: totalConvs,
              bytes_freed: totalBytes,
            }));
            renderHubSites(currentState.hubs || []);
            return;
          }
          await sendBg({ type: "chatClearSites", hubId: hub.hub_id }).catch(() => {});
        },
      });
    });

    head.appendChild(info);
    head.appendChild(clearAllBtn);
    card.appendChild(head);

    const notice = clearedNoticeByHub.get(hub.hub_id);
    if (notice) {
      const fb = document.createElement("div");
      fb.className = "feedback-note feedback-ok";
      fb.textContent = notice;
      card.appendChild(fb);
    }

    if (!isConnected) {
      const offNote = document.createElement("div");
      offNote.className = "muted-note";
      offNote.textContent = msg("sitesHubOffline");
      card.appendChild(offNote);
    } else if (!entry || !entry.loaded) {
      const loadNote = document.createElement("div");
      loadNote.className = "muted-note";
      loadNote.textContent = msg("sitesLoading");
      card.appendChild(loadNote);
    } else if (sites.length === 0) {
      const emptyNote = document.createElement("div");
      emptyNote.className = "muted-note";
      emptyNote.textContent = msg("sitesEmpty");
      card.appendChild(emptyNote);
    } else {
      const rows = document.createElement("div");
      rows.className = "site-rows";
      for (const s of sites) {
        const row = document.createElement("div");
        row.className = "site-row";

        const rowInfo = document.createElement("div");
        rowInfo.className = "site-row-info";

        const keyEl = document.createElement("div");
        keyEl.className = "site-row-key";
        keyEl.textContent = s.site || "other";
        keyEl.title = s.path || s.site || "";

        const metaParts = [
          formatConversationsCount(s.conversations),
          formatBytes(s.bytes),
        ];
        const rel = formatRelativeTime(s.last_used);
        if (rel) metaParts.push(rel);

        const rowMeta = document.createElement("div");
        rowMeta.className = "site-row-meta";
        rowMeta.textContent = metaParts.join(" · ");

        rowInfo.appendChild(keyEl);
        rowInfo.appendChild(rowMeta);

        const clearBtn = document.createElement("button");
        clearBtn.type = "button";
        clearBtn.className = "btn btn-sm btn-danger";
        clearBtn.textContent = msg("clearButton");
        clearBtn.disabled = !isConnected;
        clearBtn.addEventListener("click", () => {
          const siteName = s.site || "other";
          openConfirmModal({
            title: msg("clearSiteConfirmTitle", [siteName]),
            body: msg("clearSiteConfirmBody", [siteName]),
            confirmLabel: msg("clearButton"),
            onConfirm: async () => {
              if (demo) {
                const nextSites = sites.filter((item) => item.site !== siteName);
                sitesByHub.set(hub.hub_id, { root: (entry && entry.root) || "", sites: nextSites, loaded: true });
                clearedNoticeByHub.set(hub.hub_id, formatClearedSummary({
                  conversations_deleted: Number(s.conversations) || 0,
                  bytes_freed: Number(s.bytes) || 0,
                }));
                renderHubSites(currentState.hubs || []);
                return;
              }
              await sendBg({ type: "chatClearSite", hubId: hub.hub_id, site: siteName }).catch(() => {});
            },
          });
        });

        row.appendChild(rowInfo);
        row.appendChild(clearBtn);
        rows.appendChild(row);
      }
      card.appendChild(rows);
    }

    list.appendChild(card);
  }
}

function render(st) {
  currentState = st;
  renderSidebarStatus(st);
  renderUpdateBanner(st);
  renderHubs(st.hubs || []);
  renderHubSites(st.hubs || []);
  renderApprovedSites(st.approvedSites || []);
  renderActions(st.actions || []);
  renderThemePicker(st.theme || "system");
  renderTabAccessPicker(st.tabAccess || "agent");
  renderJsModePicker(normalizeJsMode(st.jsMode, st.allowJs));
  renderJsSites(st.jsSites || []);
  renderOpenModePicker(st.openMode || "tab");

  $("toggleAllowed").checked = Boolean(st.allowed);
  $("toggleAllowChatTab").checked = st.allowChatTab !== undefined ? Boolean(st.allowChatTab) : true;
  $("toggleNotifications").checked = Boolean(st.notifications);

  if (document.activeElement !== $("browserNameInput")) {
    $("browserNameInput").value = st.name || "";
  }
}

async function loadShortcut() {
  if (demo || !chrome.commands || typeof chrome.commands.getAll !== "function") {
    $("shortcutKey").textContent = "Alt+Shift+A";
    return;
  }
  try {
    const cmds = await chrome.commands.getAll();
    const openCmd = cmds.find((c) => c.name === "open-side-panel");
    $("shortcutKey").textContent = (openCmd && openCmd.shortcut) || msg("shortcutNotSet");
  } catch (_err) {
    $("shortcutKey").textContent = "Alt+Shift+A";
  }
}

// Nav switching
for (const btn of document.querySelectorAll(".nav-item")) {
  btn.addEventListener("click", () => {
    selectSection(btn.getAttribute("data-section"));
  });
}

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

// Reload or download extension when an update is ready
bindUpdateBannerActions(demo);

// Find local hubs
$("findHubsBtn").addEventListener("click", async () => {
  const btn = $("findHubsBtn");
  const fb = $("findFeedback");
  btn.disabled = true;
  btn.textContent = msg("findingStatus");
  fb.classList.add("hidden");
  try {
    if (demo) {
      fb.textContent = msg("findResultFound", ["1"]);
      fb.classList.remove("hidden");
      return;
    }
    const res = await sendBg({ type: "findHubs" });
    if (res && res.state) render(res.state);
    const count = (res && res.found) || 0;
    fb.textContent = count > 0 ? msg("findResultFound", [String(count)]) : msg("findResultNone");
    fb.classList.remove("hidden");
  } finally {
    btn.disabled = false;
    btn.textContent = msg("findButton");
  }
});

// Pair remote hub
$("pairForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  const address = $("hubAddrInput").value.trim();
  const code = $("pairCodeInput").value.replace(/\s+/g, "");
  const errBox = $("pairError");
  errBox.classList.add("hidden");

  if (!address || !code) {
    errBox.textContent = msg("pairErrorMissing");
    errBox.classList.remove("hidden");
    return;
  }
  if (!/^\d{6}$/.test(code)) {
    errBox.textContent = msg("pairErrorInvalidCode");
    errBox.classList.remove("hidden");
    return;
  }

  const btn = $("pairBtn");
  btn.disabled = true;
  btn.textContent = msg("pairingStatus");
  try {
    const res = await sendBg({ type: "pair", address, code });
    if (!res || !res.ok) {
      errBox.textContent = msg("pairErrorFailed", [(res && res.error) || "unknown error"]);
      errBox.classList.remove("hidden");
      return;
    }
    $("pairCodeInput").value = "";
    if (res.state) render(res.state);
  } finally {
    btn.disabled = false;
    btn.textContent = msg("pairButton");
  }
});

// Permissions toggles
$("toggleAllowed").addEventListener("change", async (e) => {
  if (demo) { currentState.allowed = e.target.checked; return; }
  const res = await sendBg({ type: "updateSettings", allowed: e.target.checked });
  if (res && res.state) render(res.state);
});

for (const btn of document.querySelectorAll(".tab-access-seg")) {
  btn.addEventListener("click", async () => {
    const val = btn.getAttribute("data-tab-access") === "all" ? "all" : "agent";
    if (demo) {
      currentState.tabAccess = val;
      renderTabAccessPicker(val);
      return;
    }
    const res = await sendBg({ type: "updateSettings", tabAccess: val });
    if (res && res.state) render(res.state);
  });
}

$("toggleAllowChatTab").addEventListener("change", async (e) => {
  if (demo) { currentState.allowChatTab = e.target.checked; return; }
  const res = await sendBg({ type: "updateSettings", allowChatTab: e.target.checked });
  if (res && res.state) render(res.state);
});

$("allowTabBtn").addEventListener("click", async () => {
  const picker = $("tabPicker");
  const willOpen = picker.classList.contains("hidden");
  if (willOpen) {
    await refreshTabsForAccess();
  }
  picker.classList.toggle("hidden", !willOpen);
});

$("closeTabPickerBtn").addEventListener("click", () => {
  $("tabPicker").classList.add("hidden");
});

for (const btn of document.querySelectorAll(".js-mode-seg")) {
  btn.addEventListener("click", async () => {
    const val = normalizeJsMode(btn.getAttribute("data-js-mode"));
    if (demo) {
      currentState.jsMode = val;
      currentState.allowJs = val === "everywhere";
      renderJsModePicker(val);
      return;
    }
    const res = await sendBg({ type: "updateSettings", jsMode: val });
    if (res && res.state) render(res.state);
  });
}

$("jsSiteForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  const raw = $("jsSiteInput").value.trim();
  if (!raw) return;
  const norm = normalizeSiteEntry(raw);
  $("jsSiteInput").value = "";
  if (!norm) return;
  const current = Array.isArray(currentState.jsSites) ? currentState.jsSites : [];
  const next = current.includes(norm) ? current : [...current, norm];
  if (demo) {
    currentState.jsSites = next;
    render(currentState);
    return;
  }
  const res = await sendBg({ type: "updateSettings", jsSites: next });
  if (res && res.state) render(res.state);
});

for (const btn of document.querySelectorAll(".open-mode-seg")) {
  btn.addEventListener("click", async () => {
    const val = btn.getAttribute("data-open-mode") === "window" ? "window" : "tab";
    if (demo) {
      currentState.openMode = val;
      renderOpenModePicker(val);
      return;
    }
    const res = await sendBg({ type: "updateSettings", openMode: val });
    if (res && res.state) render(res.state);
  });
}

// Approved sites
$("siteForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  const raw = $("siteInput").value.trim();
  if (!raw) return;
  const next = [...(currentState.approvedSites || []), raw];
  $("siteInput").value = "";
  if (demo) {
    if (!currentState.approvedSites.includes(raw)) currentState.approvedSites.push(raw);
    render(currentState);
    return;
  }
  const res = await sendBg({ type: "updateSettings", approvedSites: next });
  if (res && res.state) render(res.state);
});

// Clear actions
$("clearActionsBtn").addEventListener("click", async () => {
  if (demo) {
    currentState.actions = [];
    render(currentState);
    return;
  }
  const res = await sendBg({ type: "clearActions" });
  if (res && res.state) render(res.state);
});

// Shortcuts buttons
async function copyShortcutsUrl() {
  const note = $("shortcutsNote");
  try {
    await navigator.clipboard.writeText("chrome://extensions/shortcuts");
  } catch (_err) {
    // Ignore clipboard failure in headless/restricted context.
  }
  note.textContent = msg("shortcutsCopied");
  note.classList.remove("hidden");
}

$("openShortcutsBtn").addEventListener("click", async () => {
  if (!demo && typeof chrome !== "undefined" && chrome.tabs && chrome.tabs.create) {
    try {
      await chrome.tabs.create({ url: "chrome://extensions/shortcuts" });
      return;
    } catch (_err) {
      // Fall through to copy URL.
    }
  }
  await copyShortcutsUrl();
});

$("copyShortcutsBtn").addEventListener("click", () => {
  copyShortcutsUrl().catch(() => {});
});

// Options: Browser name
$("nameForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  const name = $("browserNameInput").value.trim();
  if (!name) return;
  if (demo) {
    currentState.name = name;
  } else {
    const res = await sendBg({ type: "updateSettings", name });
    if (res && res.state) render(res.state);
  }
  $("savedHint").classList.remove("hidden");
  setTimeout(() => $("savedHint").classList.add("hidden"), 1800);
});

// Options: Notifications
$("toggleNotifications").addEventListener("change", async (e) => {
  if (demo) { currentState.notifications = e.target.checked; return; }
  const res = await sendBg({ type: "updateSettings", notifications: e.target.checked });
  if (res && res.state) render(res.state);
});

// Options: Theme
for (const btn of document.querySelectorAll(".theme-seg[data-theme-val]")) {
  btn.addEventListener("click", async () => {
    const val = btn.getAttribute("data-theme-val");
    applyTheme(val);
    if (demo) {
      currentState.theme = val;
      renderThemePicker(val);
      return;
    }
    const res = await sendBg({ type: "updateSettings", theme: val });
    if (res && res.state) render(res.state);
  });
}

async function init() {
  demo = isDemoMode();
  localizeStaticDom();

  const params = new URLSearchParams(window.location.search || "");
  const pairPrefill = params.get("pair");
  const sectionParam = params.get("section");
  if (pairPrefill) {
    $("hubAddrInput").value = pairPrefill;
    selectSection("connections");
    $("pairCodeInput").focus();
  } else if (sectionParam) {
    selectSection(sectionParam);
  } else if (window.location.hash) {
    selectSection(window.location.hash.slice(1));
  }

  const uiLang = (typeof chrome !== "undefined" && chrome.i18n && chrome.i18n.getUILanguage)
    ? chrome.i18n.getUILanguage()
    : (navigator.language || "en");
  $("langBadge").textContent = uiLang;

  await loadShortcut();

  if (demo) {
    const themeOverride = demoThemeOverride();
    const demoCopy = JSON.parse(JSON.stringify(DEMO_STATE));
    if (themeOverride) demoCopy.theme = themeOverride;
    applyTheme(demoCopy.theme);
    sitesByHub.clear();
    for (const [hubId, data] of Object.entries(DEMO_SITES)) {
      sitesByHub.set(hubId, JSON.parse(JSON.stringify(data)));
    }
    if (params.get("cleared") === "1") {
      clearedNoticeByHub.set("hub-local-1", formatClearedSummary({
        conversations_deleted: 4,
        bytes_freed: 1258291,
      }));
    }
    allowedTabsList = JSON.parse(JSON.stringify(DEMO_ALLOWED_TABS));
    openTabsList = JSON.parse(JSON.stringify(DEMO_OPEN_TABS));
    render(demoCopy);
    renderAllowedTabs(allowedTabsList);
    renderOpenTabsPicker(openTabsList);
    return;
  }

  chrome.runtime.onMessage.addListener((m) => {
    if (!m || typeof m !== "object") return;
    if (m.type === "stateUpdate" && m.state) {
      const prevConnected = new Set(
        ((currentState && currentState.hubs) || [])
          .filter((h) => h.status === "connected")
          .map((h) => h.hub_id),
      );
      applyTheme(m.state.theme);
      render(m.state);
      if (!$("sec-permissions").classList.contains("hidden")) {
        refreshTabsForAccess().catch(() => {});
      }
      const newlyConnected = (m.state.hubs || []).filter(
        (h) => h.status === "connected" && !prevConnected.has(h.hub_id),
      );
      if (newlyConnected.length > 0) {
        requestSitesForHubs(newlyConnected);
      }
      return;
    }
    if (m.type === "chatUpdate") {
      if (m.kind === "sites" && m.hubId) {
        sitesByHub.set(m.hubId, {
          root: m.root || "",
          sites: Array.isArray(m.sites) ? m.sites : [],
          loaded: true,
        });
        if (currentState) renderHubSites(currentState.hubs || []);
      } else if (m.kind === "cleared" && m.hubId) {
        clearedNoticeByHub.set(m.hubId, formatClearedSummary(m));
        if (currentState) renderHubSites(currentState.hubs || []);
        sendBg({ type: "chatSites", hubId: m.hubId }).catch(() => {});
      }
    }
  });

  const res = await sendBg({ type: "getState" }).catch(() => null);
  if (res && res.ok && res.state) {
    applyTheme(res.state.theme);
    render(res.state);
    const snap = await sendBg({ type: "chatState" }).catch(() => null);
    if (snap && snap.ok && snap.snapshot && snap.snapshot.sites && typeof snap.snapshot.sites === "object") {
      for (const [hubId, data] of Object.entries(snap.snapshot.sites)) {
        if (data && Array.isArray(data.sites)) {
          sitesByHub.set(hubId, { root: data.root || "", sites: data.sites, loaded: true });
        }
      }
      renderHubSites(res.state.hubs || []);
    }
    requestSitesForHubs(res.state.hubs || []);
    refreshTabsForAccess().catch(() => {});
  }
}

init().catch(() => {});
