// Content script for /agp-connect pages served by an Antigravity Plus hub.
// Reads the hub address from the page and opens the extension settings page
// with the address pre-filled so the user only types the 6-digit pairing code.

(() => {
  try {
    const params = new URLSearchParams(window.location.search || "");
    let hubAddr = params.get("address") || params.get("hub") || "";

    if (!hubAddr) {
      const el = document.querySelector("[data-hub-address]");
      if (el) {
        hubAddr = el.getAttribute("data-hub-address") || "";
      }
    }
    if (!hubAddr) {
      const meta = document.querySelector('meta[name="agp-hub"]');
      if (meta) {
        hubAddr = meta.getAttribute("content") || "";
      }
    }
    if (!hubAddr) {
      hubAddr = window.location.protocol === "https:"
        ? window.location.origin
        : window.location.host;
    }

    hubAddr = String(hubAddr || "").trim();
    if (!hubAddr) return;

    if (typeof chrome !== "undefined" && chrome.runtime && chrome.runtime.sendMessage) {
      chrome.runtime.sendMessage({ type: "openConnect", hubAddr }).catch(() => {});
    }
  } catch (_err) {
    // Ignore errors on unexpected pages.
  }
})();
