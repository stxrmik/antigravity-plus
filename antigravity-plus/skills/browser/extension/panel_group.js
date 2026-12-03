// Pure state-machine helpers for tracking tabs temporarily added to the
// "Antigravity" tab group when the side panel is activated on them.

export const TAB_GROUP_ID_NONE = -1;

export function serializePendingTabs(pendingMap) {
  const out = {};
  for (const [tabId, windowId] of pendingMap.entries()) {
    if (Number.isFinite(tabId) && Number.isFinite(windowId)) {
      out[String(tabId)] = windowId;
    }
  }
  return out;
}

export function loadPendingTabs(raw, targetMap = new Map()) {
  targetMap.clear();
  if (!raw || typeof raw !== "object" || Array.isArray(raw)) return targetMap;
  for (const [k, v] of Object.entries(raw)) {
    const tabId = Number(k);
    const windowId = Number(v);
    if (Number.isFinite(tabId) && Number.isFinite(windowId)) {
      targetMap.set(tabId, windowId);
    }
  }
  return targetMap;
}

/**
 * Decide what to do when the side panel attaches to `tab` in `windowId`.
 *
 * `tab` is null or `{ id, windowId, groupId, restricted }`.
 * `agentGroupIds` is a Set of group IDs titled "Antigravity".
 */
export function planPanelAttach(pendingMap, { windowId, tab, agentGroupIds }) {
  const winId = Number(windowId);
  const activeTabId = tab && tab.id != null ? Number(tab.id) : null;
  const ungroupTabIds = [];

  for (const [tid, pendingWinId] of pendingMap.entries()) {
    if (pendingWinId === winId && tid !== activeTabId) {
      ungroupTabIds.push(tid);
    }
  }

  if (!tab || !Number.isFinite(activeTabId)) {
    return { action: "skip", reason: "no_tab", ungroupTabIds };
  }
  if (tab.restricted) {
    return { action: "skip", reason: "restricted", ungroupTabIds };
  }

  const groupId = tab.groupId != null ? Number(tab.groupId) : TAB_GROUP_ID_NONE;
  const inAgentGroup = Boolean(agentGroupIds && agentGroupIds.has(groupId));
  const inOtherGroup = groupId !== TAB_GROUP_ID_NONE && !inAgentGroup;

  if (pendingMap.has(activeTabId)) {
    if (inAgentGroup) {
      return { action: "keep_pending", reason: "already_pending", ungroupTabIds };
    }
    if (inOtherGroup) {
      return { action: "skip", reason: "other_group", ungroupTabIds };
    }
    return { action: "group", reason: "regroup_pending", ungroupTabIds };
  }

  if (inAgentGroup) {
    return { action: "skip", reason: "already_in_agent_group", ungroupTabIds };
  }
  if (inOtherGroup) {
    return { action: "skip", reason: "other_group", ungroupTabIds };
  }
  return { action: "group", reason: "new_pending", ungroupTabIds };
}

/**
 * Promote a pending tab to "used" (e.g. on chatSend or hub op).
 * Returns true if the tab was pending and removed.
 */
export function markPendingTabUsed(pendingMap, tabId) {
  const numId = Number(tabId);
  if (!Number.isFinite(numId)) return false;
  return pendingMap.delete(numId);
}

/**
 * List pending tab IDs belonging to `windowId` (or all windows if null/undefined).
 */
export function planPanelClose(pendingMap, windowId) {
  const filterWin = windowId != null ? Number(windowId) : null;
  const out = [];
  for (const [tid, pendingWinId] of pendingMap.entries()) {
    if (filterWin == null || pendingWinId === filterWin) {
      out.push(tid);
    }
  }
  return out;
}

/**
 * Only ungroup a pending tab if it still exists and is still in an Antigravity group.
 * If the user dragged it into another group or ungrouped it, leave it alone.
 */
export function shouldUngroupPendingTab(tab, agentGroupIds) {
  if (!tab || tab.id == null) return false;
  return Boolean(agentGroupIds && agentGroupIds.has(Number(tab.groupId)));
}
