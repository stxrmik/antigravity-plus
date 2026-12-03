"""Tests for browser tab access policy, per-tab session grants, chat auto-grant, UI, locales, and hub passthrough."""
from __future__ import annotations

import importlib.util
import json
import os
import re
import sys

PLUGIN, SP = sys.argv[1], sys.argv[2]
EXT = os.path.join(PLUGIN, "skills", "browser", "extension")
SCRIPTS = os.path.join(PLUGIN, "skills", "browser", "scripts")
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
sp_html = read_text(os.path.join(EXT, "sidepanel.html"))
sp_js = read_text(os.path.join(EXT, "sidepanel.js"))
i18n_js = read_text(os.path.join(EXT, "i18n.js"))
en_loc = json.loads(read_text(os.path.join(EXT, "_locales", "en", "messages.json")))
ru_loc = json.loads(read_text(os.path.join(EXT, "_locales", "ru", "messages.json")))
skill_src = read_text(SKILL_MD)

# ── 1. background.js: state, migration, session grants, policy, actionable errors, state frame ──
check(
    "background.js defaults tabAccess='agent' and allowChatTab=true (replaces state.onlyGroup)",
    re.search(r'\btabAccess\s*:\s*"agent"', bg_src) is not None
    and re.search(r"\ballowChatTab\s*:\s*true", bg_src) is not None
    and "state.onlyGroup" not in bg_src,
)
check(
    "background.js migrates stored.onlyGroup === false to tabAccess = 'all'",
    'stored.onlyGroup === false' in bg_src
    and 'state.tabAccess = "all"' in bg_src
    and '"tabAccess"' in bg_src
    and '"allowChatTab"' in bg_src,
)
check(
    "background.js stores allowedTabs in chrome.storage.session keyed by tab id and drops on tab close",
    "const allowedTabs = new Set()" in bg_src
    and "serializeAllowedTabs" in bg_src
    and "allowedTabs: serializeAllowedTabs()" in bg_src
    and "allowedTabs.delete(tabId)" in bg_src,
)
check(
    "background.js state frame reports tab_access, allowed_tabs, and derived all_tabs",
    'tab_access: state.tabAccess === "all" ? "all" : "agent"' in bg_src
    and "allowed_tabs: Array.from(allowedTabs)" in bg_src
    and 'all_tabs: state.tabAccess === "all"' in bg_src,
)
check(
    "isTabAllowedByPolicy and ensureTabAllowed enforce restricted/paused even in 'all' mode and allow allowedTabs",
    "if (isRestrictedUrl(url)) return false;" in bg_src
    and 'if (state.tabAccess === "all") return true;' in bg_src
    and "if (allowedTabs.has(tab.id)) return true;" in bg_src
    and "if (pausedTabs.has(tab.id))" in bg_src
    and "side panel … → Let agents use this tab" in bg_src
    and "all tabs in the extension's Permissions" in bg_src,
)
check(
    "chatSend grants context.tabId when allowChatTab is enabled and sets ctx.tabAllowed",
    'msg.type === "chatSend"' in bg_src
    and "if (state.allowChatTab && Number.isFinite(tabId) && !isRestrictedUrl(url))" in bg_src
    and "allowedTabs.add(tabId)" in bg_src
    and "ctx.tabAllowed = tabAccessible" in bg_src,
)
check(
    "background.js handles setTabAllowed and listTabsForAccess messages",
    'msg.type === "setTabAllowed"' in bg_src
    and 'msg.type === "listTabsForAccess"' in bg_src,
)

# ── 2. options UI ──
m_perm = re.search(r'<section id="sec-permissions"([\s\S]*?)</section>', opt_html)
perm_html = m_perm.group(1) if m_perm else ""
check(
    "options.html replaces toggleOnlyGroup with tabAccessPicker, toggleAllowChatTab, and Allowed tabs card",
    "toggleOnlyGroup" not in opt_html
    and 'id="tabAccessPicker"' in perm_html
    and 'data-tab-access="agent"' in perm_html
    and 'data-tab-access="all"' in perm_html
    and 'id="toggleAllowChatTab"' in perm_html
    and 'id="allowedTabsList"' in perm_html
    and 'id="allowTabBtn"' in perm_html
    and 'id="tabPicker"' in perm_html,
)
check(
    "options.js wires tabAccess, allowChatTab, allowed tabs list, open-tab picker, and demo data",
    "toggleOnlyGroup" not in opt_js
    and "renderTabAccessPicker" in opt_js
    and "renderAllowedTabs" in opt_js
    and "renderOpenTabsPicker" in opt_js
    and 'type: "updateSettings", tabAccess:' in opt_js
    and 'type: "updateSettings", allowChatTab:' in opt_js
    and 'type: "setTabAllowed"' in opt_js
    and 'type: "listTabsForAccess"' in opt_js
    and "DEMO_ALLOWED_TABS" in opt_js,
)

