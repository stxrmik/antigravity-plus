// Shared i18n and theme helpers for Antigravity Plus UI pages.
// In live Chrome, strings come from chrome.i18n.getMessage().
// In standalone ?demo=1 mode (no chrome.i18n), falls back to English defaults.

const FALLBACK_STRINGS = {
  statusConnected: "Connected",
  statusConnecting: "Connecting…",
  statusDisconnected: "Disconnected",
  statusUnpaired: "Unpaired",
  thisComputer: "This computer",
  anotherDevice: "Another device",
  engineDesktop: "Desktop",
  engineCli: "CLI",
  engineAuto: "Auto",
  engineNone: "Antigravity not detected",
  tierFast: "Fast",
  tierStandard: "Standard",
  tierStrong: "Strong",
  tierUltra: "Ultra",
  tierClaude: "Claude",
  copyButton: "Copy",
  copiedButton: "Copied",
  forgetButton: "Forget",
  forgetConfirm: "Click again",
  reconnectButton: "Reconnect",
  removeButton: "Remove",
  noThreads: "No conversations yet.",
  waitingApprovalTitle: "Waiting for approval in Antigravity",
  questionCardTitle: "Antigravity asks",
  attachedScreenshot: "Screenshot",
  attachedSelection: "Selection",
  findButton: "Find",
  findingStatus: "Finding…",
  pairButton: "Pair",
  pairingStatus: "Pairing…",
  pairErrorMissing: "Enter both the hub address and the 6-digit pairing code.",
  pairErrorInvalidCode: "Pairing code must be 6 digits.",
  pairErrorFailed: "Pairing failed: $1",
  findResultNone: "No local hub found on 127.0.0.1:8765–8769.",
  findResultFound: "Found $1 local hub(s).",
  shortcutNotSet: "Not set",
  shortcutsCopied: "Copied chrome://extensions/shortcuts — paste it in the address bar.",
  hubBannerDisconnected: "Not connected to an Antigravity hub.",
  stepDone: "done",
  stepRunning: "running",
  stepFailed: "failed",
  noWorkspace: "Default workspace",
  openModeLabel: "Where agents open pages",
  openModeDesc: "Open agent pages as a tab in the Antigravity group of your current window, or in a dedicated window.",
  openModeTab: "A tab in the current window",
  openModeWindow: "In a separate window",
  tabAccessLabel: "Which tabs agents may use",
  tabAccessDesc: "Keep agents in the Antigravity group, allowed tabs and approved sites, or allow all non-restricted tabs.",
  tabAccessAgent: "Agent tabs, allowed tabs and sites",
  tabAccessAll: "All tabs",
  jsModeLabel: "Allow JavaScript",
  jsModeDesc: "Let agents run JavaScript expressions inside permitted tabs.",
  jsModeOff: "Off",
  jsModeSites: "Only on these sites",
  jsModeEverywhere: "Everywhere",
  jsSitesDesc: "Agents may run JavaScript on these hosts and their subdomains (for example, example.com also matches app.example.com).",
  jsSitePlaceholder: "localhost:3000 or example.com",
  jsSitesEmpty: "No JavaScript sites added yet.",
  toggleAllowChatTab: "Allow the tab you ask from in the chat",
  toggleAllowChatTabDesc: "Sending a message from the side panel grants agents access to that tab for this session.",
  allowedTabsHeading: "Allowed tabs",
  allowedTabsDesc: "Specific tabs you allowed for this browser session. Grants are cleared when a tab closes.",
  allowTabButton: "Allow a tab…",
  pickTabHeading: "Choose an open tab",
  openTabsEmpty: "No other open tabs to allow.",
  allowedTabsEmpty: "No specific tabs allowed yet.",
  removeTabButton: "Remove",
  menuAllowTab: "Let agents use this tab",
  menuAllowTabAllHint: "All tabs are allowed in Permissions",
  menuAllowTabRestrictedHint: "Browser and extension pages cannot be allowed",
  stopTooltip: "Stop",
  statusStarting: "Starting the agent…",
  statusThinking: "Thinking…",
  statusPageRead: "Looking at the page…",
  statusPageAct: "Working on the page…",
  statusReadFile: "Reading $1…",
  statusReadGeneric: "Reading file…",
  statusEditFile: "Editing $1…",
  statusEditGeneric: "Editing file…",
  statusCommand: "Running a command…",
  statusSearch: "Searching…",
  statusWeb: "Searching the web…",
  statusApproval: "Waiting for approval in Antigravity…",
  statusWorking: "Working…",
  stepReadFile: "Read $1",
  stepReadGeneric: "Read file",
  stepEditFile: "Edited $1",
  stepEditGeneric: "Edited file",
  stepViewedPage: "Viewed the page",
  stepClicked: "Clicked “$1”",
  stepOpened: "Opened $1",
  stepActedPage: "Acted on the page",
  stepRanCommand: "Ran command",
  stepSearchedQuery: "Searched “$1”",
  stepSearched: "Searched",
  stepSearchedWebQuery: "Searched the web for “$1”",
  stepSearchedWeb: "Searched the web",
  stepOther: "Completed step",
  durationSec: "$1s",
  durationMinSec: "$1m $2s",
  stepCountOne: "$1 step",
  stepCountFew: "$1 steps",
  stepCountMany: "$1 steps",
  workedFor: "Worked for $1",
  workspaceThisSite: "This site · $1",
  workspaceProjectsGroup: "Projects",
  menuClearSite: "Clear this site's conversations",
  updateReadyBanner: "Update ready — press Reload",
  updateSelfBanner: "Version $1 loads by itself once the extension is idle (with this panel closed) — or press Reload now",
  updateRemoteBanner: "Version $1 is on the hub: download it, unzip over this extension's folder, then press Reload",
  downloadUpdateButton: "Download",
  reloadButton: "Reload",
  clearSiteConfirmTitle: "Clear conversations for $1?",
  clearSiteConfirmBody: "This deletes chat threads for $1 and the Antigravity conversations in its site folder. Conversations in your own projects stay in Antigravity.",
  clearAllSitesConfirmTitle: "Clear all site conversations on $1?",
  clearAllSitesConfirmBody: "This deletes all site chat threads and Antigravity conversations in site folders on $1. Conversations in your own projects stay in Antigravity.",
  cancelButton: "Cancel",
  clearButton: "Clear",
  clearAllButton: "Clear all",
  navSites: "Sites & conversations",
  sitesSectionDesc: "Each site gets its own workspace folder for side-panel chats. Clear a site to remove its folder and Antigravity conversations.",
  sitesEmpty: "No site conversations yet",
  sitesHubOffline: "Hub is offline — sites are unavailable.",
  sitesLoading: "Loading sites…",
  sitesNoHubs: "No hubs paired yet.",
  convCountOne: "$1 conversation",
  convCountFew: "$1 conversations",
  convCountMany: "$1 conversations",
  decimalSep: ".",
  sizeBytes: "$1 B",
  sizeKB: "$1 KB",
  sizeMB: "$1 MB",
  sizeGB: "$1 GB",
  relJustNow: "just now",
  relMinOne: "$1 min ago",
  relMinFew: "$1 min ago",
  relMinMany: "$1 min ago",
  relHourOne: "$1 hour ago",
  relHourFew: "$1 hours ago",
  relHourMany: "$1 hours ago",
  relDayOne: "$1 day ago",
  relDayFew: "$1 days ago",
  relDayMany: "$1 days ago",
  clearedSummaryOne: "Removed $1 conversation · freed $2",
  clearedSummaryFew: "Removed $1 conversations · freed $2",
  clearedSummaryMany: "Removed $1 conversations · freed $2",
  clearedKept: "$1 kept",
};

