"""Static checks for browser extension current-window tab mode (openMode setting, options UI, locales, SKILL.md)."""
from __future__ import annotations

import json
import os
import re
import sys

PLUGIN, SP = sys.argv[1], sys.argv[2]
EXT = os.path.join(PLUGIN, "skills", "browser", "extension")
SKILL_MD = os.path.join(PLUGIN, "skills", "browser", "SKILL.md")

ok = True


def check(name: str, cond: bool, detail: object = "") -> None:
    global ok
    ok &= bool(cond)
    print(f"{'✅' if cond else '❌'} {name}" + (f" — {str(detail)[:600]}" if not cond and detail != "" else ""))


def read_text(path: str) -> str:
    with open(path, encoding="utf-8") as f:
        return f.read()


bg_src = read_text(os.path.join(EXT, "background.js"))
opt_html = read_text(os.path.join(EXT, "options.html"))
opt_js = read_text(os.path.join(EXT, "options.js"))
i18n_js = read_text(os.path.join(EXT, "i18n.js"))
en_loc = json.loads(read_text(os.path.join(EXT, "_locales", "en", "messages.json")))
ru_loc = json.loads(read_text(os.path.join(EXT, "_locales", "ru", "messages.json")))
skill_src = read_text(SKILL_MD)

# ── 1. background.js: openMode state, persistence, updateSettings ──
check(
    "background.js defaults state.openMode to 'tab'",
    re.search(r'\bopenMode\s*:\s*"tab"', bg_src) is not None,
)
check(
    "background.js loads and saves openMode in chrome.storage.local",
    '"openMode"' in bg_src
    and 'stored.openMode === "window" ? "window" : "tab"' in bg_src
    and "openMode: state.openMode" in bg_src,
)
check(
    "background.js updates openMode via updateSettings",
    'msg.openMode === "tab" || msg.openMode === "window"' in bg_src,
)

# ── 2. background.js: tab mode window resolution & open op ──
check(
    "getActiveChatWindowId resolves normal window from activeChatTabs",
    "async function getActiveChatWindowId()" in bg_src
    and "activeChatTabs" in bg_src
    and 'win.type === "normal"' in bg_src,
)
check(
    "getTargetWindowForTabMode checks chat window, last-focused normal window, all normal windows, then creates normal window",
    "function getTargetWindowForTabMode(focus)" in bg_src
    and "async function targetWindowForTabMode(focus)" in bg_src
    and "getActiveChatWindowId()" in bg_src
    and 'chrome.windows.getLastFocused({ windowTypes: ["normal"] })' in bg_src
    and 'chrome.windows.getAll({ windowTypes: ["normal"] })' in bg_src
    and 'chrome.windows.create({' in bg_src,
)

m_open = re.search(r'case\s+"open"\s*:\s*\{([\s\S]*?)\n    case\s+"close"', bg_src)
open_body = m_open.group(1) if m_open else ""
check("case 'open' found in background.js", bool(open_body))
check(
    "open branches on state.openMode === 'window' vs tab mode",
    'state.openMode === "window"' in open_body
    and "getOrCreateAgentWindow(focus)" in open_body
    and "getTargetWindowForTabMode(focus)" in open_body,
)
check(
    "open works in a background tab: a new tab is active only with focus (or in the agent window the user isn't in), "
    "navigation never activates, and only focus raises the window",
    "active: focus || showInAgentWindow" in open_body
    and "showInAgentWindow = Boolean(win && !win.focused)" in open_body
    and "...(focus ? { active: true } : {})" in open_body
    and "if (focus && tab.windowId != null)" in open_body
    and open_body.count("focused: true") == 1
    and "makeActive" not in open_body and "shouldActivate" not in open_body,
)
check(
    "open reuses the agent's own tab (or, for an unknown caller, lastAgentTabId unless another agent works there) "
    "and groups only [tab.id] into Antigravity group",
    "owner ? agentTabs.lastTab(owner) : state.lastAgentTabId" in open_body
    and 'agentTabs.claimedByOther(reuseId, "")' in open_body
    and "!args.newTab && !route.newTab" in open_body
    and "ensureInAntigravityGroup(tab)" in open_body
    and "rememberAgentTab(finalTab.id, owner)" in open_body,
)

m_group = re.search(r"async function groupIntoAntigravity\(tab\)\s*\{([\s\S]*?)\n\}", bg_src)
group_body = m_group.group(1) if m_group else ""
check(
    "ensureInAntigravityGroup scopes group lookup to tab.windowId and only groups [tab.id]",
    "windowId: tab.windowId" in group_body
    and "tabIds: [tab.id]" in group_body,
)

# ── 3. options.html / options.js / i18n.js ──
m_perm = re.search(r'<section id="sec-permissions"([\s\S]*?)</section>', opt_html)
perm_html = m_perm.group(1) if m_perm else ""
check(
    "options.html places openModePicker inside Permissions section with tab and window options",
    'id="openModePicker"' in perm_html
    and 'data-open-mode="tab"' in perm_html
    and 'data-open-mode="window"' in perm_html
    and 'data-i18n="openModeLabel"' in perm_html
    and 'data-i18n="openModeTab"' in perm_html
    and 'data-i18n="openModeWindow"' in perm_html,
)
check(
    "options.js renders and saves openMode setting",
    'openMode: "tab"' in opt_js
    and "renderOpenModePicker" in opt_js
    and 'type: "updateSettings", openMode:' in opt_js,
)
check(
    "i18n.js provides English fallback strings for openMode",
    all(k in i18n_js for k in ("openModeLabel", "openModeDesc", "openModeTab", "openModeWindow")),
)

# ── 4. Locales (en & ru) ──
check(
    "en locale has exact openMode labels and non-empty description",
    (en_loc.get("openModeLabel") or {}).get("message") == "Where agents open pages"
    and (en_loc.get("openModeTab") or {}).get("message") == "A tab in the current window"
    and (en_loc.get("openModeWindow") or {}).get("message") == "In a separate window"
    and bool((en_loc.get("openModeDesc") or {}).get("message", "").strip()),
    {k: en_loc.get(k) for k in ("openModeLabel", "openModeTab", "openModeWindow", "openModeDesc")},
)
check(
    "ru locale has exact openMode labels and non-empty description",
    (ru_loc.get("openModeLabel") or {}).get("message") == "Где агенты открывают страницы"
    and (ru_loc.get("openModeTab") or {}).get("message") == "Вкладкой в текущем окне"
    and (ru_loc.get("openModeWindow") or {}).get("message") == "В отдельном окне"
    and bool((ru_loc.get("openModeDesc") or {}).get("message", "").strip()),
    {k: ru_loc.get(k) for k in ("openModeLabel", "openModeTab", "openModeWindow", "openModeDesc")},
)

# ── 5. SKILL.md ──
check(
    "SKILL.md documents current-window tab default and Where agents open pages setting",
    "Where agents open pages" in skill_src and "Antigravity" in skill_src,
)

print("ALL OK" if ok else "FAILURES")
sys.exit(0 if ok else 1)