# ── 3. sidepanel UI ──
check(
    "sidepanel.html adds menuAllowTab menuitemcheckbox in #moreMenu",
    'id="menuAllowTab"' in sp_html
    and 'role="menuitemcheckbox"' in sp_html
    and 'data-i18n="menuAllowTab"' in sp_html,
)
check(
    "sidepanel.js updates and toggles menuAllowTab via setTabAllowed",
    "renderAllowTabMenuItem" in sp_js
    and 'type: "setTabAllowed"' in sp_js
    and 'extState.tabAccess === "all"' in sp_js,
)

# ── 4. Locales & i18n.js ──
check(
    "unused toggleOnlyGroup keys are removed from en and ru locales",
    "toggleOnlyGroup" not in en_loc
    and "toggleOnlyGroupDesc" not in en_loc
    and "toggleOnlyGroup" not in ru_loc
    and "toggleOnlyGroupDesc" not in ru_loc,
)
en_expected = {
    "tabAccessLabel": "Which tabs agents may use",
    "tabAccessAgent": "Agent tabs, allowed tabs and sites",
    "tabAccessAll": "All tabs",
    "toggleAllowChatTab": "Allow the tab you ask from in the chat",
    "allowTabButton": "Allow a tab…",
    "removeTabButton": "Remove",
    "menuAllowTab": "Let agents use this tab",
}
ru_expected = {
    "tabAccessLabel": "Доступ агентов к вкладкам",
    "tabAccessAgent": "Вкладки агента, разрешённые вкладки и сайты",
    "tabAccessAll": "Все вкладки",
    "toggleAllowChatTab": "Разрешать вкладку, из которой вы спрашиваете в чате",
    "allowTabButton": "Разрешить вкладку…",
    "removeTabButton": "Убрать",
    "menuAllowTab": "Разрешить агентам эту вкладку",
}
check(
    "en locale has exact tab access strings",
    all((en_loc.get(k) or {}).get("message") == v for k, v in en_expected.items()),
    {k: (en_loc.get(k) or {}).get("message") for k in en_expected},
)
check(
    "ru locale has exact tab access strings",
    all((ru_loc.get(k) or {}).get("message") == v for k, v in ru_expected.items()),
    {k: (ru_loc.get(k) or {}).get("message") for k in ru_expected},
)
check(
    "i18n.js includes fallback strings for all new tab access keys",
    all(k in i18n_js for k in en_expected),
)

# ── 5. SKILL.md ──
check(
    "SKILL.md documents tab access setting, per-tab toggle, and chat tab auto-grant",
    "Which tabs agents may use" in skill_src
    and "Let agents use this tab" in skill_src
    and "Allow the tab you ask from in the chat" in skill_src,
)

# ── 6. Python hub passthrough & chat context block ──
sys.path.insert(0, SCRIPTS)
spec_b = importlib.util.spec_from_file_location("browser_mod", os.path.join(SCRIPTS, "browser.py"))
browser_mod = importlib.util.module_from_spec(spec_b)
spec_b.loader.exec_module(browser_mod)

spec_c = importlib.util.spec_from_file_location("agchat_mod", os.path.join(SCRIPTS, "agchat.py"))
agchat_mod = importlib.util.module_from_spec(spec_c)
spec_c.loader.exec_module(agchat_mod)

hub = browser_mod.BrowserHub.__new__(browser_mod.BrowserHub)
import threading
hub.lock = threading.Lock()
hub.paired = {}
sess = browser_mod.BrowserSession.__new__(browser_mod.BrowserSession)
sess.id = "b1"
sess.name = "Chrome"
sess.last_seen = 0.0
sess.state = {"allowed": True, "tab_access": "agent", "allowed_tabs": [], "all_tabs": False, "allow_js": False}
hub.update_state(sess, {"tab_access": "all", "allowed_tabs": [12, 34], "allowed": True, "allow_js": False})
check(
    "browser.py update_state passes through tab_access and allowed_tabs and derives all_tabs",
    sess.state["tab_access"] == "all"
    and sess.state["allowed_tabs"] == [12, 34]
    and sess.state["all_tabs"] is True,
    sess.state,
)

ctx_denied = agchat_mod.build_context_block(
    {"id": "b1", "where": "local", "name": "Chrome"},
    {"tabId": 99, "url": "https://github.com/org/repo", "title": "Repo", "tabAllowed": False},
)
ctx_allowed = agchat_mod.build_context_block(
    {"id": "b1", "where": "local", "name": "Chrome"},
    {"tabId": 99, "url": "https://github.com/org/repo", "title": "Repo", "tabAllowed": True},
)
check(
    "agchat.build_context_block does not promise browser_page/browser_act when tabAllowed is False",
    "browser_page" not in ctx_denied
    and "browser_act" not in ctx_denied
    and "Let agents use this tab" in ctx_denied,
    ctx_denied,
)
check(
    "agchat.build_context_block keeps tool hint when tabAllowed is True",
    'browser="b1" tab=99' in ctx_allowed and "browser_page" in ctx_allowed,
    ctx_allowed,
)

print("ALL OK" if ok else "FAILURES")
sys.exit(0 if ok else 1)