function substitute(template, subs) {
  if (!subs) return template;
  const arr = Array.isArray(subs) ? subs : [subs];
  return template.replace(/\$(\d+)/g, (_m, idx) => {
    const val = arr[Number(idx) - 1];
    return val !== undefined ? String(val) : "";
  });
}

export function msg(key, subs) {
  if (typeof chrome !== "undefined" && chrome.i18n && typeof chrome.i18n.getMessage === "function") {
    const res = chrome.i18n.getMessage(key, subs);
    if (res) return res;
  }
  const fb = FALLBACK_STRINGS[key];
  if (fb) return substitute(fb, subs);
  return key;
}

export function localizeStaticDom() {
  if (typeof chrome === "undefined" || !chrome.i18n || typeof chrome.i18n.getMessage !== "function") {
    return;
  }
  for (const el of document.querySelectorAll("[data-i18n]")) {
    const key = el.getAttribute("data-i18n");
    const val = key ? chrome.i18n.getMessage(key) : "";
    if (val) el.textContent = val;
  }
  for (const el of document.querySelectorAll("[data-i18n-placeholder]")) {
    const key = el.getAttribute("data-i18n-placeholder");
    const val = key ? chrome.i18n.getMessage(key) : "";
    if (val) el.setAttribute("placeholder", val);
  }
  for (const el of document.querySelectorAll("[data-i18n-title]")) {
    const key = el.getAttribute("data-i18n-title");
    const val = key ? chrome.i18n.getMessage(key) : "";
    if (val) el.setAttribute("title", val);
  }
}

