"""Static and Node ESM state-machine tests for provisional side-panel tab grouping."""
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
sp_src = read_text(os.path.join(EXT, "sidepanel.js"))
pg_path = os.path.join(EXT, "panel_group.js")
pg_src = read_text(pg_path)
skill_src = read_text(SKILL_MD)

# ── 1. Static checks: background.js ──
check(
    "background.js imports panel_group.js helpers and persists pendingPanelTabs in chrome.storage.session",
    'from "./panel_group.js"' in bg_src
    and "const pendingPanelTabs = new Map()" in bg_src
    and '"pendingPanelTabs"' in bg_src
    and "loadPendingTabs(sessionStored.pendingPanelTabs, pendingPanelTabs)" in bg_src
    and "pendingPanelTabs: serializePendingTabs(pendingPanelTabs)" in bg_src,
)
check(
    "background.js wires runtime.onConnect port, sidePanel.onClosed, and tabs.onActivated",
    'const PANEL_PORT_NAME = "agp-sidepanel"' in bg_src
    and "chrome.runtime.onConnect.addListener" in bg_src
    and "port.onDisconnect.addListener" in bg_src
    and "chrome.sidePanel.onClosed" in bg_src
    and "chrome.tabs.onActivated.addListener" in bg_src,
)
check(
    "background.js promotes pending tabs to used on chatSend and hub ops",
    "markPanelTabUsed(tabId)" in bg_src
    and "markPanelTabUsed(numId)" in bg_src,
)
check(
    "background.js ungroups pending tabs without closing them and cleans up on tab/window removal",
    "chrome.tabs.ungroup(tab.id)" in bg_src
    and "pendingPanelTabs.delete(tabId)" in bg_src
    and "openPanels.delete(windowId)" in bg_src,
)

m_leave = re.search(
    r"async function ungroupIfStillPendingInAgentGroup\([\s\S]*?\n\}",
    bg_src,
)
check(
    "ungroupIfStillPendingInAgentGroup checks shouldUngroupPendingTab and never calls chrome.tabs.remove",
    bool(m_leave)
    and "shouldUngroupPendingTab(tab, agentGroupIds)" in m_leave.group(0)
    and "chrome.tabs.ungroup" in m_leave.group(0)
    and "chrome.tabs.remove" not in m_leave.group(0),
)

# ── 2. Static checks: sidepanel.js & SKILL.md ──
check(
    "sidepanel.js opens long-lived agp-sidepanel port, notifies tab switches, and disconnects on unload",
    'chrome.runtime.connect({ name: "agp-sidepanel" })' in sp_src
    and 'type: "panelAttach"' in sp_src
    and 'type: "panelTab"' in sp_src
    and "notifyPanelTab(activeInfo.tabId)" in sp_src
    and "pagehide" in sp_src
    and "port.onDisconnect.addListener" in sp_src,
)
check(
    "SKILL.md documents provisional side-panel tab grouping",
    "provisionally adds" in skill_src and "Antigravity" in skill_src and "ungroups it without closing" in skill_src,
)

