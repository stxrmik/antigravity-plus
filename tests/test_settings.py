"""/settings: show works on a fresh setup; MCP servers are added, listed and removed, with secrets taken from .env
and never printed (the language server reload is stubbed out)."""
import contextlib, io, json, os, sys
PLUGIN, SP = sys.argv[1], sys.argv[2]
sys.path.insert(0, os.path.join(PLUGIN, "skills", "settings", "scripts"))
import settings
ok = True
def check(name, cond, got=""):
    global ok; ok &= bool(cond)
    print(f"{'✅' if cond else '❌'} {name}" + ("" if cond else f" → {str(got)[:300]}"))
def run(*argv):
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = settings.main(list(argv))
    return code, out.getvalue()

settings.MCP_FILE = os.path.join(SP, "mcp_config.json")
settings.reload_mcp = lambda name: "(reload skipped in tests)"
ws = os.path.join(SP, "ws"); os.makedirs(ws)
open(os.path.join(ws, ".env"), "w").write("GITHUB_TOKEN=secret-value-123\n")

code, out = run("show", "--workspace", ws)
check("show works on a fresh setup", code == 0 and "## MCP servers" in out and "## Git" in out, out)
code, out = run("mcp", "add", "github", "--command", "npx", "--env", "GITHUB_TOKEN", "--workspace", ws, "--",
                "-y", "@modelcontextprotocol/server-github")
data = json.load(open(settings.MCP_FILE))
srv = data["mcpServers"].get("github", {})
check("mcp add: command and arguments after --", srv.get("command") == "npx" and srv.get("args") == ["-y", "@modelcontextprotocol/server-github"], srv)
check("mcp add: the key comes from .env", srv.get("env", {}).get("GITHUB_TOKEN") == "secret-value-123")
check("…and is never printed", "secret-value-123" not in out, out)
code, out = run("mcp", "add", "docs", "--url", "https://example.com/mcp")
check("mcp add --url: a remote server", json.load(open(settings.MCP_FILE))["mcpServers"]["docs"] == {"url": "https://example.com/mcp"})
code, out = run("mcp", "add", "broken", "--command", "x", "--env", "MISSING_KEY", "--workspace", ws)
check("a key that isn't set is refused", code == 2 and "broken" not in json.load(open(settings.MCP_FILE))["mcpServers"], out)
code, out = run("mcp", "list")
check("mcp list hides values", "github" in out and "docs" in out and "secret-value-123" not in out, out)
code, out = run("mcp", "remove", "github")
check("mcp remove", code == 0 and "github" not in json.load(open(settings.MCP_FILE))["mcpServers"])

# CLI MCP permissions (antigravity-plus_tools in ~/.gemini/antigravity-cli/settings.json)
import cli_mcp
cli_path = os.path.join(SP, "cli_settings.json")
with open(cli_path, "w", encoding="utf-8") as f:
    json.dump({
        "trustedWorkspaces": ["/tmp/demo"],
        "permissions": {
            "allow": ["mcp(other_server/ping)"],
            "deny": ["Bash(rm -rf /)"],
        },
    }, f)
orig_cli_path = cli_mcp.cli_settings_path
cli_mcp.cli_settings_path = lambda: cli_path
try:
    tools, browser = cli_mcp.split_tools(cli_mcp.list_server_tools(PLUGIN))
    check("cli_mcp lists server tools and splits browser_*",
          len(tools) > 0 and len(browser) > 0
          and all(not t.startswith("browser_") for t in tools)
          and all(t.startswith("browser_") for t in browser), (len(tools), len(browser)))

    st0 = cli_mcp.status(PLUGIN, cli_path)
    check("cli_mcp initial status is 0 allowed", st0["tools_allowed"] == 0 and st0["browser_allowed"] == 0, st0)

    res_tools = cli_mcp.apply_rules(allow_tools=True, plugin_dir=PLUGIN, path=cli_path)
    saved = json.load(open(cli_path, encoding="utf-8"))
    allow = saved["permissions"]["allow"]
    check("allow tools: writes per-tool rules, never mcp(*)",
          res_tools["all_tools"] and not res_tools["any_browser"]
          and all(f"mcp(antigravity-plus_tools/{t})" in allow for t in tools)
          and all(f"mcp(antigravity-plus_tools/{t})" not in allow for t in browser)
          and "mcp(*)" not in allow and "mcp(antigravity-plus_tools/*)" not in allow, allow)
    check("allow tools: preserves foreign keys and other allow/deny entries",
          saved.get("trustedWorkspaces") == ["/tmp/demo"]
          and "mcp(other_server/ping)" in allow
          and saved["permissions"].get("deny") == ["Bash(rm -rf /)"], saved)

    code, out = run("cli-mcp", "allow", "browser")
    saved = json.load(open(cli_path, encoding="utf-8"))
    allow = saved["permissions"]["allow"]
    check("settings.py cli-mcp allow browser adds browser_* rules",
          code == 0 and all(f"mcp(antigravity-plus_tools/{t})" in allow for t in browser)
          and "mcp(*)" not in allow, (code, out))

    code, out = run("show", "--workspace", ws)
    check("settings.py show reports CLI MCP state and user toggle command",
          code == 0 and "antigravity-plus_tools" in out and "cli-mcp allow|deny" in out, out)

    code, out = run("cli-mcp", "deny", "browser")
    saved = json.load(open(cli_path, encoding="utf-8"))
    allow = saved["permissions"]["allow"]
    check("cli-mcp deny browser removes browser_* and keeps tools + foreign entries",
          code == 0 and all(f"mcp(antigravity-plus_tools/{t})" not in allow for t in browser)
          and all(f"mcp(antigravity-plus_tools/{t})" in allow for t in tools)
          and "mcp(other_server/ping)" in allow, (code, out, allow))

    code, out = run("cli-mcp", "deny", "tools")
    saved = json.load(open(cli_path, encoding="utf-8"))
    check("cli-mcp deny tools removes core tools and keeps foreign keys",
          code == 0 and saved["permissions"]["allow"] == ["mcp(other_server/ping)"]
          and saved.get("trustedWorkspaces") == ["/tmp/demo"], saved)

    bad_path = os.path.join(SP, "broken_cli_settings.json")
    with open(bad_path, "w", encoding="utf-8") as f:
        f.write("{broken")
    bad_err = False
    try:
        cli_mcp.apply_rules(allow_tools=True, plugin_dir=PLUGIN, path=bad_path)
    except ValueError:
        bad_err = True
    check("invalid settings.json raises ValueError and is not overwritten",
          bad_err and open(bad_path, encoding="utf-8").read() == "{broken")
finally:
    cli_mcp.cli_settings_path = orig_cli_path

print("ALL OK" if ok else "FAILURES")
sys.exit(0 if ok else 1)