export function applyTheme(theme) {
  const root = document.documentElement;
  root.classList.add("theme-switching");
  if (theme === "dark" || theme === "light") {
    root.setAttribute("data-theme", theme);
  } else {
    root.removeAttribute("data-theme");
  }
  void root.offsetHeight;
  root.classList.remove("theme-switching");
}

export function isDemoMode() {
  const params = new URLSearchParams(window.location.search || "");
  if (params.get("demo") === "1") return true;
  return typeof chrome === "undefined" || !chrome.runtime || !chrome.runtime.sendMessage;
}

export function demoThemeOverride() {
  const params = new URLSearchParams(window.location.search || "");
  const t = params.get("theme");
  return t === "light" || t === "dark" ? t : null;
}

export function formatTime(ts) {
  try {
    const d = new Date(ts);
    return d.toTimeString().slice(0, 5);
  } catch (_err) {
    return "";
  }
}

export function formatDuration(totalSeconds) {
  const sec = Math.max(0, Math.floor(Number(totalSeconds) || 0));
  if (sec < 60) {
    return msg("durationSec", [String(sec)]);
  }
  const m = Math.floor(sec / 60);
  const s = String(sec % 60).padStart(2, "0");
  return msg("durationMinSec", [String(m), s]);
}

export function pluralForm(count) {
  const n = Math.max(0, Math.floor(Math.abs(Number(count) || 0)));
  const mod10 = n % 10;
  const mod100 = n % 100;
  if (mod10 === 1 && mod100 !== 11) return "one";
  if (mod10 >= 2 && mod10 <= 4 && (mod100 < 10 || mod100 >= 20)) return "few";
  return "many";
}

export function formatStepsCount(count) {
  const n = Math.max(0, Math.floor(Number(count) || 0));
  const form = pluralForm(n);
  if (form === "one") return msg("stepCountOne", [String(n)]);
  if (form === "few") return msg("stepCountFew", [String(n)]);
  return msg("stepCountMany", [String(n)]);
}

export function formatConversationsCount(count) {
  const n = Math.max(0, Math.floor(Number(count) || 0));
  const form = pluralForm(n);
  if (form === "one") return msg("convCountOne", [String(n)]);
  if (form === "few") return msg("convCountFew", [String(n)]);
  return msg("convCountMany", [String(n)]);
}

export function formatBytes(bytes) {
  const n = Math.max(0, Number(bytes) || 0);
  const sep = msg("decimalSep") || ".";
  if (n < 1024) {
    return msg("sizeBytes", [String(Math.round(n))]);
  }
  const kb = n / 1024;
  if (kb < 1024) {
    const val = kb >= 100 ? String(Math.round(kb)) : kb.toFixed(1).replace(/\.0$/, "").replace(".", sep);
    return msg("sizeKB", [val]);
  }
  const mb = kb / 1024;
  if (mb < 1024) {
    const val = mb >= 100 ? String(Math.round(mb)) : mb.toFixed(1).replace(/\.0$/, "").replace(".", sep);
    return msg("sizeMB", [val]);
  }
  const gb = mb / 1024;
  const val = gb.toFixed(1).replace(/\.0$/, "").replace(".", sep);
  return msg("sizeGB", [val]);
}

