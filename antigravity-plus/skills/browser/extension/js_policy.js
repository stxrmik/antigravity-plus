// JavaScript execution policy & host matching for Antigravity Plus Chrome extension.
// Pure ES module, zero dependencies.

export const JS_MODES = new Set(["off", "sites", "everywhere"]);

/**
 * Normalize a single site/host entry entered by the user.
 * Accepts bare hostnames ("example.com"), host:port ("localhost:3000"),
 * wildcard/leading-dot forms ("*.example.com", ".example.com"),
 * or full http(s) URLs ("https://Example.COM/path").
 * @param {unknown} raw
 * @returns {string}
 */
export function normalizeSiteEntry(raw) {
  let s = String(raw || "").trim().toLowerCase();
  if (!s) return "";
  if (/^[a-z][a-z0-9+.-]*:\/\//.test(s)) {
    if (!/^https?:\/\//.test(s)) return "";
    try {
      const u = new URL(s);
      s = u.port ? `${u.hostname}:${u.port}` : u.hostname;
    } catch (_err) {
      return "";
    }
  } else {
    s = s.split("/")[0].replace(/^\*\./, "").replace(/^\.+/, "");
  }
  s = s.replace(/\.+$/, "");
  if (!s || /\s/.test(s)) return "";
  return s;
}

/**
 * Normalize and deduplicate a list of site/host entries.
 * @param {unknown} list
 * @returns {string[]}
 */
export function normalizeSiteList(list) {
  if (!Array.isArray(list)) return [];
  const unique = [];
  const seen = new Set();
  for (const raw of list) {
    const norm = normalizeSiteEntry(raw);
    if (norm && !seen.has(norm)) {
      seen.add(norm);
      unique.push(norm);
    }
  }
  return unique;
}

/**
 * Extract host (or host:port) from an http(s) URL.
 * @param {unknown} url
 * @returns {string}
 */
export function extractHostFromUrl(url) {
  try {
    const u = new URL(String(url || ""));
    if (u.protocol !== "http:" && u.protocol !== "https:") return "";
    const hostname = u.hostname.toLowerCase().replace(/\.+$/, "");
    return u.port ? `${hostname}:${u.port}` : hostname;
  } catch (_err) {
    return "";
  }
}

/**
 * Check whether an http(s) URL matches any entry in a normalized site list.
 * Bare host entries match exact host OR any subdomain (example.com matches
 * example.com and app.example.com, NOT notexample.com).
 * Entries with an explicit port (localhost:3000) match that exact host:port.
 * @param {unknown} url
 * @param {unknown} sites
 * @returns {boolean}
 */
export function matchesSiteList(url, sites) {
  if (!Array.isArray(sites) || sites.length === 0) return false;
  let parsed;
  try {
    parsed = new URL(String(url || ""));
  } catch (_err) {
    return false;
  }
  if (parsed.protocol !== "http:" && parsed.protocol !== "https:") return false;
  const hostname = parsed.hostname.toLowerCase().replace(/\.+$/, "");
  if (!hostname) return false;
  const hostPort = parsed.port ? `${hostname}:${parsed.port}` : hostname;

  for (const raw of sites) {
    const entry = normalizeSiteEntry(raw);
    if (!entry) continue;
    if (entry.includes(":")) {
      if (hostPort === entry) return true;
    } else if (hostname === entry || hostname.endsWith(`.${entry}`)) {
      return true;
    }
  }
  return false;
}

/**
 * Resolve the effective JS mode from jsMode and/or legacy allowJs boolean.
 * @param {unknown} jsMode
 * @param {unknown} legacyAllowJs
 * @returns {"off" | "sites" | "everywhere"}
 */
export function normalizeJsMode(jsMode, legacyAllowJs) {
  if (JS_MODES.has(jsMode)) return jsMode;
  if (legacyAllowJs === true) return "everywhere";
  return "off";
}

/**
 * Migrate stored chrome.storage.local JS settings into { jsMode, jsSites, migrated }.
 * @param {Record<string, unknown>} stored
 * @returns {{ jsMode: "off" | "sites" | "everywhere", jsSites: string[], migrated: boolean }}
 */
export function migrateJsSettings(stored) {
  const s = stored && typeof stored === "object" ? stored : {};
  let jsMode;
  let migrated = false;
  if (JS_MODES.has(s.jsMode)) {
    jsMode = s.jsMode;
  } else if (s.allowJs === true) {
    jsMode = "everywhere";
    migrated = true;
  } else {
    jsMode = "off";
    if (s.allowJs !== undefined) migrated = true;
  }
  const jsSites = normalizeSiteList(s.jsSites);
  return { jsMode, jsSites, migrated };
}

/**
 * Evaluate whether `eval` is allowed for a given mode, site list, and tab URL.
 * @param {unknown} jsMode
 * @param {unknown} jsSites
 * @param {unknown} url
 * @returns {{ allowed: boolean, error: string }}
 */
export function checkJsAllowed(jsMode, jsSites, url) {
  const mode = normalizeJsMode(jsMode);
  if (mode === "everywhere") {
    return { allowed: true, error: "" };
  }
  if (mode === "sites") {
    if (matchesSiteList(url, jsSites)) {
      return { allowed: true, error: "" };
    }
    const host = extractHostFromUrl(url);
    if (host) {
      return {
        allowed: false,
        error: `JavaScript evaluation is not allowed on ${host}. Add ${host} under "Allow JavaScript" → "Only on these sites" (or switch to "Everywhere") in Antigravity Plus settings.`,
      };
    }
    return {
      allowed: false,
      error: 'JavaScript evaluation is not allowed on this page. Add its site under "Allow JavaScript" → "Only on these sites" (or switch to "Everywhere") in Antigravity Plus settings.',
    };
  }
  return {
    allowed: false,
    error: 'JavaScript evaluation is off. Set "Allow JavaScript" to "Only on these sites" or "Everywhere" in Antigravity Plus settings.',
  };
}