# ── 3. Node ESM state-machine tests for panel_group.js ──
node_bin = shutil.which("node")
if node_bin:
    pg_url = pathlib.Path(pg_path).resolve().as_uri()
    probe = f"""
import assert from "node:assert/strict";
import {{
  TAB_GROUP_ID_NONE,
  loadPendingTabs,
  markPendingTabUsed,
  planPanelAttach,
  planPanelClose,
  serializePendingTabs,
  shouldUngroupPendingTab,
}} from {json.dumps(pg_url)};

// Minimal in-memory simulator matching background.js's execution of panel_group plans.
function makeSim() {{
  let nextGroupId = 100;
  const tabs = new Map();       // tabId -> {{ id, windowId, groupId, restricted, closed }}
  const groups = new Map();     // groupId -> {{ id, windowId, title, color }}
  const pending = new Map();    // tabId -> windowId
  let removedTabs = [];

  function addTab(id, {{ windowId = 1, groupId = TAB_GROUP_ID_NONE, restricted = false }} = {{}}) {{
    tabs.set(id, {{ id, windowId, groupId, restricted, closed: false }});
  }}

  function addGroup(windowId, title, color = "grey") {{
    const id = nextGroupId++;
    groups.set(id, {{ id, windowId, title, color }});
    return id;
  }}

  function pruneEmptyGroups() {{
    for (const gid of Array.from(groups.keys())) {{
      let count = 0;
      for (const t of tabs.values()) {{
        if (!t.closed && t.groupId === gid) count += 1;
      }}
      if (count === 0) groups.delete(gid);
    }}
  }}

  function agentGroupIds() {{
    const ids = new Set();
    for (const g of groups.values()) {{
      if (g.title === "Antigravity") ids.add(g.id);
    }}
    return ids;
  }}

  function ensureInAntigravityGroup(tab) {{
    let target = null;
    for (const g of groups.values()) {{
      if (g.windowId === tab.windowId && g.title === "Antigravity") {{
        target = g.id;
        break;
      }}
    }}
    if (target == null) {{
      target = addGroup(tab.windowId, "Antigravity", "blue");
    }}
    tab.groupId = target;
    return target;
  }}

  function attach(windowId, tabId) {{
    const tab = tabs.get(tabId) || null;
    const gids = agentGroupIds();
    const plan = planPanelAttach(pending, {{ windowId, tab, agentGroupIds: gids }});
    if (plan.action === "group" && tab) {{
      const gid = ensureInAntigravityGroup(tab);
      gids.add(gid);
      pending.set(tab.id, windowId);
    }} else if (plan.action === "skip" && tab) {{
      pending.delete(tab.id);
    }}
    for (const oldId of plan.ungroupTabIds) {{
      const oldTab = tabs.get(oldId);
      if (oldTab && shouldUngroupPendingTab(oldTab, gids)) {{
        oldTab.groupId = TAB_GROUP_ID_NONE;
      }}
      pending.delete(oldId);
    }}
    pruneEmptyGroups();
    return plan;
  }}

  function closePanel(windowId) {{
    const gids = agentGroupIds();
    for (const tid of planPanelClose(pending, windowId)) {{
      const t = tabs.get(tid);
      if (t && shouldUngroupPendingTab(t, gids)) {{
        t.groupId = TAB_GROUP_ID_NONE;
      }}
      pending.delete(tid);
    }}
    pruneEmptyGroups();
  }}

  return {{ tabs, groups, pending, removedTabs, addTab, addGroup, agentGroupIds, ensureInAntigravityGroup, attach, closePanel }};
}}

// Case 1: Open panel on A, then close without asking -> grouped then ungrouped, A stays open, empty group disappears.
{{
  const sim = makeSim();
  sim.addTab(10, {{ windowId: 1 }});
  const p = sim.attach(1, 10);
  assert.equal(p.action, "group");
  assert.equal(sim.agentGroupIds().has(sim.tabs.get(10).groupId), true);
  assert.equal(sim.pending.has(10), true);
  sim.closePanel(1);
  assert.equal(sim.tabs.get(10).groupId, TAB_GROUP_ID_NONE);
  assert.equal(sim.tabs.get(10).closed, false);
  assert.equal(sim.pending.size, 0);
  assert.equal(sim.agentGroupIds().size, 0);
}}

// Case 2: Open on A, ask (chatSend), close -> A stays in Antigravity group.
{{
  const sim = makeSim();
  sim.addTab(10, {{ windowId: 1 }});
  sim.attach(1, 10);
  assert.equal(markPendingTabUsed(sim.pending, 10), true);
  sim.closePanel(1);
  assert.equal(sim.agentGroupIds().has(sim.tabs.get(10).groupId), true);
  assert.equal(sim.pending.size, 0);
}}

// Case 3: Open on A, switch to B, switch to C, ask on C, close -> A & B ungrouped & open, C stays in group.
{{
  const sim = makeSim();
  sim.addTab(10, {{ windowId: 1 }});
  sim.addTab(11, {{ windowId: 1 }});
  sim.addTab(12, {{ windowId: 1 }});
  sim.attach(1, 10);
  const gid = sim.tabs.get(10).groupId;
  sim.attach(1, 11);
  assert.equal(sim.tabs.get(10).groupId, TAB_GROUP_ID_NONE);
  assert.equal(sim.tabs.get(11).groupId, gid); // same group survived without flicker
  sim.attach(1, 12);
  assert.equal(sim.tabs.get(11).groupId, TAB_GROUP_ID_NONE);
  assert.equal(sim.tabs.get(12).groupId, gid);
  assert.equal(markPendingTabUsed(sim.pending, 12), true);
  sim.closePanel(1);
  assert.equal(sim.tabs.get(10).groupId, TAB_GROUP_ID_NONE);
  assert.equal(sim.tabs.get(11).groupId, TAB_GROUP_ID_NONE);
  assert.equal(sim.tabs.get(12).groupId, gid);
  assert.equal(sim.tabs.get(10).closed, false);
  assert.equal(sim.tabs.get(11).closed, false);
}}

// Case 4: A already in a user group "Work" -> untouched.
{{
  const sim = makeSim();
  const workGid = sim.addGroup(1, "Work", "yellow");
  sim.addTab(10, {{ windowId: 1, groupId: workGid }});
  const p = sim.attach(1, 10);
  assert.equal(p.action, "skip");
  assert.equal(p.reason, "other_group");
  assert.equal(sim.tabs.get(10).groupId, workGid);
  assert.equal(sim.pending.size, 0);
  sim.closePanel(1);
  assert.equal(sim.tabs.get(10).groupId, workGid);
}}

// Case 5: A is chrome://newtab (restricted) -> untouched.
{{
  const sim = makeSim();
  sim.addTab(10, {{ windowId: 1, restricted: true }});
  const p = sim.attach(1, 10);
  assert.equal(p.action, "skip");
  assert.equal(p.reason, "restricted");
  assert.equal(sim.tabs.get(10).groupId, TAB_GROUP_ID_NONE);
  assert.equal(sim.pending.size, 0);
  assert.equal(sim.agentGroupIds().size, 0);
}}

// Case 6: Group already has agent-opened tab X when A is ungrouped -> only A ungrouped, X and group survive.
{{
  const sim = makeSim();
  sim.addTab(20, {{ windowId: 1 }});
  const gid = sim.ensureInAntigravityGroup(sim.tabs.get(20)); // opened by agent, not pending
  sim.addTab(10, {{ windowId: 1 }});
  sim.attach(1, 10);
  assert.equal(sim.tabs.get(10).groupId, gid);
  assert.equal(sim.tabs.get(20).groupId, gid);
  sim.closePanel(1);
  assert.equal(sim.tabs.get(10).groupId, TAB_GROUP_ID_NONE);
  assert.equal(sim.tabs.get(20).groupId, gid);
  assert.equal(sim.groups.has(gid), true);
}}

// Extra 7: User activates panel on agent-opened tab X (already in Antigravity) -> not marked pending, stays on close.
{{
  const sim = makeSim();
  sim.addTab(20, {{ windowId: 1 }});
  const gid = sim.ensureInAntigravityGroup(sim.tabs.get(20));
  const p = sim.attach(1, 20);
  assert.equal(p.action, "skip");
  assert.equal(p.reason, "already_in_agent_group");
  assert.equal(sim.pending.size, 0);
  sim.closePanel(1);
  assert.equal(sim.tabs.get(20).groupId, gid);
}}

// Extra 8: User drags pending tab A into "Work" before closing panel -> left alone in "Work".
{{
  const sim = makeSim();
  const workGid = sim.addGroup(1, "Work", "green");
  sim.addTab(10, {{ windowId: 1 }});
  sim.attach(1, 10);
  sim.tabs.get(10).groupId = workGid;
  sim.closePanel(1);
  assert.equal(sim.tabs.get(10).groupId, workGid);
  assert.equal(sim.pending.size, 0);
}}

// Extra 9: Service worker restart persistence (serialize -> load -> reconnect keeps pending -> close ungroups).
{{
  const sim = makeSim();
  sim.addTab(10, {{ windowId: 1 }});
  sim.attach(1, 10);
  const saved = serializePendingTabs(sim.pending);
  assert.deepEqual(saved, {{ "10": 1 }});
  const restored = loadPendingTabs(saved);
  sim.pending.clear();
  for (const [k, v] of restored.entries()) sim.pending.set(k, v);
  const p = sim.attach(1, 10); // reconnect after SW restart
  assert.equal(p.action, "keep_pending");
  assert.equal(sim.pending.has(10), true);
  sim.closePanel(1);
  assert.equal(sim.tabs.get(10).groupId, TAB_GROUP_ID_NONE);
  assert.equal(sim.pending.size, 0);
}}

// Extra 10: Multi-window isolation.
{{
  const sim = makeSim();
  sim.addTab(10, {{ windowId: 1 }});
  sim.addTab(20, {{ windowId: 2 }});
  sim.attach(1, 10);
  sim.attach(2, 20);
  sim.closePanel(1);
  assert.equal(sim.tabs.get(10).groupId, TAB_GROUP_ID_NONE);
  assert.equal(sim.agentGroupIds().has(sim.tabs.get(20).groupId), true);
  assert.equal(sim.pending.has(20), true);
}}

console.log("panel-group-ok");
"""
    r = subprocess.run(
        [node_bin, "--input-type=module", "-e", probe],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    check(
        "panel_group.js state machine passes all 10 scenarios in Node ESM",
        r.returncode == 0 and "panel-group-ok" in r.stdout,
        (r.stdout + "\n" + r.stderr).strip(),
    )
else:
    print("⏭️  node not in PATH — skipping panel_group.js Node ESM tests")

print("ALL OK" if ok else "FAILURES")
sys.exit(0 if ok else 1)