export function formatRelativeTime(epochSec, nowMs = Date.now()) {
  const raw = Number(epochSec) || 0;
  if (raw <= 0) return "";
  const tsMs = raw > 1e12 ? raw : raw * 1000;
  const diffSec = Math.max(0, Math.floor((nowMs - tsMs) / 1000));
  if (diffSec < 60) {
    return msg("relJustNow");
  }
  const mins = Math.floor(diffSec / 60);
  if (mins < 60) {
    const f = pluralForm(mins);
    const key = f === "one" ? "relMinOne" : f === "few" ? "relMinFew" : "relMinMany";
    return msg(key, [String(mins)]);
  }
  const hours = Math.floor(mins / 60);
  if (hours < 24) {
    const f = pluralForm(hours);
    const key = f === "one" ? "relHourOne" : f === "few" ? "relHourFew" : "relHourMany";
    return msg(key, [String(hours)]);
  }
  const days = Math.floor(hours / 24);
  const f = pluralForm(days);
  const key = f === "one" ? "relDayOne" : f === "few" ? "relDayFew" : "relDayMany";
  return msg(key, [String(days)]);
}

export function formatClearedSummary(info) {
  const deleted = Math.max(0, Math.floor(Number(info && info.conversations_deleted) || 0));
  const kept = Math.max(0, Math.floor(Number(info && info.conversations_kept) || 0));
  const freed = formatBytes((info && info.bytes_freed) || 0);
  const f = pluralForm(deleted);
  const key = f === "one" ? "clearedSummaryOne" : f === "few" ? "clearedSummaryFew" : "clearedSummaryMany";
  let text = msg(key, [String(deleted), freed]);
  if (kept > 0) {
    text += ` · ${msg("clearedKept", [String(kept)])}`;
  }
  return text;
}

export function formatWorkedSummary(durationSeconds, stepCount) {
  const parts = [];
  if (durationSeconds != null && durationSeconds >= 0) {
    parts.push(msg("workedFor", [formatDuration(durationSeconds)]));
  }
  if (stepCount > 0) {
    parts.push(formatStepsCount(stepCount));
  }
  return parts.join(" · ");
}

export function updateBannerModel(st) {
  const version = st && st.updateAvailable ? String(st.updateAvailable) : "";
  if (!version) {
    return { visible: false, remote: false, message: "", downloadUrl: "" };
  }
  const isRemote = st.updateSource === "remote" && Boolean(st.updateDownloadUrl);
  // a newer copy of this computer's folder loads by itself once the extension is idle (self_update.js)
  const selfLoads = !isRemote && ["busy", "open", "settle"].includes(String(st.selfUpdate || ""));
  return {
    visible: true,
    remote: isRemote,
    message: isRemote ? msg("updateRemoteBanner", [version])
      : selfLoads ? msg("updateSelfBanner", [version]) : msg("updateReadyBanner"),
    downloadUrl: isRemote ? String(st.updateDownloadUrl) : "",
  };
}

export function renderUpdateBanner(st, doc = document) {
  const banner = doc.getElementById("updateBanner");
  if (!banner) return;
  const info = updateBannerModel(st);
  banner.classList.toggle("hidden", !info.visible);
  if (!info.visible) return;
  const msgEl = doc.getElementById("updateBannerMsg");
  if (msgEl) msgEl.textContent = info.message;
  const downloadBtn = doc.getElementById("downloadExtBtn");
  const reloadBtn = doc.getElementById("reloadExtBtn");
  if (downloadBtn) {
    downloadBtn.classList.toggle("hidden", !info.remote);
    downloadBtn.dataset.url = info.downloadUrl;
  }
  if (reloadBtn) {
    reloadBtn.classList.toggle("btn-primary", !info.remote);
  }
}

export function bindUpdateBannerActions(demo, doc = document) {
  const reloadBtn = doc.getElementById("reloadExtBtn");
  if (reloadBtn) {
    reloadBtn.addEventListener("click", () => {
      if (!demo && typeof chrome !== "undefined" && chrome.runtime && typeof chrome.runtime.reload === "function") {
        chrome.runtime.reload();
      }
    });
  }
  const downloadBtn = doc.getElementById("downloadExtBtn");
  if (downloadBtn) {
    downloadBtn.addEventListener("click", () => {
      const url = downloadBtn.dataset.url || "";
      if (demo || !url) return;
      if (typeof chrome !== "undefined" && chrome.tabs && typeof chrome.tabs.create === "function") {
        chrome.tabs.create({ url }).catch(() => {});
      } else if (typeof window !== "undefined" && typeof window.open === "function") {
        window.open(url, "_blank", "noopener");
      }
    });
  }
}
