"""After an install, Antigravity Desktop must see the MCP tools the new version lists: it keeps the plugin's MCP server
it started (and the tool list it read then), so install.py restarts just ours with RefreshMcpServers when that list,
the plugin version or the server's code differ. A fake language server stands in for Antigravity."""
from __future__ import annotations

import json
import os
import shutil
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PLUGIN, SP = sys.argv[1], sys.argv[2]
REPO = os.path.dirname(os.path.abspath(PLUGIN))
SERVICE = "/exa.language_server_pb.LanguageServerService/"
TOKEN = "test-csrf-token"

ok = True


def check(name: str, cond: bool, detail: object = "") -> None:
    global ok
    ok &= bool(cond)
    print(f"{'✅' if cond else '❌'} {name}" + (f" — {str(detail)[:600]}" if not cond and detail != "" else ""))


FAKE = {"servers": [], "calls": [], "refresh_to": None}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_args) -> None:
        pass

    def do_POST(self) -> None:  # noqa: N802
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
        method = self.path[len(SERVICE):] if self.path.startswith(SERVICE) else ""
        if self.headers.get("x-codeium-csrf-token") != TOKEN:
            self.send_response(401)
            self.end_headers()
            return
        FAKE["calls"].append((method, body))
        if method == "GetMcpServerStates":
            out = {"states": [{"status": "MCP_SERVER_STATUS_READY",
                               "spec": {"serverName": name, "pluginVersion": version},
                               "tools": [{"name": t} for t in sorted(tools)]}
                              for name, version, tools in FAKE["servers"]]}
        elif method == "RefreshMcpServers":
            if FAKE["refresh_to"] is not None:
                FAKE["servers"] = [s if s[0] != body.get("serverName") else FAKE["refresh_to"] for s in FAKE["servers"]]
            out = {}
        else:
            out = {}
        data = json.dumps(out).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
threading.Thread(target=server.serve_forever, daemon=True).start()
os.environ["ANTIGRAVITY_LS_ADDRESS"] = f"127.0.0.1:{server.server_address[1]}"
os.environ["ANTIGRAVITY_CSRF_TOKEN"] = TOKEN
os.environ.pop("AGP_UPDATE_PANEL", None)  # the runner turns it off for every test; this one fakes Antigravity

sys.path.insert(0, REPO)
import install  # noqa: E402

dest = os.path.join(SP, "plugin")
shutil.copytree(PLUGIN, dest, ignore=shutil.ignore_patterns("__pycache__"))
install.DEST = dest
version = install.version_of(dest)
want = install.installed_mcp_tools()
check("the installed server lists the browser tools among its tools",
      {"browser_list", "browser_page", "browser_act", "lsp_def"} <= want and len(want) >= 20, sorted(want))
fp = install.mcp_fingerprint()
check("the fingerprint is the server's code", bool(fp) and fp == install.mcp_fingerprint())


def refreshes() -> list:
    return [b for m, b in FAKE["calls"] if m == "RefreshMcpServers"]


# 1. Antigravity runs the old server: fewer tools, older version → restart just ours, report the new count
FAKE.update(servers=[("antigravity-plus_tools", "0.31.0", {"lsp_def", "git_state"}), ("other_mcp", "1.0", {"x"})],
            calls=[], refresh_to=("antigravity-plus_tools", version, set(want)))
said = install.refresh_mcp(fp, "en")
check("a stale server is restarted by name", refreshes() == [{"serverName": "antigravity-plus_tools"}], FAKE["calls"])
check("…and the install says how many tools it has now", said == f"MCP server restarted in Antigravity: {len(want)} tools", said)
said_ru = install.UI_TEXT["ru"]["mcp_restarted"].format(n=len(want))
check("the Russian line exists too", "MCP-сервер перезапущен" in said_ru, said_ru)

# 2. Up to date: same tools, same version, same code → nothing is touched
FAKE.update(servers=[("antigravity-plus_tools", version, set(want))], calls=[], refresh_to=None)
said = install.refresh_mcp(fp, "en")
check("an up-to-date server is left alone", said == "" and not refreshes(), (said, FAKE["calls"]))

# 3. Same tools and version, but the server's code changed (a reinstall of a fixed release) → restart
FAKE.update(servers=[("antigravity-plus_tools", version, set(want))], calls=[],
            refresh_to=("antigravity-plus_tools", version, set(want)))
said = install.refresh_mcp("an-older-server", "en")
check("changed server code restarts it", len(refreshes()) == 1 and "restarted" in said, (said, FAKE["calls"]))

# 4. Antigravity hasn't loaded our server (first install): it will start it fresh — no call
FAKE.update(servers=[("other_mcp", "1.0", {"x"})], calls=[], refresh_to=None)
said = install.refresh_mcp(fp, "en")
check("a server Antigravity doesn't run yet is left alone", said == "" and not refreshes(), (said, FAKE["calls"]))

# 5. The restart never shows the new tools → a hint, not a failed install
FAKE.update(servers=[("antigravity-plus_tools", "0.31.0", {"lsp_def"})], calls=[], refresh_to=None)
install.time.sleep = lambda _s: None  # don't wait 20 s for nothing
said = install.refresh_mcp(fp, "en")
check("a restart that doesn't take says to restart Antigravity", "restart Antigravity" in said and len(refreshes()) == 1, said)

# 6. Tests and other runs that must not touch a running Antigravity
os.environ["AGP_UPDATE_PANEL"] = "off"
FAKE.update(servers=[("antigravity-plus_tools", "0.31.0", {"lsp_def"})], calls=[])
check("AGP_UPDATE_PANEL=off: no calls at all", install.refresh_mcp(fp, "en") == "" and not FAKE["calls"], FAKE["calls"])

# 7. doctor reads the same list, to warn when Antigravity's copy is stale
sys.path.insert(0, os.path.join(dest, "skills", "doctor", "scripts"))
import doctor  # noqa: E402
check("doctor knows the tools this install lists", doctor.listed_mcp_tools() == want, sorted(doctor.listed_mcp_tools() ^ want))
with open(os.path.join(dest, "skills", "doctor", "scripts", "doctor.py"), encoding="utf-8") as f:
    check("doctor warns about tools Antigravity doesn't know", "Antigravity не знает" in f.read())

server.shutdown()
print("ALL OK" if ok else "FAILURES")
sys.exit(0 if ok else 1)
