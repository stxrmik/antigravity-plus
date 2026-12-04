"""Chrome extension (antigravity-plus/skills/browser/extension): manifest, locales, icons, JS syntax, and security invariants."""
from __future__ import annotations

import base64
import hashlib
import json
import os
import pathlib
import re
import shutil
import struct
import subprocess
import sys

PLUGIN, SP = sys.argv[1], sys.argv[2]
EXT = os.path.join(PLUGIN, "skills", "browser", "extension")
EXPECTED_EXT_ID = "nbdklgbaadmfiaafefebnefkdnoiofbg"

ok = True


def check(name: str, cond: bool, detail: object = "") -> None:
    global ok
    ok &= bool(cond)
    print(f"{'✅' if cond else '❌'} {name}" + (f" — {str(detail)[:600]}" if not cond and detail != "" else ""))


def read_text(path: str) -> str:
    with open(path, encoding="utf-8") as f:
        return f.read()


def png_info(path: str) -> tuple[int, int, int]:
    with open(path, "rb") as f:
        hdr = f.read(29)
    if len(hdr) < 26 or hdr[:8] != b"\x89PNG\r\n\x1a\n" or hdr[12:16] != b"IHDR":
        return (0, 0, -1)
    w, h = struct.unpack(">II", hdr[16:24])
    color_type = hdr[25]
    return (w, h, color_type)


def chrome_ext_id_from_key(b64_key: str) -> str:
    try:
        der = base64.b64decode(b64_key)
    except Exception:
        return ""
    digest = hashlib.sha256(der).hexdigest()[:32]
    return "".join(chr(ord("a") + int(ch, 16)) for ch in digest)


# ── 1. manifest & referenced files ──
manifest_path = os.path.join(EXT, "manifest.json")
check("manifest.json exists", os.path.isfile(manifest_path), manifest_path)
manifest = json.loads(read_text(manifest_path))

check("manifest_version is 3", manifest.get("manifest_version") == 3, manifest.get("manifest_version"))
check("minimum_chrome_version is 116+", int(manifest.get("minimum_chrome_version", "0")) >= 116, manifest.get("minimum_chrome_version"))
check("default_locale is en", manifest.get("default_locale") == "en", manifest.get("default_locale"))

pub_key = manifest.get("key", "")
check(
    f"manifest key pins extension ID to {EXPECTED_EXT_ID}",
    bool(pub_key) and chrome_ext_id_from_key(pub_key) == EXPECTED_EXT_ID,
    chrome_ext_id_from_key(pub_key),
)

required_perms = {
    "tabs",
    "tabGroups",
    "debugger",
    "scripting",
    "storage",
    "alarms",
    "sidePanel",
    "notifications",
    "contextMenus",
}
actual_perms = set(manifest.get("permissions", []))
check("required permissions (v1 + v2) are declared", required_perms.issubset(actual_perms), sorted(required_perms - actual_perms))
check("host_permissions includes <all_urls>", "<all_urls>" in manifest.get("host_permissions", []), manifest.get("host_permissions"))

bg = manifest.get("background", {})
check("background service_worker is ES module", bool(bg.get("service_worker")) and bg.get("type") == "module", bg)

action = manifest.get("action", {})
check("action has no default_popup", "default_popup" not in action, action)
leftover_popup = [f for f in ("popup.html", "popup.js", "popup.css") if os.path.exists(os.path.join(EXT, f))]
check("legacy popup files are removed", not leftover_popup, leftover_popup)

side_panel = manifest.get("side_panel", {})
check("side_panel.default_path is declared", bool(side_panel.get("default_path")), side_panel)
check("options_page is declared", bool(manifest.get("options_page")), manifest.get("options_page"))

commands = manifest.get("commands", {})
check(
    "commands declares open-side-panel shortcut",
    isinstance(commands, dict) and "open-side-panel" in commands and bool(commands["open-side-panel"].get("suggested_key", {}).get("default")),
    commands,
)

content_scripts = manifest.get("content_scripts", [])
connect_cs = [
    cs for cs in content_scripts
    if isinstance(cs, dict)
    and "http://*/agp-connect*" in cs.get("matches", [])
    and "https://*/agp-connect*" in cs.get("matches", [])
    and cs.get("js")
]
check("content_scripts registers /agp-connect script", bool(connect_cs), content_scripts)

referenced = []
if bg.get("service_worker"):
    referenced.append(bg["service_worker"])
if side_panel.get("default_path"):
    referenced.append(side_panel["default_path"])
if manifest.get("options_page"):
    referenced.append(manifest["options_page"])
for cs in content_scripts:
    if isinstance(cs, dict):
        for rel in cs.get("js", []):
            referenced.append(rel)
for icon_map in (action.get("default_icon", {}), manifest.get("icons", {})):
    if isinstance(icon_map, dict):
        for rel in icon_map.values():
            referenced.append(rel)

missing = [rel for rel in sorted(set(referenced)) if not os.path.isfile(os.path.join(EXT, *rel.split("/")))]
check("every file referenced by manifest.json exists", not missing, missing)

bad_icons = []
for sz_str, rel in (manifest.get("icons") or {}).items():
    p = os.path.join(EXT, *rel.split("/"))
    sz = int(sz_str)
    w, h, color_type = png_info(p)
    if (w, h) != (sz, sz) or color_type not in (4, 6):
        bad_icons.append((rel, (w, h, color_type), (sz, sz, "RGBA")))
check("icons are valid RGBA PNGs with matching dimensions (16/32/48/128) and alpha channel",
      set((manifest.get("icons") or {}).keys()) == {"16", "32", "48", "128"} and not bad_icons, bad_icons)

