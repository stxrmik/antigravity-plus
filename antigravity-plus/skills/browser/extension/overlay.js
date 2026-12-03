// Self-contained content overlay injected via chrome.scripting.executeScript.
// IMPORTANT: Exported functions injected into pages must be completely self-contained
// (no references to outer module scope).

export function mountOrUpdateOverlay(opts) {
  const mode = opts && opts.mode === "paused" ? "paused" : "working";
  const label = String((opts && opts.label) || (mode === "paused" ? "Paused" : "Antigravity is working here"));
  const btnText = String((opts && opts.buttonText) || (mode === "paused" ? "Resume" : "Stop"));
  const logoUrl = String((opts && opts.logoUrl) || "");
  const isDemo = Boolean(opts && opts.demo);

  const HOST_ATTR = "data-agp-overlay";
  const CTRL_KEY = "__agpOverlayCtrl";

  let host = document.querySelector(`[${HOST_ATTR}]`);
  let ctrl = host ? host[CTRL_KEY] : null;

  if (!host || !ctrl) {
    if (host) host.remove();
    host = document.createElement("div");
    host.setAttribute(HOST_ATTR, "1");
    host.style.cssText = "position:fixed;inset:0;pointer-events:none;z-index:2147483647;";

    const shadow = host.attachShadow({ mode: "closed" });

    // Register @property on the host document once so conic-gradient angle animates smoothly.
    if (!document.getElementById("agp-overlay-prop")) {
      const propStyle = document.createElement("style");
      propStyle.id = "agp-overlay-prop";
      propStyle.textContent =
        "@property --agp-angle{syntax:'<angle>';inherits:false;initial-value:0deg;}";
      (document.head || document.documentElement).appendChild(propStyle);
    }

    const style = document.createElement("style");
    style.textContent = `
      @property --agp-angle {
        syntax: '<angle>';
        inherits: false;
        initial-value: 0deg;
      }
      @keyframes agp-spin {
        to { --agp-angle: 360deg; }
      }
      @keyframes agp-pulse {
        0%, 100% { opacity: 0.78; }
        50% { opacity: 1; }
      }
      .agp-root {
        position: fixed;
        inset: 0;
        pointer-events: none;
        opacity: 0;
        transition: opacity 200ms ease;
      }
      .agp-root.visible {
        opacity: 1;
      }
      .agp-glow {
        position: fixed;
        inset: 0;
        pointer-events: none;
        box-shadow:
          inset 0 0 24px 6px rgba(124, 92, 255, 0.55),
          inset 0 0 18px 3px rgba(47, 107, 255, 0.45),
          inset 0 0 14px 2px rgba(34, 211, 238, 0.42);
        animation: agp-pulse 3.2s ease-in-out infinite;
        transition: opacity 200ms ease;
      }
      .agp-ring {
        position: fixed;
        inset: 0;
        padding: 3px;
        pointer-events: none;
        background: conic-gradient(
          from var(--agp-angle),
          #7C5CFF 0deg,
          #2F6BFF 120deg,
          #22D3EE 240deg,
          #7C5CFF 360deg
        );
        -webkit-mask: linear-gradient(#000 0 0) content-box, linear-gradient(#000 0 0);
        -webkit-mask-composite: xor;
        mask: linear-gradient(#000 0 0) content-box, linear-gradient(#000 0 0);
        mask-composite: exclude;
        animation: agp-spin 6s linear infinite;
        transition: opacity 200ms ease;
      }
      .agp-root.paused .agp-glow {
        opacity: 0.35;
        animation: none;
        box-shadow: inset 0 0 16px 3px rgba(100, 116, 139, 0.48);
      }
      .agp-root.paused .agp-ring {
        opacity: 0.45;
        animation: none;
        background: linear-gradient(135deg, #64748b, #475569);
      }
      @media (prefers-reduced-motion: reduce) {
        .agp-ring, .agp-glow {
          animation: none;
        }
        .agp-root, .agp-glow, .agp-ring, .agp-pill {
          transition: none;
        }
      }
      .agp-bar {
        position: fixed;
        top: 12px;
        left: 50%;
        transform: translateX(-50%);
        pointer-events: none;
        display: flex;
        justify-content: center;
      }
      .agp-pill {
        pointer-events: none;
        display: inline-flex;
        align-items: center;
        gap: 8px;
        padding: 5px 8px 5px 10px;
        border-radius: 999px;
        background: linear-gradient(135deg, #7C5CFF 0%, #2F6BFF 65%, #22D3EE 100%);
        color: #ffffff;
        font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Inter, Roboto, sans-serif;
        font-size: 12.5px;
        font-weight: 600;
        line-height: 1.2;
        letter-spacing: -0.01em;
        box-shadow: 0 6px 20px rgba(47, 107, 255, 0.35), 0 2px 6px rgba(0, 0, 0, 0.22);
        user-select: none;
        transition: background 200ms ease, box-shadow 200ms ease;
      }
      .agp-root.paused .agp-pill {
        background: linear-gradient(135deg, #475569 0%, #334155 100%);
        box-shadow: 0 6px 18px rgba(15, 23, 42, 0.35);
      }
      .agp-logo {
        width: 16px;
        height: 16px;
        border-radius: 4px;
        flex-shrink: 0;
        display: block;
      }
      .agp-text {
        white-space: nowrap;
        text-shadow: 0 1px 2px rgba(0, 0, 0, 0.16);
      }
      .agp-btn {
        pointer-events: auto;
        display: inline-flex;
        align-items: center;
        gap: 4px;
        margin-left: 2px;
        padding: 3px 9px;
        border-radius: 999px;
        border: 1px solid rgba(255, 255, 255, 0.28);
        background: rgba(15, 23, 42, 0.28);
        color: #ffffff;
        font-family: inherit;
        font-size: 11.5px;
        font-weight: 600;
        line-height: 1.2;
        cursor: pointer;
        transition: background 140ms ease, border-color 140ms ease;
      }
      .agp-btn:hover {
        background: rgba(15, 23, 42, 0.48);
        border-color: rgba(255, 255, 255, 0.5);
      }
      .agp-btn:active {
        background: rgba(15, 23, 42, 0.62);
      }
      :host([data-agp-click-through]) .agp-btn {
        pointer-events: none !important;
      }
      .agp-stop-sq {
        display: inline-block;
        width: 7px;
        height: 7px;
        border-radius: 1.5px;
        background: #ffffff;
      }
    `;

    const root = document.createElement("div");
    root.className = "agp-root";

    const glow = document.createElement("div");
    glow.className = "agp-glow";

    const ring = document.createElement("div");
    ring.className = "agp-ring";

    const bar = document.createElement("div");
    bar.className = "agp-bar";

    const pill = document.createElement("div");
    pill.className = "agp-pill";

    if (logoUrl) {
      const img = document.createElement("img");
      img.src = logoUrl;
      img.alt = "";
      img.className = "agp-logo";
      pill.appendChild(img);
    }

    const textEl = document.createElement("span");
    textEl.className = "agp-text";

    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "agp-btn";

    pill.appendChild(textEl);
    pill.appendChild(btn);
    bar.appendChild(pill);
    root.appendChild(glow);
    root.appendChild(ring);
    root.appendChild(bar);
    shadow.appendChild(style);
    shadow.appendChild(root);

    let currentMode = mode;
    btn.addEventListener("click", (e) => {
      e.stopPropagation();
      if (isDemo) {
        if (typeof window.__agpDemoToggle === "function") {
          window.__agpDemoToggle();
        }
        return;
      }
      const msgType = currentMode === "paused" ? "overlayResume" : "overlayPause";
      if (typeof chrome !== "undefined" && chrome.runtime && chrome.runtime.sendMessage) {
        chrome.runtime.sendMessage({ type: msgType }).catch(() => {});
      }
    });

    ctrl = {
      root,
      textEl,
      btn,
      hideTimer: null,
      update(nextMode, nextLabel, nextBtnText) {
        if (this.hideTimer) {
          clearTimeout(this.hideTimer);
          this.hideTimer = null;
        }
        currentMode = nextMode;
        this.root.classList.toggle("paused", nextMode === "paused");
        this.textEl.textContent = nextLabel;
        this.btn.textContent = "";
        if (nextMode !== "paused") {
          const sq = document.createElement("span");
          sq.className = "agp-stop-sq";
          this.btn.appendChild(sq);
        }
        this.btn.appendChild(document.createTextNode(nextBtnText));
        requestAnimationFrame(() => {
          this.root.classList.add("visible");
        });
      },
      unmount() {
        this.root.classList.remove("visible");
        if (this.hideTimer) clearTimeout(this.hideTimer);
        this.hideTimer = setTimeout(() => {
          if (host && host.parentNode) host.remove();
        }, 220);
      },
    };

    host[CTRL_KEY] = ctrl;
    (document.documentElement || document.body).appendChild(host);
  }

  ctrl.update(mode, label, btnText);
  return { ok: true };
}

export function unmountOverlay() {
  const host = document.querySelector("[data-agp-overlay]");
  if (!host) return { ok: true };
  const ctrl = host.__agpOverlayCtrl;
  if (ctrl && typeof ctrl.unmount === "function") {
    ctrl.unmount();
  } else {
    host.remove();
  }
  return { ok: true };
}
