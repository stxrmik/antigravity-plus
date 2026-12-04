// Several agents share one browser. Each command may say who sent it — `owner`, the agent's conversation or session id
// that the hub passes along ("" when the caller can't tell) — and this module keeps:
// - which agent worked in which tab, so an agent's command without a tab goes to its own tab, and its `open` never
//   reuses (and navigates away) a tab another agent is working in;
// - one command queue per tab: commands on one tab run in order, on different tabs side by side, so a long `wait` or
//   a slow page in one agent's tab no longer holds up every other agent's commands.
// Pure logic, no chrome.* calls (background.js does those): tests/test_browser_extension.py runs it.

export const CLAIM_MS = 10 * 60 * 1000;  // a tab an agent worked in during the last 10 min is that agent's
const MAX_TABS = 200;
const MAX_OWNER = 200;

export function cleanOwner(raw) {
  const s = String(raw == null ? "" : raw).trim();
  return s.length > MAX_OWNER ? s.slice(0, MAX_OWNER) : s;
}

export class AgentTabs {
  constructor() {
    this.tabs = new Map();    // tabId -> { owner, at }: who worked in the tab last ("" = a caller that can't tell)
    this.owners = new Map();  // owner -> { tabId, at }: the tab each known agent worked in last
  }

  // Records that `owner` worked in the tab; true when that changes who the tab or the owner belongs to (worth saving).
  touch(owner, tabId, now = Date.now()) {
    const id = Number(tabId);
    if (!Number.isFinite(id)) return false;
    const o = cleanOwner(owner);
    const prev = this.tabs.get(id);
    let changed = !prev || prev.owner !== o;
    this.tabs.delete(id);  // re-insert: Map order = least recently used first, for prune()
    this.tabs.set(id, { owner: o, at: now });
    if (o) {
      const mine = this.owners.get(o);
      if (!mine || mine.tabId !== id) changed = true;
      this.owners.delete(o);
      this.owners.set(o, { tabId: id, at: now });
    }
    this.prune();
    return changed;
  }

  // After a command in a tab: it becomes the owner's — unless another agent works there (claimedByOther): looking into
  // or acting in someone else's tab by its id takes nothing from that agent, and doesn't move the caller's own tab
  // there either (its commands without a tab keep going to its own). True when worth saving.
  claim(owner, tabId, now = Date.now()) {
    if (this.claimedByOther(tabId, owner, now)) return false;
    return this.touch(owner, tabId, now);
  }

  // The tab the agent worked in last: still its own however long ago, until the tab closes.
  lastTab(owner) {
    const o = cleanOwner(owner);
    if (!o) return null;
    const mine = this.owners.get(o);
    return mine ? mine.tabId : null;
  }

  // Another agent's tab: someone else worked in it during the last CLAIM_MS. For a caller that can't tell who it is,
  // only the tabs of agents that can count (the rest may be its own); for a known agent, anyone else's.
  claimedByOther(tabId, owner, now = Date.now()) {
    const t = this.tabs.get(Number(tabId));
    if (!t || now - t.at > CLAIM_MS) return false;
    const o = cleanOwner(owner);
    if (t.owner === o) return false;
    return o ? true : t.owner !== "";
  }

  forgetTab(tabId) {
    const id = Number(tabId);
    let changed = this.tabs.delete(id);
    for (const [o, mine] of Array.from(this.owners)) {
      if (mine.tabId === id) {
        this.owners.delete(o);
        changed = true;
      }
    }
    return changed;
  }

  prune() {
    while (this.tabs.size > MAX_TABS) this.tabs.delete(this.tabs.keys().next().value);
    while (this.owners.size > MAX_TABS) this.owners.delete(this.owners.keys().next().value);
  }

  toJSON() {
    return {
      tabs: Array.from(this.tabs, ([id, t]) => [id, t.owner, t.at]),
      owners: Array.from(this.owners, ([o, mine]) => [o, mine.tabId, mine.at]),
    };
  }

  static from(raw) {
    const out = new AgentTabs();
    if (!raw || typeof raw !== "object") return out;
    for (const row of Array.isArray(raw.tabs) ? raw.tabs : []) {
      const id = Number(row && row[0]);
      if (Number.isFinite(id)) out.tabs.set(id, { owner: cleanOwner(row[1]), at: Number(row[2]) || 0 });
    }
    for (const row of Array.isArray(raw.owners) ? raw.owners : []) {
      const o = cleanOwner(row && row[0]);
      const id = Number(row && row[1]);
      if (o && Number.isFinite(id)) out.owners.set(o, { tabId: id, at: Number(row[2]) || 0 });
    }
    out.prune();
    return out;
  }
}

