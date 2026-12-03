"""Per-site chat workspaces UI (extension/site.js, sidepanel, options, chat.js, i18n, locales)."""
from __future__ import annotations

import json
import os
import pathlib
import re
import shutil
import subprocess
import sys

PLUGIN, SP = sys.argv[1], sys.argv[2]
EXT = os.path.join(PLUGIN, "skills", "browser", "extension")

ok = True


def check(name: str, cond: bool, detail: object = "") -> None:
    global ok
    ok &= bool(cond)
    print(f"{'✅' if cond else '❌'} {name}" + (f" — {str(detail)[:600]}" if not cond and detail != "" else ""))


def read_text(path: str) -> str:
    with open(path, encoding="utf-8") as f:
        return f.read()


# ── 1. site.js & static wiring ──
site_path = os.path.join(EXT, "site.js")
check("extension/site.js exists", os.path.isfile(site_path), site_path)
site_src = read_text(site_path)
check(
    "site.js is a dependency-free ES module exporting siteKey",
    "export function siteKey(" in site_src and not re.search(r"^\s*import\b", site_src, re.M),
    "unexpected imports or missing export in site.js",
)

hubs_src = read_text(os.path.join(EXT, "hubs.js"))
chat_src = read_text(os.path.join(EXT, "chat.js"))
bg_src = read_text(os.path.join(EXT, "background.js"))
sp_html = read_text(os.path.join(EXT, "sidepanel.html"))
sp_js = read_text(os.path.join(EXT, "sidepanel.js"))
opt_html = read_text(os.path.join(EXT, "options.html"))
opt_js = read_text(os.path.join(EXT, "options.js"))

check(
    "hubs.js forwards chat_sites and chat_cleared to onChatMessage",
    '"chat_sites"' in hubs_src and '"chat_cleared"' in hubs_src,
    "missing chat_sites/chat_cleared in hubs.js",
)
check(
    "chat.js supports sites_root, requestSites, clearSite, clearSites, chat_sites, chat_cleared",
    all(tok in chat_src for tok in (
        "sites_root",
        "requestSites",
        "clearSite",
        "clearSites",
        'op: "sites"',
        'op: "clear_site"',
        'op: "clear_sites"',
        'msg.type === "chat_sites"',
        'msg.type === "chat_cleared"',
    )),
    "missing protocol support in chat.js",
)
check(
    "background.js relays chatSites, chatClearSite, chatClearSites",
    all(tok in bg_src for tok in (
        'msg.type === "chatSites"',
        'msg.type === "chatClearSite"',
        'msg.type === "chatClearSites"',
    )),
    "missing relay handlers in background.js",
)
check(
    "sidepanel wires per-site default workspace, Projects optgroup, storage persistence, clear menu & confirm modal, history site labels",
    'id="menuClearSite"' in sp_html
    and 'id="confirmModal"' in sp_html
    and 'from "./site.js"' in sp_js
    and 'value = "site"' in sp_js
    and 'createElement("optgroup")' in sp_js
    and "siteWorkspaces" in sp_js
    and "chrome.storage.local" in sp_js
    and "chatClearSite" in sp_js
    and "history-item-site" in sp_js,
    "missing sidepanel per-site wiring",
)
check(
    "options page wires Sites & conversations section, per-hub clear/clear-all, offline & empty states, and 3 demo sites",
    'data-section="sites"' in opt_html
    and 'id="sec-sites"' in opt_html
    and 'id="hubSitesList"' in opt_html
    and 'id="confirmModal"' in opt_html
    and "chatSites" in opt_js
    and "chatClearSite" in opt_js
    and "chatClearSites" in opt_js
    and "sitesHubOffline" in opt_js
    and "sitesEmpty" in opt_js
    and "formatClearedSummary" in opt_js
    and "DEMO_SITES" in opt_js,
    "missing options Sites & conversations wiring",
)

# ── 2. Locales coverage for all new per-site keys ──
en_loc = json.loads(read_text(os.path.join(EXT, "_locales", "en", "messages.json")))
ru_loc = json.loads(read_text(os.path.join(EXT, "_locales", "ru", "messages.json")))

required_keys = (
    "workspaceThisSite",
    "workspaceProjectsGroup",
    "menuClearSite",
    "clearSiteConfirmTitle",
    "clearSiteConfirmBody",
    "clearAllSitesConfirmTitle",
    "clearAllSitesConfirmBody",
    "cancelButton",
    "clearButton",
    "clearAllButton",
    "navSites",
    "sitesSectionDesc",
    "sitesEmpty",
    "sitesHubOffline",
    "sitesLoading",
    "sitesNoHubs",
    "convCountOne",
    "convCountFew",
    "convCountMany",
    "decimalSep",
    "sizeBytes",
    "sizeKB",
    "sizeMB",
    "sizeGB",
    "relJustNow",
    "relMinOne",
    "relMinFew",
    "relMinMany",
    "relHourOne",
    "relHourFew",
    "relHourMany",
    "relDayOne",
    "relDayFew",
    "relDayMany",
    "clearedSummaryOne",
    "clearedSummaryFew",
    "clearedSummaryMany",
    "clearedKept",
)
missing_en = [k for k in required_keys if not str((en_loc.get(k) or {}).get("message", "")).strip()]
missing_ru = [k for k in required_keys if not str((ru_loc.get(k) or {}).get("message", "")).strip()]
check(
    "all new per-site i18n keys exist in both en and ru locales",
    not missing_en and not missing_ru,
    {"missing_en": missing_en, "missing_ru": missing_ru},
)

