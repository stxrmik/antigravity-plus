// Per-site workspace key derivation — shared contract with agchat.site_key(url).
// Pure ES module, zero dependencies.

const HOST_PROTOCOLS = new Set(["http:", "https:", "ws:", "wss:", "ftp:"]);
const MAX_SITE_KEY_LEN = 100;

/**
 * Derive a filesystem-safe site key from a URL according to the per-site workspace spec.
 * @param {unknown} url
 * @returns {string}
 */
export function siteKey(url) {
  if (typeof url !== "string") return "other";
  const raw = url.trim();
  if (!raw) return "other";

  let parsed;
  try {
    parsed = new URL(raw);
  } catch (_err) {
    return "other";
  }

  const proto = parsed.protocol.toLowerCase();
  if (proto === "file:") return "local-files";
  if (!HOST_PROTOCOLS.has(proto)) return "other";

  let host = (parsed.hostname || "").toLowerCase();
  if (!host) return "other";

  // IPv6 host: `ipv6-` + address without brackets, lowercased, `:` -> `-`.
  // Step 5 trimming does not apply to IPv6 keys.
  if (host.startsWith("[") && host.endsWith("]")) {
    const inner = host.slice(1, -1).replace(/:/g, "-");
    if (!inner) return "other";
    return `ipv6-${inner}`;
  }

  // Drop one leading `www.`.
  if (host.startsWith("www.")) {
    host = host.slice(4);
  }

  // Keep [a-z0-9.-], anything else -> `-`; trim dots/dashes at the ends; max 100 chars.
  host = host.replace(/[^a-z0-9.-]/g, "-").replace(/^[.-]+|[.-]+$/g, "");
  if (host.length > MAX_SITE_KEY_LEN) {
    host = host.slice(0, MAX_SITE_KEY_LEN).replace(/[.-]+$/g, "");
  }
  if (!host || host === "." || host === "..") return "other";
  return host;
}
