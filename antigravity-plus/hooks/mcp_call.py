#!/usr/bin/env python3
"""PreToolUse for `call_mcp_tool`: Antigravity calls every MCP tool through it ({ServerName, ToolName, Arguments}).

One plugin MCP server serves all of Antigravity's conversations, so on its own a browser_page / browser_act call can't
tell which agent made it. This hook adds `caller` {id, parent} — the conversation, and for a subagent its parent's — to
the Arguments of those two tools; the browser extension then keeps each agent in its own tab (and lets a subagent go on
in its parent's tab). Every other call passes untouched, with Antigravity's own permission policy.

Seen live on Antigravity 2.37 (2026-12-04): the hook fires for call_mcp_tool with the payload's conversationId, and an
`overwrite` of Arguments is what the MCP server receives. Kept tiny (no plugin imports): it runs before every MCP call.
Never fails: on any trouble it answers {"decision": "allow"} ({} would deny)."""
from __future__ import annotations

import json
import os
import sys

SERVER = "antigravity-plus_tools"
TOOLS = ("browser_page", "browser_act")
PASS = {"decision": "allow"}
MAX_ID = 200


def _clean(raw: object) -> str:
    return " ".join(raw.split())[:MAX_ID] if isinstance(raw, str) else ""


def decide(payload: dict) -> dict:
    call = payload.get("toolCall") if isinstance(payload, dict) else None
    if not isinstance(call, dict) or call.get("name") != "call_mcp_tool":
        return PASS
    args = call.get("args")
    if isinstance(args, str):
        try:
            args = json.loads(args)
        except ValueError:
            return PASS
    if not isinstance(args, dict):
        return PASS
    server, tool = str(args.get("ServerName") or ""), str(args.get("ToolName") or "")
    if not (server == SERVER or server.endswith("/" + SERVER)) or tool not in TOOLS:
        return PASS
    cid = _clean(payload.get("conversationId")) or _clean(os.environ.get("ANTIGRAVITY_CONVERSATION_ID"))
    if not cid:
        return PASS
    raw = args.get("Arguments")
    as_text = isinstance(raw, str)
    if as_text:
        try:
            raw = json.loads(raw or "{}")
        except ValueError:
            return PASS
    if raw is None:
        raw = {}
    if not isinstance(raw, dict):
        return PASS
    caller = {"id": "ag:" + cid}
    parent = _clean(payload.get("parentConversationId"))
    if parent and parent != cid:
        caller["parent"] = "ag:" + parent
    new = {**raw, "caller": caller}  # replaces whatever the model put there: an agent can't speak for another
    return {**PASS, "overwrite": {"Arguments": json.dumps(new, ensure_ascii=False) if as_text else new}}


def main() -> None:
    try:
        payload = json.loads(sys.stdin.read() or "{}")
        out = decide(payload if isinstance(payload, dict) else {})
    except Exception as e:  # a bug here must not stop the agent's MCP calls
        print(f"mcp_call: {e}", file=sys.stderr)
        out = PASS
    sys.stdout.write(json.dumps(out, ensure_ascii=False))


if __name__ == "__main__":
    main()