asset_logo = os.path.join(PLUGIN, "assets", "logo.svg")
ext_logo = os.path.join(EXT, "icons", "logo.svg")
check("extension/icons/logo.svg matches antigravity-plus/assets/logo.svg byte-for-byte",
      os.path.isfile(asset_logo) and os.path.isfile(ext_logo)
      and open(asset_logo, "rb").read() == open(ext_logo, "rb").read(),
      (asset_logo, ext_logo))
check("sidepanel.html and options.html use icons/logo.svg",
      "icons/logo.svg" in read_text(os.path.join(EXT, "sidepanel.html"))
      and "icons/logo.svg" in read_text(os.path.join(EXT, "options.html")),
      "missing icons/logo.svg reference in UI HTML")

# ── 2. locales & i18n coverage ──
en_path = os.path.join(EXT, "_locales", "en", "messages.json")
ru_path = os.path.join(EXT, "_locales", "ru", "messages.json")
check("_locales/en and _locales/ru messages.json exist", os.path.isfile(en_path) and os.path.isfile(ru_path))

en_msgs = json.loads(read_text(en_path))
ru_msgs = json.loads(read_text(ru_path))
check("en and ru locales have identical key sets", set(en_msgs) == set(ru_msgs),
      {"only_en": sorted(set(en_msgs) - set(ru_msgs)), "only_ru": sorted(set(ru_msgs) - set(en_msgs))})

empty_msgs = [
    f"{loc}:{k}"
    for loc, data in (("en", en_msgs), ("ru", ru_msgs))
    for k, v in data.items()
    if not isinstance(v, dict) or not str(v.get("message", "")).strip()
]
check("every locale entry has a non-empty message", not empty_msgs, empty_msgs)

used_keys: set[str] = set()
manifest_raw = read_text(manifest_path)
used_keys.update(re.findall(r"__MSG_([A-Za-z0-9_]+)__", manifest_raw))

html_files = sorted(
    os.path.join(folder, name)
    for folder, _dirs, names in os.walk(EXT)
    for name in names
    if name.endswith(".html")
)
check("extension has sidepanel.html and options.html",
      {"sidepanel.html", "options.html"}.issubset({os.path.basename(p) for p in html_files}),
      html_files)

for html_path in html_files:
    html_raw = read_text(html_path)
    used_keys.update(re.findall(r'data-i18n(?:-(?:placeholder|title))?="([A-Za-z0-9_]+)"', html_raw))

js_files = sorted(
    os.path.join(folder, name)
    for folder, _dirs, names in os.walk(EXT)
    for name in names
    if name.endswith(".js")
)
check("extension has modular JS files (hubs/chat/md/sidepanel/options/connect/js_policy)",
      {"background.js", "cdp.js", "keys.js", "page.js", "hubs.js", "chat.js", "md.js", "i18n.js", "js_policy.js", "sidepanel.js", "options.js", "connect.js"}.issubset({os.path.basename(p) for p in js_files}),
      [os.path.basename(p) for p in js_files])

for js_path in js_files:
    src = read_text(js_path)
    used_keys.update(re.findall(r"""\b(?:getMessage|msg)\(\s*["']([A-Za-z0-9_]+)["']""", src))
    used_keys.update(re.findall(r"""labelKey:\s*["']([A-Za-z0-9_]+)["']""", src))

missing_en = sorted(used_keys - set(en_msgs))
missing_ru = sorted(used_keys - set(ru_msgs))
check("every __MSG_x__ / data-i18n / getMessage key exists in both locales",
      bool(used_keys) and not missing_en and not missing_ru,
      {"missing_en": missing_en, "missing_ru": missing_ru})