// One promise chain per key ("tab:12", "new:3", …).
export class TabQueues {
  constructor() {
    this.tails = new Map();   // key -> the promise its next command waits for
    this.counts = new Map();  // key -> commands queued or running
  }

  busy(key) {
    return (this.counts.get(key) || 0) > 0;
  }

  run(key, fn) {
    this.counts.set(key, (this.counts.get(key) || 0) + 1);
    const prev = this.tails.get(key) || Promise.resolve();
    const done = prev.then(() => fn()).catch(() => {}).then(() => {
      const n = (this.counts.get(key) || 1) - 1;
      if (n > 0) {
        this.counts.set(key, n);
      } else {
        this.counts.delete(key);
        if (this.tails.get(key) === done) this.tails.delete(key);
      }
    });
    this.tails.set(key, done);
    return done;
  }
}

let newSeq = 0;

// Which queue a command waits in, decided when it arrives (synchronously: before any command after it).
// - an explicit tab: that tab's queue;
// - `open` with `newTab`, or an agent's first `open`: a queue of its own (it makes a new tab);
// - otherwise the tab it is going to work in: the agent's own tab (a subagent without one: its parent's — `msg.parent`),
//   or — for a caller that can't tell who it is — the browser's last agent tab. Such a caller's `open` takes a new tab
//   when that tab is busy with a command right now: one agent sends one command at a time, so a busy tab means
//   another agent is working in it. `open` never goes to the parent's tab: it would take the parent's page away.
// Returns { key, newTab, busyTab }: newTab — `open` must not reuse a tab; busyTab — the tab it stayed away from.
export function routeCommand(msg, { agentTabs, lastAgentTabId, queues, now = Date.now() }) {
  const op = String((msg && msg.op) || "");
  const args = (msg && msg.args && typeof msg.args === "object") ? msg.args : {};
  if (args.tabId != null && args.tabId !== "") return { key: `tab:${Number(args.tabId)}`, newTab: false, busyTab: null };
  const owner = cleanOwner(msg && msg.owner);
  if (op === "open" && args.newTab) return { key: `new:${++newSeq}`, newTab: true, busyTab: null };
  let tab = owner ? agentTabs.lastTab(owner) : (lastAgentTabId != null ? Number(lastAgentTabId) : null);
  if (tab != null && !owner && agentTabs.claimedByOther(tab, "", now)) tab = null;
  if (tab == null && owner && op !== "open") tab = agentTabs.lastTab(cleanOwner(msg && msg.parent));
  if (op === "open") {
    if (tab == null) return { key: `new:${++newSeq}`, newTab: true, busyTab: null };
    if (!owner && queues.busy(`tab:${tab}`)) return { key: `new:${++newSeq}`, newTab: true, busyTab: tab };
    return { key: `tab:${tab}`, newTab: false, busyTab: null };
  }
  if (tab != null) return { key: `tab:${tab}`, newTab: false, busyTab: null };
  return { key: owner ? `owner:${owner}` : "any", newTab: false, busyTab: null };
}

// The tab a command without a tab id works in, from the tabs agents may use (`candidates`, chrome.tabs.Tab-like).
// - a known agent: its own tab; before it has one, its parent agent's (a subagent going on where it was sent), else
//   only the tab the user is looking at (`focusedWindowId`'s active tab) when no other agent works there — never some
//   other agent's page by accident;
// - a caller that can't tell who it is: the browser's last agent tab, the active tab, or the newest — skipping the
//   tabs of agents that can tell.
// Returns { tab } or { tab: null, others: [tab ids of other agents' tabs] }.
export function pickTab(candidates, { owner, parent = "", lastAgentTabId, agentTabs, focusedWindowId = null,
  now = Date.now() }) {
  const o = cleanOwner(owner);
  const free = candidates.filter((t) => !agentTabs.claimedByOther(t.id, o, now));
  const others = candidates.filter((t) => !free.includes(t)).map((t) => t.id);
  if (o) {
    const own = agentTabs.lastTab(o);
    const mine = own != null ? candidates.find((t) => t.id === own) : null;
    if (mine) return { tab: mine, others };
    const theirs = agentTabs.lastTab(cleanOwner(parent));
    const parents = theirs != null ? candidates.find((t) => t.id === theirs) : null;
    if (parents) return { tab: parents, others };
    const looking = free.find((t) => t.active && (focusedWindowId == null || t.windowId === focusedWindowId));
    return looking ? { tab: looking, others } : { tab: null, others };
  }
  if (!free.length) return { tab: null, others };
  const last = lastAgentTabId != null ? free.find((t) => t.id === Number(lastAgentTabId)) : null;
  return { tab: last || free.find((t) => t.active) || free[free.length - 1], others };
}
