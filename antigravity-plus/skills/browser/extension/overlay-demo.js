// Standalone demo driver for overlay-demo.html (?demo=1 / ?demo=1&paused=1).

import { mountOrUpdateOverlay } from "./overlay.js";

const params = new URLSearchParams(window.location.search || "");
let paused = params.get("paused") === "1";
if (params.get("dark") === "1") {
  document.body.classList.add("dark");
}

function renderDemoOverlay() {
  mountOrUpdateOverlay({
    mode: paused ? "paused" : "working",
    label: paused ? "Paused" : "Antigravity is working here",
    buttonText: paused ? "Resume" : "Stop",
    logoUrl: "icons/logo.svg",
    demo: true,
  });
}

window.__agpDemoToggle = () => {
  paused = !paused;
  renderDemoOverlay();
};

renderDemoOverlay();
