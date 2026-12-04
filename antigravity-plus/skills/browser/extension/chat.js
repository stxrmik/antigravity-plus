// Chat client state & WebSocket protocol handler for Antigravity Plus side panel.
// Speaks spec v2 `chat` / `chat_meta` / `chat_event` / `chat_threads` / `chat_history`
// over the hub WebSocket, keeps streaming state alive in the service worker, and
// triggers completion/attention notifications when enabled.

const MAX_EVENTS_PER_THREAD = 500;

export function createChatManager({ sendToHub, onUpdate, onNotify, onTabStateChange }) {
  // hubId -> { antigravity, workspaces, models, default_model, sites_root, updatedAt }
  const metaByHub = new Map();
  // hubId -> [{ thread, title, updated, state, via, site }]
  const threadsByHub = new Map();
  // hubId -> { root, sites: [{ site, path, threads, conversations, bytes, last_used }], updatedAt }
  const sitesByHub = new Map();
  // `${hubId}::${thread}` -> { hubId, thread, conversationId, via, model, workspace, tabId, state, items, title, updated }
  const conversations = new Map();
  // hubId -> pending conversation created before hub sends `started` with thread id
  const pendingByHub = new Map();

  function notifyTabState(tabId) {
    if (tabId == null || typeof onTabStateChange !== "function") return;
    let running = false;
    for (const c of conversations.values()) {
      if (c.tabId === tabId && c.state === "running") {
        running = true;
        break;
      }
    }
    if (!running) {
      for (const c of pendingByHub.values()) {
        if (c.tabId === tabId && c.state === "running") {
          running = true;
          break;
        }
      }
    }
    onTabStateChange(tabId, running);
  }

  function convKey(hubId, thread) {
    return `${hubId}::${thread}`;
  }

  function emit(payload) {
    if (typeof onUpdate === "function") {
      onUpdate(payload);
    }
  }

  function notify(info) {
    if (typeof onNotify === "function") {
      onNotify(info);
    }
  }

  function ensureConversation(hubId, thread) {
    const key = convKey(hubId, thread);
    let conv = conversations.get(key);
    if (!conv) {
      conv = {
        hubId,
        thread,
        conversationId: "",
        via: "auto",
        model: "",
        workspace: "",
        site: "",
        state: "idle",
        title: "",
        updated: Date.now(),
        items: [],
      };
      conversations.set(key, conv);
    }
    return conv;
  }

  function pushItem(conv, item) {
    conv.items.push(item);
    if (conv.items.length > MAX_EVENTS_PER_THREAD) {
      conv.items.splice(0, conv.items.length - MAX_EVENTS_PER_THREAD);
    }
    conv.updated = Date.now();
  }

  function findLastUserItem(conv) {
    for (let i = conv.items.length - 1; i >= 0; i -= 1) {
      if (conv.items[i].type === "message" && conv.items[i].role === "user") {
        return conv.items[i];
      }
    }
    return null;
  }

  function applyEvent(conv, ev) {
    const kind = ev.event;
    if (kind === "started") {
      const ts = Number(ev.ts) || Date.now();
      conv.state = "running";
      conv.turnStarted = true;
      conv.turnStartedAt = ts;
      conv.turnDoneAt = null;
      if (ev.conversation_id) conv.conversationId = String(ev.conversation_id);
      if (ev.via) conv.via = String(ev.via);
      if (ev.model) conv.model = String(ev.model);
      if (ev.workspace) conv.workspace = String(ev.workspace);
      if (ev.site) conv.site = String(ev.site);
      const lastUser = findLastUserItem(conv);
      if (lastUser && !lastUser.startedAt) {
        lastUser.startedAt = ts;
      }
      conv.updated = Date.now();
      return;
    }

    if (kind === "message") {
      const role = ev.role || "agent";
      const text = String(ev.text || "");
      const isFinal = Boolean(ev.final);
      const last = conv.items[conv.items.length - 1];
      if (role === "agent" && last && last.type === "message" && last.role === "agent" && !last.final) {
        last.text = text;
        last.final = isFinal;
        last.time = Date.now();
      } else {
        pushItem(conv, {
          type: "message",
          role,
          text,
          final: isFinal,
          time: Date.now(),
        });
      }
      return;
    }

    if (kind === "step") {
      const ts = Number(ev.ts) || Date.now();
      const stepItem = {
        type: "step",
        kind: ev.kind || "other",
        activity: ev.activity || "",
        target: ev.target != null ? String(ev.target) : "",
        summary: String(ev.summary || ""),
        status: ev.status || "done",
        error: ev.error ? String(ev.error) : "",
        ts,
        time: ts,
      };
      // Update matching in-progress step if same summary & kind, else append.
      const last = conv.items[conv.items.length - 1];
      if (last && last.type === "step" && last.status === "running" && last.summary === stepItem.summary) {
        last.status = stepItem.status;
        last.kind = stepItem.kind;
        if (stepItem.activity) last.activity = stepItem.activity;
        if (stepItem.target) last.target = stepItem.target;
        if (stepItem.error) last.error = stepItem.error;
        last.ts = stepItem.ts;
        last.time = stepItem.time;
      } else {
        pushItem(conv, stepItem);
      }
      return;
    }

    if (kind === "question") {
      conv.state = "waiting";
      pushItem(conv, {
        type: "question",
        text: String(ev.text || ""),
        time: Date.now(),
      });
      return;
    }

    if (kind === "approval") {
      conv.state = "waiting";
      pushItem(conv, {
        type: "approval",
        text: String(ev.text || ""),
        time: Date.now(),
      });
      return;
    }

    if (kind === "done") {
      const ts = Number(ev.ts) || Date.now();
      conv.state = "idle";
      conv.turnDoneAt = ts;
      const lastUser = findLastUserItem(conv);
      if (lastUser) {
        lastUser.doneAt = ts;
      }
      if (ev.summary) {
        const last = conv.items[conv.items.length - 1];
        if (!last || last.type !== "message" || last.role !== "agent") {
          pushItem(conv, {
            type: "message",
            role: "agent",
            text: String(ev.summary),
            final: true,
            time: ts,
          });
        } else {
          last.final = true;
        }
      }
      return;
    }

    if (kind === "error") {
      conv.state = "error";
      pushItem(conv, {
        type: "error",
        message: String(ev.message || "Chat error"),
        time: Date.now(),
      });
    }
  }

  function requestMeta(hubId) {
    return sendToHub(hubId, { type: "chat", op: "meta" });
  }

  function requestThreads(hubId) {
    return sendToHub(hubId, { type: "chat", op: "list" });
  }

  function requestHistory(hubId, thread) {
    if (!thread) return false;
    return sendToHub(hubId, { type: "chat", op: "history", thread });
  }

  function requestSites(hubId) {
    return sendToHub(hubId, { type: "chat", op: "sites" });
  }

  function clearSite(hubId, site) {
    const key = String(site || "").trim();
    if (!key) return false;
    return sendToHub(hubId, { type: "chat", op: "clear_site", site: key });
  }

  function clearSites(hubId) {
    return sendToHub(hubId, { type: "chat", op: "clear_sites" });
  }

  function sendMessage(hubId, { thread, text, workspace, model, via, context }) {
    const cleanText = String(text || "").trim();
    if (!cleanText) return { ok: false, error: "Message is empty." };

    let conv;
    const contextTabId = context && context.tabId != null ? Number(context.tabId) : null;
    if (thread) {
      conv = ensureConversation(hubId, thread);
    } else {
      conv = {
        hubId,
        thread: null,
        conversationId: "",
        via: via || "auto",
        model: model || "",
        workspace: workspace || "",
        tabId: contextTabId,
        state: "running",
        title: cleanText.slice(0, 64),
        updated: Date.now(),
        items: [],
      };
      pendingByHub.set(hubId, conv);
    }

    const prevTabId = conv.tabId;
    const sentTs = Date.now();
    conv.state = "running";
    conv.turnStarted = false;
    conv.turnStartedAt = sentTs;
    conv.turnDoneAt = null;
    conv.cancelRequested = false;
    if (contextTabId != null) conv.tabId = contextTabId;
    if (prevTabId != null && prevTabId !== conv.tabId) {
      notifyTabState(prevTabId);
    }
    if (workspace) conv.workspace = workspace;
    if (model) conv.model = model;
    if (via) conv.via = via;
    if (!conv.title) conv.title = cleanText.slice(0, 64);

    pushItem(conv, {
      type: "message",
      role: "user",
      text: cleanText,
      context: context
        ? {
            tabId: context.tabId,
            url: context.url || "",
            title: context.title || "",
            hasSelection: Boolean(context.selection),
            selectionPreview: context.selection ? String(context.selection).slice(0, 120) : "",
            hasScreenshot: Boolean(context.screenshot),
          }
        : null,
      time: Date.now(),
    });

    const sent = sendToHub(hubId, {
      type: "chat",
      op: "send",
      thread: thread || null,
      text: cleanText,
      workspace: workspace || "",
      model: model || "",
      via: via || "auto",
      context: context || null,
    });

    if (!sent) {
      conv.state = "error";
      pushItem(conv, {
        type: "error",
        message: "Hub is not connected.",
        time: Date.now(),
      });
      notifyTabState(conv.tabId);
      emit({ kind: "conversation", hubId, thread: conv.thread, conversation: conv });
      return { ok: false, error: "Hub is not connected." };
    }

    notifyTabState(conv.tabId);
    emit({ kind: "conversation", hubId, thread: conv.thread, conversation: conv });
    return { ok: true, thread: conv.thread };
  }

  function cancelTurn(hubId, thread) {
    if (!thread) return false;
    const conv = conversations.get(convKey(hubId, thread));
    if (conv) {
      conv.state = "idle";
      notifyTabState(conv.tabId);
      emit({ kind: "conversation", hubId, thread, conversation: conv });
    }
    return sendToHub(hubId, { type: "chat", op: "cancel", thread });
  }

  function cancelByTab(tabId) {
    const numId = Number(tabId);
    let cancelled = 0;
    for (const conv of conversations.values()) {
      if (conv.tabId === numId && conv.state === "running") {
        conv.state = "idle";
        if (conv.thread) {
          sendToHub(conv.hubId, { type: "chat", op: "cancel", thread: conv.thread });
        }
        emit({ kind: "conversation", hubId: conv.hubId, thread: conv.thread, conversation: conv });
        cancelled += 1;
      }
    }
    for (const conv of pendingByHub.values()) {
      if (conv.tabId === numId && conv.state === "running") {
        conv.state = "idle";
        conv.cancelRequested = true;
        emit({ kind: "conversation", hubId: conv.hubId, thread: conv.thread, conversation: conv });
        cancelled += 1;
      }
    }
    notifyTabState(numId);
    return cancelled;
  }

  function handleHubMessage(hubId, msg) {
    if (!msg || typeof msg !== "object") return;

    if (msg.type === "chat_meta") {
      const meta = {
        antigravity: msg.antigravity || null,
        workspaces: Array.isArray(msg.workspaces) ? msg.workspaces : [],
        models: Array.isArray(msg.models) ? msg.models : [],
        default_model: msg.default_model || "standard",
        sites_root: msg.sites_root ? String(msg.sites_root) : "",
        updatedAt: Date.now(),
      };
      metaByHub.set(hubId, meta);
      emit({ kind: "meta", hubId, meta });
      return;
    }

    if (msg.type === "chat_sites") {
      const sitesData = {
        root: msg.root ? String(msg.root) : "",
        sites: Array.isArray(msg.sites) ? msg.sites : [],
        updatedAt: Date.now(),
      };
      sitesByHub.set(hubId, sitesData);
      emit({ kind: "sites", hubId, root: sitesData.root, sites: sitesData.sites });
      return;
    }

    if (msg.type === "chat_cleared") {
      const clearedSite = msg.site ? String(msg.site) : "";
      for (const [k, conv] of Array.from(conversations.entries())) {
        if (conv.hubId !== hubId) continue;
        if (clearedSite === "*" || (clearedSite && conv.site === clearedSite)) {
          const prevTab = conv.tabId;
          conversations.delete(k);
          if (prevTab != null) notifyTabState(prevTab);
        }
      }
      const pend = pendingByHub.get(hubId);
      if (pend && (clearedSite === "*" || (clearedSite && pend.site === clearedSite))) {
        const prevTab = pend.tabId;
        pendingByHub.delete(hubId);
        if (prevTab != null) notifyTabState(prevTab);
      }
      emit({
        kind: "cleared",
        hubId,
        site: clearedSite,
        threads_removed: Number(msg.threads_removed) || 0,
        conversations_deleted: Number(msg.conversations_deleted) || 0,
        conversations_kept: Number(msg.conversations_kept) || 0,
        bytes_freed: Number(msg.bytes_freed) || 0,
      });
      return;
    }

    if (msg.type === "chat_threads") {
      const list = Array.isArray(msg.threads) ? msg.threads : [];
      threadsByHub.set(hubId, list);
      emit({ kind: "threads", hubId, threads: list });
      return;
    }

    if (msg.type === "chat_history") {
      const thread = msg.thread || "";
      if (!thread) return;
      const conv = ensureConversation(hubId, thread);
      const events = Array.isArray(msg.events) ? msg.events : [];
      conv.items = [];
      for (const ev of events) {
        if (!ev || typeof ev !== "object") continue;
        if (ev.event) {
          applyEvent(conv, ev);
        } else if (ev.role) {
          pushItem(conv, {
            type: "message",
            role: ev.role,
            text: String(ev.text || ""),
            final: true,
            time: ev.time || Date.now(),
          });
        }
      }
      emit({ kind: "conversation", hubId, thread, conversation: conv });
      return;
    }

    if (msg.type === "chat_event") {
      const thread = msg.thread || "";
      let conv = null;

      if (thread && conversations.has(convKey(hubId, thread))) {
        conv = conversations.get(convKey(hubId, thread));
      } else if (pendingByHub.has(hubId)) {
        conv = pendingByHub.get(hubId);
        if (thread) {
          pendingByHub.delete(hubId);
          conv.thread = thread;
          conversations.set(convKey(hubId, thread), conv);
        }
      } else if (thread) {
        conv = ensureConversation(hubId, thread);
      } else {
        // Error without thread (e.g. chat disabled on hub).
        emit({ kind: "error", hubId, message: String(msg.message || "Chat error") });
        return;
      }

      if (conv.cancelRequested) {
        if (conv.thread) {
          sendToHub(hubId, { type: "chat", op: "cancel", thread: conv.thread });
        }
        conv.state = "idle";
        notifyTabState(conv.tabId);
        emit({ kind: "conversation", hubId, thread: conv.thread, conversation: conv });
        return;
      }

      applyEvent(conv, msg);
      notifyTabState(conv.tabId);
      emit({ kind: "conversation", hubId, thread: conv.thread, conversation: conv, event: msg });

      if (msg.event === "done" || msg.event === "error" || msg.event === "question" || msg.event === "approval") {
        notify({
          hubId,
          thread: conv.thread,
          event: msg.event,
          title: conv.title || "Antigravity Plus",
          text: String(msg.summary || msg.text || msg.message || ""),
        });
      }
    }
  }

  function getSnapshot(hubId) {
    const convs = {};
    for (const [k, c] of conversations.entries()) {
      if (!hubId || c.hubId === hubId) {
        convs[k] = c;
      }
    }
    const pending = hubId ? (pendingByHub.get(hubId) || null) : null;
    return {
      meta: hubId ? (metaByHub.get(hubId) || null) : Object.fromEntries(metaByHub.entries()),
      threads: hubId ? (threadsByHub.get(hubId) || []) : Object.fromEntries(threadsByHub.entries()),
      sites: hubId ? (sitesByHub.get(hubId) || null) : Object.fromEntries(sitesByHub.entries()),
      conversations: convs,
      pending,
    };
  }

  function isBusy() {
    for (const c of conversations.values()) {
      if (c.state === "running") return true;
    }
    return false;
  }

  return {
    isBusy,
    requestMeta,
    requestThreads,
    requestHistory,
    requestSites,
    clearSite,
    clearSites,
    sendMessage,
    cancelTurn,
    cancelByTab,
    handleHubMessage,
    getSnapshot,
  };
}
