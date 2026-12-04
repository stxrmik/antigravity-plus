// Self-update of the unpacked extension on this computer. The plugin's installer copies each new version into the
// extension's folder (~/.gemini/antigravity-plus/browser/extension, manifest.json last); the local hub reports that
// folder's version. An unpacked extension runs from that folder, so chrome.runtime.reload() loads the new files —
// what the Reload button did by hand. It happens only while nothing would be cut off, and never twice for the same pair
// of versions (an extension loaded from another folder would reload into the same version forever).

export const SELF_UPDATE_KEY = "selfUpdate";  // chrome.storage.local: { from, to, at } of the last reload it made
export const SETTLE_MS = 5000;  // a new version must have been seen this long: the folder is complete by then

// What to do now: { action: "reload" | "wait" | "none", why }.
//   update      — selectHubUpdate(): { version, source: "local" | "remote" | "" }
//   installType — chrome.management.getSelf().installType ("development" for an unpacked extension)
//   busy        — an agent's command runs or waits, or a side-panel chat turn runs
//   openViews   — the extension's open pages (side panel, settings tab, popup): a reload would close them
//   tried       — SELF_UPDATE_KEY's value; seenAt — when this update was first seen (ms)
export function selfUpdatePlan({
  update = null,
  currentVersion = "",
  installType = "",
  busy = false,
  openViews = 0,
  tried = null,
  seenAt = 0,
  now = Date.now(),
} = {}) {
  if (!update || update.source !== "local" || !update.version) return { action: "none", why: "" };
  if (installType !== "development") return { action: "none", why: "packed" };
  if (tried && tried.to === update.version && tried.from === currentVersion) {
    return { action: "none", why: "tried" };  // reloaded once and still the old version: not loaded from that folder
  }
  if (busy) return { action: "wait", why: "busy" };
  if (openViews > 0) return { action: "wait", why: "open" };
  if (!seenAt || now - seenAt < SETTLE_MS) return { action: "wait", why: "settle" };
  return { action: "reload", why: "" };
}