# ── 3. Node ESM runtime tests (siteKey spec examples, i18n formatters, chat.js protocol) ──
node_bin = shutil.which("node")
if node_bin:
    site_url = pathlib.Path(site_path).resolve().as_uri()
    site_probe = (
        f"import {{ siteKey }} from {json.dumps(site_url)};\n"
        "const cases = [\n"
        "  ['https://www.Example.com:8443/a', 'example.com'],\n"
        "  ['http://127.0.0.1:8799/', '127.0.0.1'],\n"
        "  ['http://127.0.0.1:3000/foo', '127.0.0.1'],\n"
        "  ['http://localhost:3000/', 'localhost'],\n"
        "  ['http://[::1]:3000/', 'ipv6---1'],\n"
        "  ['http://[fe80::1]/', 'ipv6-fe80--1'],\n"
        "  ['file:///C:/a.html', 'local-files'],\n"
        "  ['chrome://extensions', 'other'],\n"
        "  ['about:blank', 'other'],\n"
        "  ['', 'other'],\n"
        "  ['not a url', 'other'],\n"
        "  [null, 'other'],\n"
        "  ['https://www.www.example.com/', 'www.example.com'],\n"
        "  ['wss://Sub.Example.org:9000/ws', 'sub.example.org'],\n"
        "  ['ftp://files.example.org/pub', 'files.example.org'],\n"
        "];\n"
        "for (const [inp, exp] of cases) {\n"
        "  const got = siteKey(inp);\n"
        "  if (got !== exp) {\n"
        "    console.error(`siteKey(${JSON.stringify(inp)}) = ${JSON.stringify(got)}, want ${JSON.stringify(exp)}`);\n"
        "    process.exit(2);\n"
        "  }\n"
        "}\n"
        "const idn = siteKey('https://мойсайт.рф/');\n"
        "if (!idn.startsWith('xn--') || !idn.includes('.xn--')) {\n"
        "  console.error(`IDN punycode failed: ${idn}`);\n"
        "  process.exit(3);\n"
        "}\n"
        "const longHost = 'a'.repeat(120) + '.example.com';\n"
        "const longKey = siteKey(`https://${longHost}/`);\n"
        "if (longKey.length > 100 || /^[.-]|[.-]$/.test(longKey)) {\n"
        "  console.error(`long key invalid: len=${longKey.length} val=${longKey}`);\n"
        "  process.exit(4);\n"
        "}\n"
        "console.log('site-ok');\n"
    )
    r_site = subprocess.run(
        [node_bin, "--input-type=module", "-e", site_probe],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    check(
        "site.js siteKey(url) matches all spec examples and edge cases in Node ESM",
        r_site.returncode == 0 and "site-ok" in r_site.stdout,
        (r_site.stdout + "\n" + r_site.stderr).strip(),
    )

    i18n_url = pathlib.Path(os.path.join(EXT, "i18n.js")).resolve().as_uri()
    ru_json_path = pathlib.Path(os.path.join(EXT, "_locales", "ru", "messages.json")).resolve()
    i18n_probe = (
        "import fs from 'node:fs';\n"
        f"import {{ formatBytes, formatClearedSummary, formatConversationsCount, formatRelativeTime, pluralForm }} from {json.dumps(i18n_url)};\n"
        "if (formatConversationsCount(1) !== '1 conversation') process.exit(2);\n"
        "if (formatConversationsCount(4) !== '4 conversations') process.exit(3);\n"
        "if (formatBytes(512) !== '512 B') process.exit(4);\n"
        "if (formatBytes(1258291) !== '1.2 MB') process.exit(5);\n"
        "const now = 1700000000000;\n"
        "if (formatRelativeTime(now / 1000 - 3 * 86400, now) !== '3 days ago') process.exit(6);\n"
        "if (formatClearedSummary({ conversations_deleted: 4, bytes_freed: 1258291 }) !== 'Removed 4 conversations · freed 1.2 MB') process.exit(7);\n"
        # Now test Russian locale pluralization & decimal comma via mocked chrome.i18n
        f"const ru = JSON.parse(fs.readFileSync({json.dumps(str(ru_json_path))}, 'utf8'));\n"
        "globalThis.chrome = {\n"
        "  i18n: {\n"
        "    getMessage(key, subs) {\n"
        "      const entry = ru[key];\n"
        "      if (!entry) return '';\n"
        "      let out = entry.message;\n"
        "      const arr = Array.isArray(subs) ? subs : (subs != null ? [subs] : []);\n"
        "      if (entry.placeholders) {\n"
        "        for (const [pname, pdef] of Object.entries(entry.placeholders)) {\n"
        "          const m = /^\\$(\\d+)$/.exec(pdef.content || '');\n"
        "          const val = m && arr[Number(m[1]) - 1] !== undefined ? String(arr[Number(m[1]) - 1]) : '';\n"
        "          out = out.replace(new RegExp('\\\\$' + pname.toUpperCase() + '\\\\$', 'g'), val);\n"
        "        }\n"
        "      }\n"
        "      return out;\n"
        "    },\n"
        "  },\n"
        "};\n"
        "if (formatConversationsCount(1) !== '1 разговор') process.exit(10);\n"
        "if (formatConversationsCount(3) !== '3 разговора') process.exit(11);\n"
        "if (formatConversationsCount(5) !== '5 разговоров') process.exit(12);\n"
        "if (formatConversationsCount(21) !== '21 разговор') process.exit(13);\n"
        "if (formatConversationsCount(11) !== '11 разговоров') process.exit(14);\n"
        "if (formatBytes(1258291) !== '1,2 МБ') process.exit(15);\n"
        "if (formatRelativeTime(now / 1000 - 3 * 86400, now) !== '3 дня назад') process.exit(16);\n"
        "if (formatClearedSummary({ conversations_deleted: 4, bytes_freed: 1258291 }) !== 'Удалено 4 разговора · освобождено 1,2 МБ') process.exit(17);\n"
        "if (formatClearedSummary({ conversations_deleted: 1, bytes_freed: 4096 }) !== 'Удалён 1 разговор · освобождено 4 КБ') process.exit(18);\n"
        "if (formatClearedSummary({ conversations_deleted: 5, bytes_freed: 0 }) !== 'Удалено 5 разговоров · освобождено 0 Б') process.exit(19);\n"
        "console.log('i18n-sites-ok');\n"
    )
    r_i18n = subprocess.run(
        [node_bin, "--input-type=module", "-e", i18n_probe],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    check(
        "i18n.js site formatters (en & ru plurals, KB/MB, relative time, cleared summary) work in Node ESM",
        r_i18n.returncode == 0 and "i18n-sites-ok" in r_i18n.stdout,
        (r_i18n.stdout + "\n" + r_i18n.stderr).strip(),
    )

    chat_url = pathlib.Path(os.path.join(EXT, "chat.js")).resolve().as_uri()
    chat_probe = (
        f"import {{ createChatManager }} from {json.dumps(chat_url)};\n"
        "const sent = [];\n"
        "const updates = [];\n"
        "const cm = createChatManager({\n"
        "  sendToHub(hubId, obj) { sent.push({ hubId, obj }); return true; },\n"
        "  onUpdate(ev) { updates.push(ev); },\n"
        "});\n"
        "cm.requestSites('h1');\n"
        "cm.clearSite('h1', 'example.com');\n"
        "cm.clearSites('h1');\n"
        "if (sent[0].obj.op !== 'sites') process.exit(2);\n"
        "if (sent[1].obj.op !== 'clear_site' || sent[1].obj.site !== 'example.com') process.exit(3);\n"
        "if (sent[2].obj.op !== 'clear_sites') process.exit(4);\n"
        "cm.handleHubMessage('h1', { type: 'chat_meta', sites_root: '/tmp/sites', workspaces: [], models: [] });\n"
        "cm.handleHubMessage('h1', { type: 'chat_sites', root: '/tmp/sites', sites: [{ site: 'example.com', threads: 2, conversations: 2, bytes: 1024, last_used: 1700000000 }] });\n"
        "cm.handleHubMessage('h1', { type: 'chat_event', thread: 't1', event: 'started', workspace: '/tmp/sites/example.com', site: 'example.com' });\n"
        "const snap1 = cm.getSnapshot('h1');\n"
        "if (snap1.meta.sites_root !== '/tmp/sites') process.exit(5);\n"
        "if (!snap1.sites || snap1.sites.sites.length !== 1) process.exit(6);\n"
        "if (snap1.conversations['h1::t1'].site !== 'example.com') process.exit(7);\n"
        "cm.handleHubMessage('h1', { type: 'chat_cleared', site: 'example.com', threads_removed: 2, conversations_deleted: 2, conversations_kept: 0, bytes_freed: 1024 });\n"
        "const snap2 = cm.getSnapshot('h1');\n"
        "if (snap2.conversations['h1::t1']) process.exit(8);\n"
        "const lastUpd = updates[updates.length - 1];\n"
        "if (lastUpd.kind !== 'cleared' || lastUpd.conversations_deleted !== 2 || lastUpd.bytes_freed !== 1024) process.exit(9);\n"
        "console.log('chat-sites-ok');\n"
    )
    r_chat = subprocess.run(
        [node_bin, "--input-type=module", "-e", chat_probe],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    check(
        "chat.js handles sites_root, sites, clear_site, clear_sites, chat_sites, and chat_cleared in Node ESM",
        r_chat.returncode == 0 and "chat-sites-ok" in r_chat.stdout,
        (r_chat.stdout + "\n" + r_chat.stderr).strip(),
    )
else:
    print("⏭️  node not in PATH — skipping Node ESM runtime tests")

print("ALL OK" if ok else "FAILURES")
sys.exit(0 if ok else 1)