# ── 3. JS syntax check via node --check & ESM smoke tests ──
node_bin = shutil.which("node")
if node_bin:
    syntax_errors = []
    for js_path in js_files:
        r = subprocess.run(
            [node_bin, "--check", js_path],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        if r.returncode != 0:
            syntax_errors.append(f"{os.path.relpath(js_path, EXT)}: {(r.stdout + r.stderr).strip()}")
    check(f"all {len(js_files)} JS files pass node --check", not syntax_errors, "\n".join(syntax_errors))

    keys_url = pathlib.Path(os.path.join(EXT, "keys.js")).resolve().as_uri()
    probe = (
        f"import {{ parseKeyCombo }} from {json.dumps(keys_url)};\n"
        "const a = parseKeyCombo('ctrl+a');\n"
        "const b = parseKeyCombo('cmd+shift+r');\n"
        "const c = parseKeyCombo('Enter');\n"
        "const d = parseKeyCombo('shift+a');\n"
        "const e = parseKeyCombo('+');\n"
        "const f = parseKeyCombo('cmd+a');\n"
        "const g = parseKeyCombo('cmd+shift+z');\n"
        "if (a.modifiers !== 2 || a.code !== 'KeyA' || a.text !== undefined) process.exit(2);\n"
        "if (b.modifiers !== 12 || b.code !== 'KeyR') process.exit(3);\n"
        "if (c.key !== 'Enter' || c.windowsVirtualKeyCode !== 13 || c.text !== '\\r') process.exit(4);\n"
        "if (d.key !== 'A' || d.text !== 'A' || d.modifiers !== 8) process.exit(5);\n"
        "if (e.code !== 'Equal' || e.windowsVirtualKeyCode !== 187 || e.modifiers !== 8) process.exit(6);\n"
        "if (!Array.isArray(f.commands) || f.commands[0] !== 'selectAll') process.exit(7);\n"
        "if (!Array.isArray(g.commands) || g.commands[0] !== 'redo') process.exit(8);\n"
        "console.log('keys-ok');\n"
    )
    r_keys = subprocess.run(
        [node_bin, "--input-type=module", "-e", probe],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    check("keys.js parseKeyCombo works in Node ESM", r_keys.returncode == 0 and "keys-ok" in r_keys.stdout, r_keys.stderr)

    md_url = pathlib.Path(os.path.join(EXT, "md.js")).resolve().as_uri()
    md_probe = (
        f"import {{ isSafeHttpUrl }} from {json.dumps(md_url)};\n"
        "if (!isSafeHttpUrl('https://example.com/a?b=1')) process.exit(2);\n"
        "if (!isSafeHttpUrl('http://localhost:3000/test')) process.exit(3);\n"
        "if (isSafeHttpUrl('javascript:alert(1)')) process.exit(4);\n"
        "if (isSafeHttpUrl('data:text/html,<script>alert(1)</script>')) process.exit(5);\n"
        "if (isSafeHttpUrl('chrome://settings')) process.exit(6);\n"
        "if (isSafeHttpUrl('')) process.exit(7);\n"
        "console.log('md-ok');\n"
    )
    r_md = subprocess.run(
        [node_bin, "--input-type=module", "-e", md_probe],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    check("md.js isSafeHttpUrl allows only http/https", r_md.returncode == 0 and "md-ok" in r_md.stdout, r_md.stderr)
else:
    print("⏭️  node not in PATH — skipping node --check and JS runtime smoke tests")

# ── 4. Security invariants: no eval() / new Function(), no unsafe innerHTML, eval op gated by allowJs ──
eval_hits = []
for js_path in js_files:
    src = read_text(js_path)
    if re.search(r"\beval\s*\(", src) or re.search(r"\bnew\s+Function\s*\(", src):
        eval_hits.append(os.path.relpath(js_path, EXT))
check("no JS file calls eval() or new Function()", not eval_hits, eval_hits)

unsafe_html_hits = []
for fname in ("md.js", "sidepanel.js", "options.js"):
    p = os.path.join(EXT, fname)
    src = read_text(p)
    if re.search(r"\b(?:innerHTML|outerHTML)\s*=", src) or re.search(r"\b(?:insertAdjacentHTML|document\.write)\s*\(", src):
        unsafe_html_hits.append(fname)
check("no innerHTML/outerHTML/insertAdjacentHTML/document.write in md.js, sidepanel.js, options.js",
      not unsafe_html_hits, unsafe_html_hits)

bg_src = read_text(os.path.join(EXT, "background.js"))
js_policy_src = read_text(os.path.join(EXT, "js_policy.js"))
m_eval = re.search(r'case\s+"eval"\s*:\s*\{([\s\S]*?)\n\s{4}\}', bg_src)
check("op eval is gated by jsMode / checkJsAllowed",
      bool(m_eval) and "jsMode" in m_eval.group(1) and "checkJsAllowed" in m_eval.group(1) and "not_allowed" in m_eval.group(1),
      m_eval.group(0) if m_eval else "missing case eval")
check("js_policy.js exports three-mode policy, host matching, and legacy allowJs migration",
      all(fn in js_policy_src for fn in (
          "export function normalizeSiteEntry",
          "export function normalizeSiteList",
          "export function matchesSiteList",
          "export function normalizeJsMode",
          "export function migrateJsSettings",
          "export function checkJsAllowed",
      ))
      and "migrateJsSettings" in bg_src
      and "jsMode" in bg_src and "jsSites" in bg_src,
      "missing js_policy exports or background.js wiring")

check("restricted browser URLs and Web Store are blocked",
      all(s in bg_src for s in ("chrome://", "chrome-extension://", "chromewebstore.google.com", "chrome.google.com")),
      "missing restricted URL checks in background.js")

cdp_src = read_text(os.path.join(EXT, "cdp.js"))
page_src = read_text(os.path.join(EXT, "page.js"))

check("hidden-window DOM fallback and trusted click probe are wired",
      "let hidden = !tab.active;" in bg_src and 'win.state === "minimized"' in bg_src
      and "getVisibilityState" not in bg_src + cdp_src  # focus emulation makes every attached page say "visible"
      and "armClickProbe" in bg_src and "awaitClickProbe" in bg_src
      and "DOM_FALLBACK_NOTE" in bg_src and 'input: "dom"' in bg_src and 'input: "cdp"' in bg_src
      and all(fn in page_src for fn in ("export function domClick", "export function domType", "export function domKey", "export function domHover", "export function domScroll")),
      "missing DOM fallback pieces")

check("open reuses lastAgentTabId stored in chrome.storage.session",
      "lastAgentTabId" in bg_src and "chrome.storage.session" in bg_src and "rememberAgentTab" in bg_src,
      "missing lastAgentTabId reuse in background.js")

check("full-page screenshot uses Page.getLayoutMetrics cssContentSize + clip",
      "Page.getLayoutMetrics" in cdp_src and "cssContentSize" in cdp_src and "params.clip" in cdp_src
      and "captureBeyondViewport" in cdp_src,
      "missing full-page clip in cdp.js")

# ── 5. Page overlay invariants ──
overlay_src = read_text(os.path.join(EXT, "overlay.js"))
check("overlay.js uses closed Shadow DOM, data-agp-overlay, pointer-events isolation, and Antigravity colors",
      "data-agp-overlay" in overlay_src
      and 'mode: "closed"' in overlay_src
      and "pointer-events:none" in overlay_src
      and "pointer-events: auto" in overlay_src
      and "prefers-reduced-motion" in overlay_src
      and "@property --agp-angle" in overlay_src
      and all(c in overlay_src for c in ("#7C5CFF", "#2F6BFF", "#22D3EE")),
      "missing overlay invariants in overlay.js")

check("page.js skips [data-agp-overlay] in tree and text snapshots",
      "data-agp-overlay" in page_src and 'querySelectorAll("[data-agp-overlay]")' in page_src,
      "missing overlay skip in page.js")

check("cdp.js hides and restores [data-agp-overlay] around Page.captureScreenshot",
      "data-agp-overlay" in cdp_src and "requestAnimationFrame" in cdp_src and "hideOverlays" in cdp_src and "restoreOverlays" in cdp_src,
      "missing overlay hide/restore in cdp.js")

check("background.js supports per-tab pause/resume with exact paused error message",
      "the user paused agents on this tab" in bg_src
      and "overlayPause" in bg_src
      and "overlayResume" in bg_src
      and "cancelByTab" in bg_src,
      "missing pause/resume wiring in background.js")

check("overlay-demo.html exists", os.path.isfile(os.path.join(EXT, "overlay-demo.html")))

sidepanel_css = read_text(os.path.join(EXT, "sidepanel.css"))
theme_css = read_text(os.path.join(EXT, "theme.css"))
check("sidepanel.css and theme.css enforce narrow-width responsive guards (320-500px)",
      "min-width: 0" in sidepanel_css
      and "flex-wrap: wrap" in sidepanel_css
      and "overflow-wrap: anywhere" in sidepanel_css
      and "overflow-wrap: anywhere" in theme_css
      and "overflow-x: auto" in theme_css,
      "missing responsive wrapping / overflow guards in CSS")

plugin_manifest = json.loads(read_text(os.path.join(PLUGIN, "plugin.json")))
check("manifest.json version matches plugin.json version",
      manifest.get("version") == plugin_manifest.get("version"),
      (manifest.get("version"), plugin_manifest.get("version")))

en_loc = json.loads(read_text(os.path.join(EXT, "_locales", "en", "messages.json")))
ru_loc = json.loads(read_text(os.path.join(EXT, "_locales", "ru", "messages.json")))
check("update/reload/download banner strings exist in both en and ru locales",
      all(bool((en_loc.get(k) or {}).get("message")) for k in ("updateReadyBanner", "updateRemoteBanner", "downloadUpdateButton", "reloadButton"))
      and all(bool((ru_loc.get(k) or {}).get("message")) for k in ("updateReadyBanner", "updateRemoteBanner", "downloadUpdateButton", "reloadButton")),
      (en_loc.get("updateReadyBanner"), en_loc.get("updateRemoteBanner"), ru_loc.get("updateRemoteBanner")))

hubs_src = read_text(os.path.join(EXT, "hubs.js"))
i18n_src = read_text(os.path.join(EXT, "i18n.js"))
sp_html = read_text(os.path.join(EXT, "sidepanel.html"))
sp_js = read_text(os.path.join(EXT, "sidepanel.js"))
opt_html = read_text(os.path.join(EXT, "options.html"))
opt_js = read_text(os.path.join(EXT, "options.js"))
check("welcome extension_version and local/remote update banner are wired in hubs/background/i18n/sidepanel/options",
      "extension_version" in hubs_src
      and "selectHubUpdate" in hubs_src and "selectHubUpdate" in bg_src
      and "updateAvailable" in bg_src and "updateSource" in bg_src and "updateDownloadUrl" in bg_src
      and "chrome.runtime.reload" in i18n_src and "chrome.tabs.create" in i18n_src
      and 'id="updateBanner"' in sp_html and 'id="downloadExtBtn"' in sp_html and 'id="reloadExtBtn"' in sp_html
      and "renderUpdateBanner" in sp_js and "bindUpdateBannerActions" in sp_js
      and 'id="updateBanner"' in opt_html and 'id="downloadExtBtn"' in opt_html and 'id="reloadExtBtn"' in opt_html
      and "renderUpdateBanner" in opt_js and "bindUpdateBannerActions" in opt_js,
      "missing extension update banner wiring")

# ── 6. Antigravity Desktop palette, live status, step renderer, and new locale keys ──
check("theme.css uses Antigravity Desktop dark & light palette (no purple accent)",
      all(c in theme_css for c in (
          "#070708", "#111114", "#1c1c1f", "#15151a", "#2f2f33",
          "#121213", "#8ca5d3", "#2f71e3", "#bcbdc6", "#87888f",
          "#f6f6f7", "#e4e4e7", "#f1f2f4", "#3a5a9a",
      ))
      and "#6366f1" not in theme_css
      and "#4f46e5" not in theme_css,
      "theme.css palette mismatch")

check("step renderer has no boxed READ/COMMAND badges and wires live status shimmer + collapsible Worked-for summary",
      "step-kind" not in sp_js
      and "step-kind" not in sidepanel_css
      and "step-row" not in sp_js
      and 'id="liveStatus" class="live-status' in sp_html
      and "showLiveStatus(" in sp_js and "hideLiveStatus(" in sp_js
      and 'className = "live-status' not in sp_js  # one persistent row: a rebuilt one restarts the shimmer
      and "turn-summary-btn" in sp_js
      and "agp-shimmer" in sidepanel_css
      and "background-position: 150% 0" in sidepanel_css  # the band starts off the text: the loop restarts unseen
      and "prefers-reduced-motion" in sidepanel_css
      and ".send-btn.running {\n  background: var(--send-bg);" in sidepanel_css,
      "sidepanel step/live-status invariants failed")

new_status_step_keys = (
    "stopTooltip",
    "statusStarting", "statusThinking", "statusPageRead", "statusPageAct",
    "statusReadFile", "statusReadGeneric", "statusEditFile", "statusEditGeneric",
    "statusCommand", "statusSearch", "statusWeb", "statusApproval", "statusWorking",
    "stepReadFile", "stepReadGeneric", "stepEditFile", "stepEditGeneric",
    "stepViewedPage", "stepClicked", "stepOpened", "stepActedPage",
    "stepRanCommand", "stepSearchedQuery", "stepSearched",
    "stepSearchedWebQuery", "stepSearchedWeb", "stepOther",
    "durationSec", "durationMinSec",
    "stepCountOne", "stepCountFew", "stepCountMany", "workedFor",
)
missing_new_en = [k for k in new_status_step_keys if not (en_loc.get(k) or {}).get("message")]
missing_new_ru = [k for k in new_status_step_keys if not (ru_loc.get(k) or {}).get("message")]
check("both en and ru locales define all live-status, step-label, duration, and Worked-for keys",
      not missing_new_en and not missing_new_ru,
      {"missing_en": missing_new_en, "missing_ru": missing_new_ru})

check("options UI wires three-mode Allow JavaScript picker (off/sites/everywhere) and site list",
      'id="jsModePicker"' in opt_html
      and 'data-js-mode="off"' in opt_html
      and 'data-js-mode="sites"' in opt_html
      and 'data-js-mode="everywhere"' in opt_html
      and 'id="jsSitesPanel"' in opt_html
      and 'id="jsSiteForm"' in opt_html
      and 'id="jsSitesList"' in opt_html
      and "renderJsModePicker" in opt_js
      and "renderJsSites" in opt_js
      and all(bool((en_loc.get(k) or {}).get("message")) and bool((ru_loc.get(k) or {}).get("message")) for k in (
          "jsModeLabel", "jsModeDesc", "jsModeOff", "jsModeSites", "jsModeEverywhere",
          "jsSitesDesc", "jsSitePlaceholder", "jsSitesEmpty",
      )),
      "missing three-mode Allow JavaScript UI or locale keys")

if node_bin:
    js_policy_url = pathlib.Path(os.path.join(EXT, "js_policy.js")).resolve().as_uri()
    js_policy_probe = (
        f"import assert from 'node:assert/strict';\n"
        f"import {{ normalizeSiteEntry, normalizeSiteList, matchesSiteList, normalizeJsMode, migrateJsSettings, checkJsAllowed }} from {json.dumps(js_policy_url)};\n"
        "// 1. off blocks eval\n"
        "const rOff = checkJsAllowed('off', ['example.com'], 'https://example.com/page');\n"
        "assert.equal(rOff.allowed, false);\n"
        "assert.ok(rOff.error.includes('Allow JavaScript'));\n"
        "// 2. sites allows exact host and subdomains, blocks others and suffix-spoofing\n"
        "assert.equal(checkJsAllowed('sites', ['example.com'], 'https://example.com/a').allowed, true);\n"
        "assert.equal(checkJsAllowed('sites', ['example.com'], 'https://app.example.com/a').allowed, true);\n"
        "assert.equal(checkJsAllowed('sites', ['example.com'], 'https://a.b.example.com/').allowed, true);\n"
        "assert.equal(checkJsAllowed('sites', ['example.com'], 'https://notexample.com/').allowed, false);\n"
        "assert.equal(checkJsAllowed('sites', ['example.com'], 'https://other.org/').allowed, false);\n"
        "assert.equal(checkJsAllowed('sites', ['example.com'], 'file:///tmp/test.html').allowed, false);\n"
        "const rBlocked = checkJsAllowed('sites', ['example.com'], 'https://notexample.com/x');\n"
        "assert.ok(rBlocked.error.includes('notexample.com') && rBlocked.error.includes('Only on these sites'));\n"
        "// normalization: protocol, case, wildcard, leading/trailing dots, port\n"
        "assert.equal(normalizeSiteEntry('HTTPS://Example.COM/foo/bar'), 'example.com');\n"
        "assert.equal(normalizeSiteEntry('*.Example.com'), 'example.com');\n"
        "assert.equal(normalizeSiteEntry('.example.com.'), 'example.com');\n"
        "assert.equal(normalizeSiteEntry('http://localhost:3000/test'), 'localhost:3000');\n"
        "assert.equal(matchesSiteList('http://localhost:3000/app', ['localhost:3000']), true);\n"
        "assert.equal(matchesSiteList('http://localhost:4000/app', ['localhost:3000']), false);\n"
        "assert.deepEqual(normalizeSiteList(['https://Example.com/a', '*.example.com', 'localhost:3000']), ['example.com', 'localhost:3000']);\n"
        "// 3. everywhere allows eval\n"
        "assert.equal(checkJsAllowed('everywhere', [], 'https://anything.example/').allowed, true);\n"
        "// 4. migration from legacy allowJs\n"
        "assert.deepEqual(migrateJsSettings({ allowJs: true }), { jsMode: 'everywhere', jsSites: [], migrated: true });\n"
        "assert.deepEqual(migrateJsSettings({ allowJs: false }), { jsMode: 'off', jsSites: [], migrated: true });\n"
        "assert.deepEqual(migrateJsSettings({}), { jsMode: 'off', jsSites: [], migrated: false });\n"
        "assert.deepEqual(migrateJsSettings({ jsMode: 'sites', jsSites: ['https://Example.com'], allowJs: false }), { jsMode: 'sites', jsSites: ['example.com'], migrated: false });\n"
        "assert.equal(normalizeJsMode(undefined, true), 'everywhere');\n"
        "assert.equal(normalizeJsMode(undefined, false), 'off');\n"
        "console.log('js-policy-ok');\n"
    )
    r_jsp = subprocess.run(
        [node_bin, "--input-type=module", "-e", js_policy_probe],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    check("js_policy.js modes (off/sites/everywhere), host matching, and allowJs migration work in Node ESM",
          r_jsp.returncode == 0 and "js-policy-ok" in r_jsp.stdout, r_jsp.stderr)

if node_bin:
    i18n_url = pathlib.Path(os.path.join(EXT, "i18n.js")).resolve().as_uri()
    i18n_probe = (
        f"import {{ formatDuration, formatStepsCount, formatWorkedSummary }} from {json.dumps(i18n_url)};\n"
        "if (formatDuration(12) !== '12s') process.exit(2);\n"
        "if (formatDuration(65) !== '1m 05s') process.exit(3);\n"
        "if (formatStepsCount(1) !== '1 step') process.exit(4);\n"
        "if (formatStepsCount(3) !== '3 steps') process.exit(5);\n"
        "if (formatWorkedSummary(41, 3) !== 'Worked for 41s · 3 steps') process.exit(6);\n"
        "console.log('i18n-ok');\n"
    )
    r_i18n = subprocess.run(
        [node_bin, "--input-type=module", "-e", i18n_probe],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    check("i18n.js formatDuration / formatStepsCount / formatWorkedSummary work in Node ESM",
          r_i18n.returncode == 0 and "i18n-ok" in r_i18n.stdout, r_i18n.stderr)

    hubs_url = pathlib.Path(os.path.join(EXT, "hubs.js")).resolve().as_uri()
    update_probe = (
        f"import assert from 'node:assert/strict';\n"
        f"import {{ selectHubUpdate }} from {json.dumps(hubs_url)};\n"
        f"import {{ updateBannerModel }} from {json.dumps(i18n_url)};\n"
        "const remoteOnly = [\n"
        "  { address: '192.168.1.40:8765', where: 'lan', status: 'connected', extensionVersion: '0.33.0' },\n"
        "];\n"
        "const r1 = selectHubUpdate(remoteOnly, '0.32.0');\n"
        "assert.deepEqual(r1, { version: '0.33.0', source: 'remote', downloadUrl: 'http://192.168.1.40:8765/extension.zip' });\n"
        "const b1 = updateBannerModel({ updateAvailable: r1.version, updateSource: r1.source, updateDownloadUrl: r1.downloadUrl });\n"
        "assert.equal(b1.visible, true);\n"
        "assert.equal(b1.remote, true);\n"
        "assert.equal(b1.downloadUrl, 'http://192.168.1.40:8765/extension.zip');\n"
        "assert.ok(b1.message.includes('0.33.0') && b1.message.includes('Reload'));\n"
        "const localAndRemote = [\n"
        "  { address: '192.168.1.40:8765', where: 'lan', status: 'connected', extensionVersion: '0.34.0' },\n"
        "  { address: '127.0.0.1:8765', where: 'local', status: 'connected', extensionVersion: '0.33.0' },\n"
        "];\n"
        "const r2 = selectHubUpdate(localAndRemote, '0.32.0');\n"
        "assert.deepEqual(r2, { version: '0.33.0', source: 'local', downloadUrl: '' });\n"
        "const b2 = updateBannerModel({ updateAvailable: r2.version, updateSource: r2.source, updateDownloadUrl: r2.downloadUrl });\n"
        "assert.equal(b2.visible, true);\n"
        "assert.equal(b2.remote, false);\n"
        "assert.equal(b2.downloadUrl, '');\n"
        "assert.equal(b2.message, 'Update ready — press Reload');\n"
        "const loopbackOnly = [\n"
        "  { address: '127.0.0.1:8766', where: '', status: 'connected', extensionVersion: '0.33.0' },\n"
        "];\n"
        "assert.deepEqual(selectHubUpdate(loopbackOnly, '0.32.0'), { version: '0.33.0', source: 'local', downloadUrl: '' });\n"
        "const localSameRemoteNewer = [\n"
        "  { address: '127.0.0.1:8765', where: 'local', status: 'connected', extensionVersion: '0.32.0' },\n"
        "  { address: '192.168.1.40:8765', where: 'lan', status: 'connected', extensionVersion: '0.34.0' },\n"
        "];\n"
        "assert.deepEqual(selectHubUpdate(localSameRemoteNewer, '0.32.0'), { version: '', source: '', downloadUrl: '' });\n"
        "const localDownRemoteNewer = [\n"
        "  { address: '127.0.0.1:8765', where: 'local', status: 'disconnected', extensionVersion: '' },\n"
        "  { address: '192.168.1.40:8765', where: 'lan', status: 'connected', extensionVersion: '0.34.0' },\n"
        "];\n"
        "assert.deepEqual(selectHubUpdate(localDownRemoteNewer, '0.32.0'), { version: '', source: '', downloadUrl: '' });\n"
        "const noneNewer = [\n"
        "  { address: '192.168.1.40:8765', where: 'lan', status: 'disconnected', extensionVersion: '0.35.0' },\n"
        "  { address: '192.168.1.41:8765', where: 'lan', status: 'connected', extensionVersion: '0.32.0' },\n"
        "];\n"
        "assert.deepEqual(selectHubUpdate(noneNewer, '0.32.0'), { version: '', source: '', downloadUrl: '' });\n"
        "assert.equal(updateBannerModel({ updateAvailable: '' }).visible, false);\n"
        "console.log('update-banner-ok');\n"
    )
    r_upd = subprocess.run(
        [node_bin, "--input-type=module", "-e", update_probe],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    check("local vs remote hub update priority and extension.zip banner model work in Node ESM",
          r_upd.returncode == 0 and "update-banner-ok" in r_upd.stdout, r_upd.stderr)

# ── cdp.js: a page that doesn't answer (a dialog, a long script) no longer hangs an op ──
# A «Leave site?» or alert blocks the page: Runtime.enable and Runtime.evaluate never answer, and one stuck op held the
# extension's command queue, so every later op timed out after 30 s with no reason. Node, else macOS JavaScriptCore.
JSC = "/System/Library/Frameworks/JavaScriptCore.framework/Versions/A/Helpers/jsc"
js_engine = node_bin or (JSC if os.path.isfile(JSC) else None)
if js_engine:
    cdp_path = str(pathlib.Path(os.path.join(EXT, "cdp.js")).resolve())
    cdp_spec = pathlib.Path(cdp_path).as_uri() if node_bin else cdp_path  # jsc takes a path, node a file URL
    cdp_probe = (
        "const say = typeof print === 'function' ? print : console.log;\n"
        "if (typeof clearTimeout !== 'function') {  // the jsc shell has setTimeout only\n"
        "  const raw = globalThis.setTimeout, dead = new Set(); let n = 0;\n"
        "  globalThis.setTimeout = (fn, ms) => { const id = ++n; raw(() => { if (!dead.delete(id)) fn(); }, ms); return id; };\n"
        "  globalThis.clearTimeout = (id) => { dead.add(id); };\n"
        "}\n"
        "function ok(c, m) { if (!c) throw new Error('FAIL ' + m); }\n"
        "const calls = [];\n"
        "let onEvent = null, onDetach = null;\n"
        "const fire = (tabId, method, params) => onEvent({ tabId }, method, params);\n"
        "globalThis.chrome = { debugger: {\n"
        "  attach: async () => {}, detach: async () => {}, getTargets: async () => [],\n"
        "  onEvent: { addListener: (fn) => { onEvent = fn; } }, onDetach: { addListener: (fn) => { onDetach = fn; } },\n"
        "  sendCommand: (t, method, params) => {\n"
        "    calls.push([t.tabId, method, params]);\n"
        "    if (method === 'Runtime.enable') return new Promise(() => {});\n"
        "    if (method === 'Runtime.evaluate' && params.expression === 'hang') return new Promise(() => {});\n"
        "    if (method === 'Runtime.evaluate' && params.expression === 'alert') {\n"
        "      setTimeout(() => fire(t.tabId, 'Page.javascriptDialogOpening', { type: 'alert', message: 'Saved  \\n twice', url: 'https://x.test/' }), 5);\n"
        "      return new Promise(() => {});\n"
        "    }\n"
        "    if (method === 'Page.handleJavaScriptDialog') {\n"
        "      if (t.tabId === 9) return Promise.reject(new Error('No dialog is showing'));\n"
        "      setTimeout(() => fire(t.tabId, 'Page.javascriptDialogClosed', { result: params.accept }), 0);\n"
        "      return Promise.resolve({});\n"
        "    }\n"
        "    return Promise.resolve({ result: { type: 'number', value: 2 } });\n"
        "  },\n"
        "} };\n"
        f"const cdp = await import({json.dumps(cdp_spec)});\n"
        "cdp.initDebuggerListeners();\n"
        "cdp.limits.enableMs = 30; cdp.limits.commandMs = 120;\n"
        "async function fails(p) { try { await p; } catch (e) { return e; } throw new Error('FAIL no error'); }\n"
        "let t0 = Date.now();\n"
        "await cdp.ensureAttached(1);\n"
        "ok(Date.now() - t0 < 1000, 'attach gives up on a Runtime.enable that never answers');\n"
        "ok(calls[0][1] === 'Page.enable', 'Page.enable goes first, so dialog events arrive: ' + calls[0][1]);\n"
        "ok((await cdp.evaluateJs(1, '1+1')).value === 2, 'eval answers');\n"
        "t0 = Date.now();\n"
        "let e = await fails(cdp.evaluateJs(1, 'hang'));\n"
        "ok(e.code === 'page_busy' && e.message.includes(\"didn't answer Runtime.evaluate\") && Date.now() - t0 < 1000, 'a hung eval: page_busy ' + e.message);\n"
        "e = await fails(cdp.evaluateJs(1, 'hang', { timeoutMs: 40 }));\n"
        "ok(e.code === 'page_busy' && e.message.includes('in 40 ms:'), 'the caller\\'s own limit: ' + e.message);\n"
        "t0 = Date.now();\n"
        "e = await fails(cdp.evaluateJs(1, 'alert', { timeoutMs: 1500 }));\n"
        "ok(e.code === 'dialog' && Date.now() - t0 < 1000, 'an alert opened mid-command fails it at once: ' + e.code);\n"
        "ok(e.message.includes('alert dialog «Saved twice»') && e.message.includes('browser_act action \"dialog\"') && e.message.includes('new: true'), e.message);\n"
        "ok(cdp.getOpenDialog(1) && cdp.getOpenDialog(1).type === 'alert', 'the open dialog is known');\n"
        "const before = calls.length;\n"
        "e = await fails(cdp.sendCommand(1, 'Input.dispatchMouseEvent', {}));\n"
        "ok(e.code === 'dialog' && calls.length === before, 'while it is open, commands fail without reaching the page');\n"
        "const bu = cdp.dialogError(2, { type: 'beforeunload', message: '' }, 'before going to https://y.test/');\n"
        "ok(bu.code === 'dialog' && bu.message.includes('«Leave site?»') && bu.message.includes('loses its unsaved changes') && bu.message.includes('before going to https://y.test/'), bu.message);\n"
        "const ans = await cdp.handleDialog(1);\n"
        "const sent = calls.filter((c) => c[1] === 'Page.handleJavaScriptDialog').pop();\n"
        "ok(ans.type === 'alert' && sent && sent[2].accept === false && !('promptText' in sent[2]), 'dialog dismisses by default');\n"
        "ok(cdp.getOpenDialog(1) === null && (await cdp.evaluateJs(1, '1+1')).value === 2, 'after the answer the tab works again');\n"
        "fire(1, 'Page.javascriptDialogOpening', { type: 'prompt', message: 'Name?' });\n"
        "await cdp.handleDialog(1, { accept: true, text: 'Ann' });\n"
        "const sent2 = calls.filter((c) => c[1] === 'Page.handleJavaScriptDialog').pop();\n"
        "ok(sent2[2].accept === true && sent2[2].promptText === 'Ann', 'accept with a prompt answer');\n"
        "await cdp.ensureAttached(9);\n"
        "e = await fails(cdp.handleDialog(9));\n"
        "ok(e.code === 'failed' && e.message.includes('shows no dialog'), 'no dialog: ' + e.message);\n"
        "let seen = 0; const off = cdp.onDialog(() => { seen += 1; });\n"
        "fire(3, 'Page.javascriptDialogOpening', { type: 'confirm', message: 'Sure?' }); off();\n"
        "fire(4, 'Page.javascriptDialogOpening', { type: 'confirm', message: 'Sure?' });\n"
        "ok(seen === 1, 'onDialog unsubscribes');\n"
        "onDetach({ tabId: 3 }); cdp.clearTabData(4);\n"
        "ok(cdp.getOpenDialog(3) === null && cdp.getOpenDialog(4) === null, 'detach and tab cleanup forget the dialog');\n"
        "say('cdp-ok');\n"
    )
    cdp_probe_file = os.path.join(SP, "cdp_probe.mjs")
    with open(cdp_probe_file, "w", encoding="utf-8") as f:
        f.write(cdp_probe)
    r_cdp = subprocess.run([js_engine, cdp_probe_file] if node_bin else [js_engine, "-m", cdp_probe_file],
                           capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
    check(f"cdp.js: time limits, dialog tracking and answers ({'Node' if node_bin else 'JavaScriptCore'})",
          r_cdp.returncode == 0 and "cdp-ok" in r_cdp.stdout, (r_cdp.stdout + r_cdp.stderr)[-800:])
else:
    print("⏭️  no JS engine — skipping the cdp.js time-limit test")

# ── self_update.js: the unpacked extension reloads itself into a newer copy of its folder, only when idle ──
if js_engine:
    def spec_of(name: str) -> str:
        path = str(pathlib.Path(os.path.join(EXT, name)).resolve())
        return pathlib.Path(path).as_uri() if node_bin else path
    su_probe = (
        "const say = typeof print === 'function' ? print : console.log;\n"
        "function ok(c, m) { if (!c) throw new Error('FAIL ' + m); }\n"
        f"const su = await import({json.dumps(spec_of('self_update.js'))});\n"
        f"const i18n = await import({json.dumps(spec_of('i18n.js'))});\n"
        "const local = { version: '0.35.0', source: 'local', downloadUrl: '' };\n"
        "const base = { update: local, currentVersion: '0.34.0', installType: 'development', seenAt: 1000, now: 1000 + su.SETTLE_MS };\n"
        "const plan = (extra) => su.selfUpdatePlan(Object.assign({}, base, extra));\n"
        "ok(plan({}).action === 'reload', 'idle, settled, unpacked, local: reload');\n"
        "ok(plan({ now: 1000 + su.SETTLE_MS - 1 }).why === 'settle', 'a version seen a moment ago waits for the folder to settle');\n"
        "ok(plan({ busy: true }).why === 'busy' && plan({ busy: true }).action === 'wait', 'an agent command or chat turn: wait');\n"
        "ok(plan({ openViews: 1 }).why === 'open', 'its side panel or settings open: wait (a reload would close them)');\n"
        "ok(plan({ update: { version: '0.35.0', source: 'remote', downloadUrl: 'http://x/extension.zip' } }).action === 'none', 'a LAN hub: its folder is elsewhere');\n"
        "ok(plan({ installType: 'normal' }).why === 'packed', 'not unpacked: no self-reload');\n"
        "ok(plan({ tried: { from: '0.34.0', to: '0.35.0' } }).why === 'tried', 'reloaded once into the same version: never loops');\n"
        "ok(plan({ tried: { from: '0.34.0', to: '0.34.5' } }).action === 'reload', 'a newer target is tried again');\n"
        "ok(plan({ update: { version: '', source: '' } }).action === 'none', 'nothing newer: nothing to do');\n"
        "const self = i18n.updateBannerModel({ updateAvailable: '0.35.0', updateSource: 'local', selfUpdate: 'open' });\n"
        "ok(self.visible && self.message.includes('0.35.0') && self.message.includes('by itself'), 'banner: it loads by itself ' + self.message);\n"
        "const manual = i18n.updateBannerModel({ updateAvailable: '0.35.0', updateSource: 'local', selfUpdate: 'tried' });\n"
        "ok(manual.message === 'Update ready — press Reload', 'banner after a reload that did not take: press Reload');\n"
        "say('self-update-ok');\n"
    )
    su_file = os.path.join(SP, "self_update_probe.mjs")
    with open(su_file, "w", encoding="utf-8") as f:
        f.write(su_probe)
    r_su = subprocess.run([js_engine, su_file] if node_bin else [js_engine, "-m", su_file],
                          capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
    check(f"self_update.js: reload only when idle, settled, unpacked and local, never twice; banner text "
          f"({'Node' if node_bin else 'JavaScriptCore'})",
          r_su.returncode == 0 and "self-update-ok" in r_su.stdout, (r_su.stdout + r_su.stderr)[-800:])
check("background.js reloads itself through self_update.js on the 30 s alarm and after hub, op, chat and panel changes",
      "selfUpdatePlan(" in bg_src if (bg_src := read_text(os.path.join(EXT, "background.js"))) else False)
check("… it counts queued commands, asks Chrome which of its pages are open, and is told about the update afterwards",
      "queuedOps += 1" in bg_src and "chrome.runtime.getContexts" in bg_src and "chrome.management.getSelf()" in bg_src
      and "refreshLocalVersions()" in bg_src and "announceUpdate(details)" in bg_src and "scheduleSelfUpdateCheck(1500)" in bg_src)
locales_ok = all(k in json.loads(read_text(os.path.join(EXT, "_locales", lg, "messages.json")))
                 for lg in ("en", "ru") for k in ("updateSelfBanner", "notifUpdatedTitle", "notifUpdatedText"))
check("self-update strings exist in en and ru", locales_ok)

# background.js: one op per command with a deadline, so a stuck op can't hold the queue; the hub sends its limit
bg_src = read_text(os.path.join(EXT, "background.js"))
check("background.js gives each op the hub's time limit (from arrival) and says why it ran out",
      "msg.receivedAt = Date.now()" in bg_src and "Promise.race" in bg_src and "OP_DEADLINE" in bg_src
      and "stuckOpError" in bg_src and "Number(msg.timeout_ms)" in bg_src and 'case "dialog":' in bg_src
      and "err instanceof cdp.CdpError" in bg_src, "")

print("ALL OK" if ok else "FAILURES")
sys.exit(0 if ok else 1)
