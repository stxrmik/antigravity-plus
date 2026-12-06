// Self-contained functions injected into the top frame via chrome.scripting.executeScript.
// IMPORTANT: Every exported function must be self-contained (no references to outer module scope),
// because chrome.scripting.executeScript serializes only the function body.

export function collectSnapshot(opts) {
  const mode = opts && opts.mode === "text" ? "text" : "tree";
  const includeAll = Boolean(opts && opts.all);
  const findQuery = opts && opts.find ? String(opts.find).trim().toLowerCase() : "";
  const maxChars = Math.max(500, Number((opts && opts.maxChars) || 20000));

  const clean = (s) => String(s || "").replace(/\s+/g, " ").trim();
  const quote = (s) => JSON.stringify(clean(s).slice(0, 120));

  if (mode === "text") {
    const overlays = Array.from(document.querySelectorAll("[data-agp-overlay]"));
    const prevDisplays = overlays.map((el) => el.style.display);
    for (const el of overlays) el.style.display = "none";
    let raw = "";
    try {
      raw = (document.body && document.body.innerText) || "";
    } finally {
      overlays.forEach((el, idx) => {
        el.style.display = prevDisplays[idx];
      });
    }
    let text = raw.replace(/\n{3,}/g, "\n\n").trim();
    const iframes = document.querySelectorAll("iframe");
    if (iframes.length > 0) {
      text += `\n\n[Note: ${iframes.length} iframe(s) on this page were omitted (top frame only)]`;
    }
    if (text.length > maxChars) {
      text = `${text.slice(0, maxChars)}\n... [truncated at ${maxChars} chars]`;
    }
    return {
      text,
      url: location.href,
      title: document.title || "",
      refs: 0,
    };
  }

  // Clear previous snapshot refs so stale attributes do not linger.
  for (const prev of document.querySelectorAll("[data-agp-ref]")) {
    prev.removeAttribute("data-agp-ref");
  }

  const SKIP_TAGS = new Set([
    "SCRIPT", "STYLE", "NOSCRIPT", "TEMPLATE", "HEAD", "META", "LINK", "BR", "HR",
  ]);
  const INTERACTIVE_ROLES = new Set([
    "button", "link", "textbox", "checkbox", "radio", "combobox",
    "tab", "menuitem", "switch", "option", "slider", "searchbox", "spinbutton",
  ]);
  const LANDMARK_ROLES = new Set([
    "banner", "navigation", "main", "complementary", "contentinfo",
    "region", "search", "form", "dialog", "alertdialog", "alert",
  ]);
  const LANDMARK_TAGS = {
    HEADER: "banner",
    NAV: "navigation",
    MAIN: "main",
    ASIDE: "complementary",
    FOOTER: "contentinfo",
    FORM: "form",
    DIALOG: "dialog",
  };

  let refCounter = 0;

  function isVisible(el) {
    if (!el || el.nodeType !== 1) return false;
    const style = window.getComputedStyle(el);
    if (!style || style.display === "none" || style.visibility === "hidden") {
      return false;
    }
    if (el.hasAttribute("hidden")) return false;
    return true;
  }

  function hasBox(el) {
    const rect = el.getBoundingClientRect();
    return rect.width > 0 || rect.height > 0;
  }

  function getLabel(el) {
    const aria = el.getAttribute("aria-label");
    if (aria) return clean(aria);

    const labelledBy = el.getAttribute("aria-labelledby");
    if (labelledBy) {
      const parts = labelledBy
        .split(/\s+/)
        .map((id) => document.getElementById(id))
        .filter(Boolean)
        .map((node) => clean(node.innerText || node.textContent));
      if (parts.length) return clean(parts.join(" "));
    }

    if (el.id) {
      try {
        const lbl = document.querySelector(`label[for="${CSS.escape(el.id)}"]`);
        if (lbl) return clean(lbl.innerText || lbl.textContent);
      } catch (_err) {
        // Ignore invalid selector edge cases.
      }
    }

    const parentLabel = el.closest("label");
    if (parentLabel && parentLabel !== el) {
      const clone = parentLabel.cloneNode(true);
      for (const ctrl of clone.querySelectorAll("input,select,textarea,button")) {
        ctrl.remove();
      }
      const txt = clean(clone.textContent);
      if (txt) return txt;
    }

    if (el.tagName === "INPUT" || el.tagName === "TEXTAREA") {
      return clean(el.getAttribute("placeholder") || el.getAttribute("name") || el.getAttribute("title") || "");
    }
    if (el.tagName === "IMG") {
      return clean(el.getAttribute("alt") || el.getAttribute("title") || "");
    }
    return clean(el.innerText || el.textContent || el.getAttribute("title") || "");
  }

  function directText(el) {
    let out = "";
    for (const child of el.childNodes) {
      if (child.nodeType === 3) {
        out += child.nodeValue || "";
      }
    }
    return clean(out);
  }

  function describeElement(el) {
    const tag = el.tagName;
    const explicitRole = (el.getAttribute("role") || "").trim().toLowerCase();

    if (tag === "IFRAME") {
      const src = el.getAttribute("src") || "inline";
      return {
        kind: "iframe",
        interactive: false,
        line: `- [iframe omitted: top frame only — ${src.slice(0, 100)}]`,
        stopChildren: true,
      };
    }

    // Headings
    if (/^H[1-6]$/.test(tag) || explicitRole === "heading") {
      const level = /^H[1-6]$/.test(tag)
        ? Number(tag.slice(1))
        : Number(el.getAttribute("aria-level") || 2);
      const label = getLabel(el);
      if (!label && !includeAll) return null;
      return {
        kind: "heading",
        interactive: false,
        line: `- heading(${level}) ${quote(label)}`,
        stopChildren: false,
      };
    }

    // Interactive elements
    let role = "";
    let extra = "";

    if (tag === "BUTTON" || explicitRole === "button") {
      role = "button";
    } else if ((tag === "A" && el.hasAttribute("href")) || explicitRole === "link") {
      role = "link";
      const href = el.getAttribute("href");
      if (href) extra += ` → ${href.slice(0, 120)}`;
    } else if (tag === "INPUT") {
      const type = (el.getAttribute("type") || "text").toLowerCase();
      if (type === "hidden") return null;
      if (type === "checkbox") {
        role = "checkbox";
        if (el.checked) extra += " checked";
      } else if (type === "radio") {
        role = "radio";
        if (el.checked) extra += " checked";
      } else if (type === "button" || type === "submit" || type === "reset") {
        role = "button";
      } else if (type === "range") {
        role = "slider";
        extra += ` value=${quote(el.value)}`;
      } else {
        role = "textbox";
        const val = type === "password" ? (el.value ? "***" : "") : (el.value || "");
        extra += ` value=${quote(val)}`;
      }
    } else if (tag === "TEXTAREA") {
      role = "textbox";
      extra += ` value=${quote(el.value || "")}`;
    } else if (tag === "SELECT") {
      role = "combobox";
      const selected = el.options && el.selectedIndex >= 0 ? el.options[el.selectedIndex] : null;
      const val = selected ? clean(selected.textContent || selected.value) : (el.value || "");
      extra += ` value=${quote(val)}`;
    } else if (el.isContentEditable) {
      role = "textbox";
      extra += ` value=${quote(el.innerText || "")}`;
    } else if (INTERACTIVE_ROLES.has(explicitRole)) {
      role = explicitRole;
      if (el.getAttribute("aria-checked") === "true") extra += " checked";
      if (el.getAttribute("aria-selected") === "true") extra += " selected";
      if (el.getAttribute("aria-expanded") === "true") extra += " expanded";
    } else if (el.getAttribute("draggable") === "true") {
      role = "draggable";  // a card or list item to drag (browser_act drag) by its ref
    } else if (el.hasAttribute("tabindex") && Number(el.getAttribute("tabindex")) >= 0 && hasBox(el)) {
      role = "interactive";
    }

    if (role) {
      if (!hasBox(el)) return null;
      refCounter += 1;
      const ref = `r${refCounter}`;
      el.setAttribute("data-agp-ref", ref);
      let label = getLabel(el);
      if (!label && tag === "INPUT" && (el.type === "submit" || el.type === "button" || el.type === "reset")) {
        label = clean(el.value || el.type);
      }
      const disabled = el.disabled || el.getAttribute("aria-disabled") === "true" ? " disabled" : "";
      const labelPart = label ? ` ${quote(label)}` : "";
      const isLeafInteractive =
        tag === "BUTTON" ||
        tag === "A" ||
        tag === "INPUT" ||
        tag === "TEXTAREA" ||
        tag === "SELECT" ||
        el.isContentEditable;
      return {
        kind: "interactive",
        interactive: true,
        line: `- ${role}${labelPart} [${ref}]${extra}${disabled}`,
        stopChildren: isLeafInteractive,
      };
    }

    // Landmarks
    const landmark = LANDMARK_ROLES.has(explicitRole)
      ? explicitRole
      : (LANDMARK_TAGS[tag] || (tag === "SECTION" && (el.getAttribute("aria-label") || el.getAttribute("aria-labelledby")) ? "region" : ""));
    if (landmark) {
      const ariaName = el.getAttribute("aria-label") ? ` ${quote(el.getAttribute("aria-label"))}` : "";
      return {
        kind: "landmark",
        interactive: false,
        line: `- ${landmark}${ariaName}`,
        stopChildren: false,
        pruneIfEmpty: true,
      };
    }

    if (includeAll && hasBox(el)) {
      const txt = directText(el);
      if (txt) {
        return {
          kind: "text",
          interactive: false,
          line: `- text ${quote(txt)}`,
          stopChildren: false,
        };
      }
    }

    return null;
  }

  function buildNode(el) {
    if (!el || el.nodeType !== 1) return [];
    if (el.hasAttribute && el.hasAttribute("data-agp-overlay")) return [];
    const upperTag = el.tagName.toUpperCase();
    if (SKIP_TAGS.has(upperTag)) return [];
    if (!isVisible(el)) return [];

    const desc = describeElement(el);
    const children = [];
    if (!desc || !desc.stopChildren) {
      if (upperTag !== "SVG") {
        for (const child of el.children) {
          children.push(...buildNode(child));
        }
      }
    }

    if (!desc) {
      return children;
    }
    if (desc.pruneIfEmpty && children.length === 0) {
      return [];
    }
    return [{ line: desc.line, children }];
  }

  const root = document.body || document.documentElement;
  const tree = root ? buildNode(root) : [];

  function filterTree(nodes, query) {
    const out = [];
    for (const node of nodes) {
      const selfMatches = node.line.toLowerCase().includes(query);
      const matchedChildren = filterTree(node.children, query);
      if (selfMatches || matchedChildren.length > 0) {
        out.push({
          line: node.line,
          children: selfMatches && matchedChildren.length === 0 ? [] : matchedChildren,
        });
      }
    }
    return out;
  }

  const finalTree = findQuery ? filterTree(tree, findQuery) : tree;
  const lines = [];
  function flatten(nodes, depth) {
    const indent = "  ".repeat(depth);
    for (const node of nodes) {
      lines.push(`${indent}${node.line}`);
      flatten(node.children, depth + 1);
    }
  }
  flatten(finalTree, 0);

  let text = lines.join("\n");
  if (text.length > maxChars) {
    text = `${text.slice(0, maxChars)}\n... [truncated at ${maxChars} chars]`;
  }

  return {
    text,
    url: location.href,
    title: document.title || "",
    refs: refCounter,
  };
}

export function resolveRef(ref) {
  const id = String(ref || "").trim();
  if (!id) {
    return { ok: false, error: "Element ref is required." };
  }
  let el = null;
  try {
    el = document.querySelector(`[data-agp-ref="${CSS.escape(id)}"]`);
  } catch (_err) {
    el = null;
  }
  if (!el) {
    return {
      ok: false,
      error: `Element "${id}" was not found in the top frame. Run snapshot again (note: iframes are not accessible).`,
    };
  }
  el.scrollIntoView({ block: "center", inline: "center", behavior: "instant" });
  const rect = el.getBoundingClientRect();
  if (rect.width === 0 && rect.height === 0) {
    return { ok: false, error: `Element "${id}" is not visible (zero size).` };
  }
  return {
    ok: true,
    x: Math.round(rect.left + rect.width / 2),
    y: Math.round(rect.top + rect.height / 2),
    tag: el.tagName.toLowerCase(),
  };
}

export function getViewportCenter() {
  return {
    x: Math.round(window.innerWidth / 2),
    y: Math.round(window.innerHeight / 2),
  };
}

export function selectOption(ref, value) {
  const id = String(ref || "").trim();
  const target = String(value ?? "");
  let el = null;
  try {
    el = document.querySelector(`[data-agp-ref="${CSS.escape(id)}"]`);
  } catch (_err) {
    el = null;
  }
  if (!el) {
    return {
      ok: false,
      error: `Element "${id}" was not found in the top frame. Run snapshot again (note: iframes are not accessible).`,
    };
  }
  if (el.tagName !== "SELECT") {
    return { ok: false, error: `Element "${id}" is <${el.tagName.toLowerCase()}>, not a <select>.` };
  }
  const options = Array.from(el.options || []);
  const lower = target.trim().toLowerCase();
  const match =
    options.find((o) => o.value === target) ||
    options.find((o) => o.textContent.trim() === target.trim()) ||
    options.find((o) => o.value.toLowerCase() === lower || o.textContent.trim().toLowerCase() === lower);
  if (!match) {
    const avail = options.slice(0, 12).map((o) => `${o.value} (${o.textContent.trim()})`).join(", ");
    return { ok: false, error: `Option "${target}" not found in select "${id}". Available: ${avail}` };
  }
  el.scrollIntoView({ block: "center", inline: "center", behavior: "instant" });
  const desc = Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, "value");
  if (desc && desc.set) {
    desc.set.call(el, match.value);
  } else {
    el.value = match.value;
  }
  el.dispatchEvent(new Event("input", { bubbles: true }));
  el.dispatchEvent(new Event("change", { bubbles: true }));
  return {
    ok: true,
    value: el.value,
    label: match.textContent.trim(),
  };
}

export function checkTextPresence(needle) {
  const text = (document.body && document.body.innerText) || "";
  return { present: text.includes(String(needle || "")) };
}

export function armClickProbe(ref, button) {
  const id = String(ref || "").trim();
  let el = null;
  try {
    el = document.querySelector(`[data-agp-ref="${CSS.escape(id)}"]`);
  } catch (_err) {
    el = null;
  }
  if (!el) {
    return { ok: false, error: `Element "${id}" not found in the top frame.` };
  }
  if (window.__agpClickProbe && window.__agpClickProbe.cleanup) {
    window.__agpClickProbe.cleanup();
  }
  const eventName = button === "right" ? "contextmenu" : "click";
  const rect = el.getBoundingClientRect();
  const cx = Math.round(rect.left + rect.width / 2);
  const cy = Math.round(rect.top + rect.height / 2);
  const topEl = document.elementFromPoint(cx, cy);
  const covered = Boolean(topEl && topEl !== el && !el.contains(topEl) && !topEl.contains(el));

  const state = {
    el,
    hit: false,
    covered,
    disabled: Boolean(el.disabled || el.getAttribute("aria-disabled") === "true"),
    cleanup: null,
    resolve: null,
  };
  const onEvent = (e) => {
    if (!e.isTrusted) return;
    const t = e.target;
    if (t === el || (t && el.contains(t))) {
      state.hit = true;
      if (state.resolve) state.resolve(true);
    }
  };
  document.addEventListener(eventName, onEvent, true);
  state.cleanup = () => {
    document.removeEventListener(eventName, onEvent, true);
    delete window.__agpClickProbe;
  };
  window.__agpClickProbe = state;
  return { ok: true, covered };
}

export function awaitClickProbe(timeoutMs) {
  const ms = Math.max(50, Math.min(2000, Number(timeoutMs || 300)));
  const state = window.__agpClickProbe;
  if (!state) {
    // Missing probe after arming means the page navigated during the click.
    return Promise.resolve({ hit: true, covered: false, navigated: true, elRemoved: false, disabled: false });
  }
  const snapshot = (hit) => ({
    hit: Boolean(hit),
    covered: Boolean(state.covered),
    navigated: false,
    elRemoved: Boolean(state.el && !state.el.isConnected),
    disabled: Boolean(state.disabled),
  });
  if (state.hit) {
    const out = snapshot(true);
    if (state.cleanup) state.cleanup();
    return Promise.resolve(out);
  }
  return new Promise((resolve) => {
    const timer = setTimeout(() => {
      const out = snapshot(state.hit);
      if (state.cleanup) state.cleanup();
      resolve(out);
    }, ms);
    state.resolve = (val) => {
      clearTimeout(timer);
      const out = snapshot(val);
      if (state.cleanup) state.cleanup();
      resolve(out);
    };
  });
}

export function domClick(opts) {
  const ref = opts && opts.ref ? String(opts.ref).trim() : "";
  const button = opts && opts.button === "right" ? "right" : "left";
  const dbl = Boolean(opts && opts.double);
  let target = null;
  let cx = opts && opts.x != null ? Number(opts.x) : 0;
  let cy = opts && opts.y != null ? Number(opts.y) : 0;

  if (ref) {
    try {
      target = document.querySelector(`[data-agp-ref="${CSS.escape(ref)}"]`);
    } catch (_err) {
      target = null;
    }
    if (!target) {
      return {
        ok: false,
        error: `Element "${ref}" was not found in the top frame. Run snapshot again (note: iframes are not accessible).`,
      };
    }
    target.scrollIntoView({ block: "center", inline: "center", behavior: "instant" });
    const rect = target.getBoundingClientRect();
    if (rect.width === 0 && rect.height === 0) {
      return { ok: false, error: `Element "${ref}" is not visible (zero size).` };
    }
    cx = Math.round(rect.left + rect.width / 2);
    cy = Math.round(rect.top + rect.height / 2);
  } else {
    target = document.elementFromPoint(cx, cy) || document.body || document.documentElement;
  }

  if (!target) {
    return { ok: false, error: "No target element available for click." };
  }
  if (typeof target.focus === "function") {
    try {
      target.focus({ preventScroll: true });
    } catch (_err) {
      // Non-focusable element.
    }
  }

  const btnCode = button === "right" ? 2 : 0;
  const btnMask = button === "right" ? 2 : 1;
  const baseInit = {
    bubbles: true,
    cancelable: true,
    composed: true,
    view: window,
    clientX: cx,
    clientY: cy,
    button: btnCode,
    ...((opts && opts.flags) || {}),  // modifier keys held: shiftKey, altKey, ctrlKey, metaKey
  };
  const fireOnce = (detail) => {
    if (typeof PointerEvent === "function") {
      target.dispatchEvent(new PointerEvent("pointerdown", { ...baseInit, buttons: btnMask, pointerId: 1, pointerType: "mouse", isPrimary: true }));
    }
    target.dispatchEvent(new MouseEvent("mousedown", { ...baseInit, buttons: btnMask, detail }));
    if (typeof PointerEvent === "function") {
      target.dispatchEvent(new PointerEvent("pointerup", { ...baseInit, buttons: 0, pointerId: 1, pointerType: "mouse", isPrimary: true }));
    }
    target.dispatchEvent(new MouseEvent("mouseup", { ...baseInit, buttons: 0, detail }));
    if (button === "right") {
      target.dispatchEvent(new MouseEvent("contextmenu", { ...baseInit, buttons: 0, detail }));
    } else {
      target.dispatchEvent(new MouseEvent("click", { ...baseInit, buttons: 0, detail }));
    }
  };

  fireOnce(1);
  if (dbl && button === "left") {
    fireOnce(2);
    target.dispatchEvent(new MouseEvent("dblclick", { ...baseInit, buttons: 0, detail: 2 }));
  }

  return { ok: true, x: cx, y: cy };
}

export function domType(opts) {
  const ref = opts && opts.ref ? String(opts.ref).trim() : "";
  const text = String((opts && opts.text) ?? "");
  const submit = Boolean(opts && opts.submit);

  let el = null;
  if (ref) {
    try {
      el = document.querySelector(`[data-agp-ref="${CSS.escape(ref)}"]`);
    } catch (_err) {
      el = null;
    }
    if (!el) {
      return {
        ok: false,
        error: `Element "${ref}" was not found in the top frame. Run snapshot again (note: iframes are not accessible).`,
      };
    }
    el.scrollIntoView({ block: "center", inline: "center", behavior: "instant" });
    if (typeof el.focus === "function") {
      try {
        el.focus({ preventScroll: true });
      } catch (_err) {
        // Ignore focus error.
      }
    }
  } else {
    el = document.activeElement;
  }

  if (!el || el === document.body || el === document.documentElement) {
    return { ok: false, error: "No focused input element to type into (pass ref or focus an input first)." };
  }

  if (el.isContentEditable) {
    if (typeof el.focus === "function") el.focus({ preventScroll: true });
    document.execCommand("insertText", false, text);
  } else if (el.tagName === "INPUT" || el.tagName === "TEXTAREA") {
    const proto = el.tagName === "TEXTAREA" ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
    const desc = Object.getOwnPropertyDescriptor(proto, "value");
    const current = el.value || "";
    let nextValue = current + text;
    try {
      if (typeof el.selectionStart === "number" && typeof el.selectionEnd === "number") {
        nextValue = current.slice(0, el.selectionStart) + text + current.slice(el.selectionEnd);
      }
    } catch (_err) {
      // Input types like email/number do not expose selectionStart.
    }
    if (desc && desc.set) {
      desc.set.call(el, nextValue);
    } else {
      el.value = nextValue;
    }
    try {
      if (typeof InputEvent === "function") {
        el.dispatchEvent(new InputEvent("input", { bubbles: true, cancelable: true, data: text, inputType: "insertText" }));
      } else {
        el.dispatchEvent(new Event("input", { bubbles: true }));
      }
    } catch (_err) {
      el.dispatchEvent(new Event("input", { bubbles: true }));
    }
    el.dispatchEvent(new Event("change", { bubbles: true }));
  } else {
    el.dispatchEvent(new Event("input", { bubbles: true }));
  }

  if (submit) {
    const enterInit = {
      key: "Enter",
      code: "Enter",
      keyCode: 13,
      which: 13,
      bubbles: true,
      cancelable: true,
      composed: true,
    };
    const kd = new KeyboardEvent("keydown", enterInit);
    el.dispatchEvent(kd);
    el.dispatchEvent(new KeyboardEvent("keypress", enterInit));
    el.dispatchEvent(new KeyboardEvent("keyup", enterInit));
    if (!kd.defaultPrevented && el.form && el.tagName !== "TEXTAREA") {
      if (typeof el.form.requestSubmit === "function") {
        el.form.requestSubmit();
      } else {
        el.form.submit();
      }
    }
  }

  return { ok: true, typed: text.length };
}

export function domKey(parsed) {
  const key = String((parsed && parsed.key) || "");
  const code = String((parsed && parsed.code) || "");
  const keyCode = Number((parsed && parsed.windowsVirtualKeyCode) || 0);
  const modifiers = Number((parsed && parsed.modifiers) || 0);
  const altKey = (modifiers & 1) !== 0;
  const ctrlKey = (modifiers & 2) !== 0;
  const metaKey = (modifiers & 4) !== 0;
  const shiftKey = (modifiers & 8) !== 0;

  const target = document.activeElement || document.body || document.documentElement;
  if (!target) {
    return { ok: false, error: "No target element for key event." };
  }

  const init = {
    key,
    code,
    keyCode,
    which: keyCode,
    altKey,
    ctrlKey,
    metaKey,
    shiftKey,
    bubbles: true,
    cancelable: true,
    composed: true,
  };

  const kd = new KeyboardEvent("keydown", init);
  target.dispatchEvent(kd);
  if ((parsed && parsed.text) || key === "Enter") {
    target.dispatchEvent(new KeyboardEvent("keypress", init));
  }
  target.dispatchEvent(new KeyboardEvent("keyup", init));

  if (!kd.defaultPrevented && key === "Enter" && !altKey && !ctrlKey && !metaKey && !shiftKey) {
    if (target.form && target.tagName !== "TEXTAREA") {
      if (typeof target.form.requestSubmit === "function") {
        target.form.requestSubmit();
      } else {
        target.form.submit();
      }
    }
  } else if (!kd.defaultPrevented && key === "Tab" && !altKey && !ctrlKey && !metaKey) {
    const selector = [
      "a[href]",
      "button:not([disabled])",
      'input:not([disabled]):not([type="hidden"])',
      "select:not([disabled])",
      "textarea:not([disabled])",
      '[tabindex]:not([tabindex="-1"])',
    ].join(",");
    const focusables = Array.from(document.querySelectorAll(selector)).filter((el) => {
      const st = window.getComputedStyle(el);
      if (!st || st.display === "none" || st.visibility === "hidden") return false;
      const r = el.getBoundingClientRect();
      return r.width > 0 || r.height > 0;
    });
    if (focusables.length > 0) {
      const idx = focusables.indexOf(target);
      const step = shiftKey ? -1 : 1;
      const nextIdx = idx < 0 ? (shiftKey ? focusables.length - 1 : 0) : (idx + step + focusables.length) % focusables.length;
      focusables[nextIdx].focus();
    }
  }

  return { ok: true };
}

export function domHover(opts) {
  const ref = opts && opts.ref ? String(opts.ref).trim() : "";
  let target = null;
  let cx = opts && opts.x != null ? Number(opts.x) : 0;
  let cy = opts && opts.y != null ? Number(opts.y) : 0;

  if (ref) {
    try {
      target = document.querySelector(`[data-agp-ref="${CSS.escape(ref)}"]`);
    } catch (_err) {
      target = null;
    }
    if (!target) {
      return {
        ok: false,
        error: `Element "${ref}" was not found in the top frame. Run snapshot again (note: iframes are not accessible).`,
      };
    }
    target.scrollIntoView({ block: "center", inline: "center", behavior: "instant" });
    const rect = target.getBoundingClientRect();
    if (rect.width === 0 && rect.height === 0) {
      return { ok: false, error: `Element "${ref}" is not visible (zero size).` };
    }
    cx = Math.round(rect.left + rect.width / 2);
    cy = Math.round(rect.top + rect.height / 2);
  } else {
    target = document.elementFromPoint(cx, cy) || document.body || document.documentElement;
  }

  if (!target) {
    return { ok: false, error: "No target element for hover." };
  }

  const init = { bubbles: true, cancelable: true, composed: true, view: window, clientX: cx, clientY: cy };
  const enterInit = { bubbles: false, cancelable: false, composed: true, view: window, clientX: cx, clientY: cy };
  if (typeof PointerEvent === "function") {
    target.dispatchEvent(new PointerEvent("pointerover", { ...init, pointerId: 1, pointerType: "mouse", isPrimary: true }));
  }
  target.dispatchEvent(new MouseEvent("mouseover", init));
  if (typeof PointerEvent === "function") {
    target.dispatchEvent(new PointerEvent("pointerenter", { ...enterInit, pointerId: 1, pointerType: "mouse", isPrimary: true }));
  }
  target.dispatchEvent(new MouseEvent("mouseenter", enterInit));
  if (typeof PointerEvent === "function") {
    target.dispatchEvent(new PointerEvent("pointermove", { ...init, pointerId: 1, pointerType: "mouse", isPrimary: true }));
  }
  target.dispatchEvent(new MouseEvent("mousemove", init));

  return { ok: true, x: cx, y: cy };
}

export function domScroll(opts) {
  const ref = opts && opts.ref ? String(opts.ref).trim() : "";
  const dx = Number((opts && opts.dx) || 0);
  const dy = Number((opts && opts.dy) || 0);
  if (ref) {
    let el = null;
    try {
      el = document.querySelector(`[data-agp-ref="${CSS.escape(ref)}"]`);
    } catch (_err) {
      el = null;
    }
    if (!el) {
      return {
        ok: false,
        error: `Element "${ref}" was not found in the top frame. Run snapshot again (note: iframes are not accessible).`,
      };
    }
    const beforeTop = el.scrollTop;
    const beforeLeft = el.scrollLeft;
    el.scrollBy({ left: dx, top: dy, behavior: "instant" });
    if (el.scrollTop === beforeTop && el.scrollLeft === beforeLeft) {
      window.scrollBy({ left: dx, top: dy, behavior: "instant" });
    }
    return { ok: true, dx, dy };
  }
  window.scrollBy({ left: dx, top: dy, behavior: "instant" });
  return { ok: true, dx, dy };
}

// The page half of drag (one function: executeScript sends a function's own source only). opts.mode:
//   "plan"    where the drag starts and ends — { ref | x, y } to { toRef | toX, toY | dx, dy }, through `via` points —
//             and the dragstart probe armed. An element is scrolled into view only when that can't move a point the
//             agent gave: the source for a target element (both ends in view if they fit) or for an offset;
//   "locate"  where the target element `ref` is now: its middle if it can be seen, else the edge of what can be seen
//             toward it (the pointer waits there for the page to scroll);
//   "probe"   whether the page started a native drag (a dragstart it didn't cancel) since "plan".
export function dragPage(opts) {
  const o = opts || {};
  const win = window;
  const vw = win.innerWidth;
  const vh = win.innerHeight;
  const find = (ref) => {
    try {
      return document.querySelector(`[data-agp-ref="${CSS.escape(String(ref))}"]`);
    } catch (_err) {
      return null;
    }
  };
  const missing = (ref) => ({
    ok: false,
    error: `Element "${ref}" was not found in the top frame. Run snapshot again (note: iframes are not accessible).`,
  });
  // the part of the window el can be seen in: the viewport cut by every ancestor that clips its overflow
  const clipOf = (el) => {
    const c = { left: 0, top: 0, right: vw, bottom: vh };
    for (let p = el.parentElement; p && p !== document.body && p !== document.documentElement; p = p.parentElement) {
      const s = getComputedStyle(p);
      if (s.overflowX === "visible" && s.overflowY === "visible") continue;
      const r = p.getBoundingClientRect();
      c.left = Math.max(c.left, r.left + p.clientLeft);
      c.top = Math.max(c.top, r.top + p.clientTop);
      c.right = Math.min(c.right, r.left + p.clientLeft + p.clientWidth);
      c.bottom = Math.min(c.bottom, r.top + p.clientTop + p.clientHeight);
    }
    return c;
  };
  // { x, y, visible, edge }: the middle of el (of its part that can be seen when only a part can), and the point at
  // the edge of what can be seen toward it
  const boxOf = (el) => {
    const r = el.getBoundingClientRect();
    if (r.width === 0 && r.height === 0) return null;
    const c = clipOf(el);
    const mid = { x: r.left + r.width / 2, y: r.top + r.height / 2 };
    const l = Math.max(r.left, c.left);
    const t = Math.max(r.top, c.top);
    const rr = Math.min(r.right, c.right);
    const b = Math.min(r.bottom, c.bottom);
    const seenW = rr - l;
    const seenH = b - t;
    const inside = mid.x >= c.left && mid.x < c.right && mid.y >= c.top && mid.y < c.bottom;
    const visible = inside || (seenW >= Math.min(r.width, 16) && seenH >= Math.min(r.height, 16) && seenW > 0 && seenH > 0);
    const at = inside ? mid : visible ? { x: (l + rr) / 2, y: (t + b) / 2 } : mid;
    const inset = Math.max(1, Math.min(10, (c.right - c.left) / 4, (c.bottom - c.top) / 4));
    const edge = {
      x: Math.round(Math.min(Math.max(mid.x, c.left + inset), c.right - inset)),
      y: Math.round(Math.min(Math.max(mid.y, c.top + inset), c.bottom - inset)),
    };
    return { x: Math.round(at.x), y: Math.round(at.y), visible, edge };
  };
  const inWindow = (p) => p.x >= 0 && p.y >= 0 && p.x < vw && p.y < vh;
  const outside = (what, p) => ({
    ok: false,
    error: `${what} (${Math.round(p.x)}, ${Math.round(p.y)}) is outside the window (${vw}×${vh}): scroll first ` +
      "(browser_act scroll), or drag to an element (to: a ref) — then the page scrolls while dragging.",
  });

  if (o.mode === "probe") {
    const probe = win.__agpDragProbe;
    if (probe) win.removeEventListener("dragstart", probe.fn, true);
    win.__agpDragProbe = null;
    return { ok: true, started: Boolean(probe && probe.ev && !probe.ev.defaultPrevented) };
  }

  if (o.mode === "locate") {
    const el = find(o.ref);
    if (!el) return missing(o.ref);
    const box = boxOf(el);
    if (!box) return { ok: false, error: `Element "${o.ref}" is not visible (zero size).` };
    return { ok: true, ...box };
  }

  const toRef = o.toRef ? String(o.toRef) : "";
  const hasPoint = (a, b) => a != null && b != null && a !== "" && b !== "" && Number.isFinite(Number(a)) && Number.isFinite(Number(b));
  const toPoint = hasPoint(o.toX, o.toY);
  const offset = !toRef && !toPoint && (Number(o.dx) || Number(o.dy));
  const via = (Array.isArray(o.via) ? o.via : []).map((p) => ({ x: Number(p[0]), y: Number(p[1]) }));
  if (via.some((p) => !Number.isFinite(p.x) || !Number.isFinite(p.y))) return { ok: false, error: "path takes points \"x,y x,y …\"." };
  if (!toRef && !toPoint && !offset && !via.length) {
    return { ok: false, error: "drag needs where to: to (an element ref or \"x,y\"), dx/dy, or path." };
  }
  const target = toRef ? find(toRef) : null;
  if (toRef && !target) return missing(toRef);

  let from;
  let src = null;
  if (o.ref) {
    src = find(o.ref);
    if (!src) return missing(o.ref);
    if (target || offset) src.scrollIntoView({ block: "center", inline: "center", behavior: "instant" });
    let box = boxOf(src);
    if (!box) return { ok: false, error: `Element "${o.ref}" is not visible (zero size).` };
    if (target && !boxOf(target)?.visible) {
      // both ends in view when they fit; else the source at the edge away from the target, which the drag scrolls to
      target.scrollIntoView({ block: "nearest", inline: "nearest", behavior: "instant" });
      if (!boxOf(src).visible) src.scrollIntoView({ block: "nearest", inline: "nearest", behavior: "instant" });
      box = boxOf(src);
    }
    if (!box.visible) {
      return {
        ok: false,
        error: `Element "${o.ref}" is out of view, and a drag to a point doesn't scroll (the point would move): ` +
          "scroll to it first (browser_act scroll), or drag it by an offset (dx/dy) or to an element (to: a ref).",
      };
    }
    from = { x: box.x, y: box.y };
  } else {
    if (!hasPoint(o.x, o.y)) return { ok: false, error: "drag needs where from: ref, or x and y." };
    from = { x: Number(o.x), y: Number(o.y) };
    if (!inWindow(from)) return outside("The start", from);
  }

  let to = null;
  let aim = null;
  let toVisible = true;
  if (target) {
    const box = boxOf(target);
    if (!box) return { ok: false, error: `Element "${toRef}" is not visible (zero size).` };
    toVisible = box.visible;
    aim = box.visible ? { x: box.x, y: box.y } : box.edge;
  } else if (toPoint) {
    to = { x: Number(o.toX), y: Number(o.toY) };
  } else if (offset) {
    to = { x: from.x + (Number(o.dx) || 0), y: from.y + (Number(o.dy) || 0) };
  }
  for (const p of via) if (!inWindow(p)) return outside("A path point", p);
  if (to && !inWindow(to)) return outside("The end", to);
  if (!target && !to) to = via[via.length - 1];

  // armed before the button goes down; "probe" reads it once the pointer has moved
  if (win.__agpDragProbe) win.removeEventListener("dragstart", win.__agpDragProbe.fn, true);
  const probe = { ev: null, fn: (e) => { if (!probe.ev) probe.ev = e; } };
  win.__agpDragProbe = probe;
  win.addEventListener("dragstart", probe.fn, true);

  return {
    ok: true,
    from,
    to,
    via: target || via.length === 0 || to !== via[via.length - 1] ? via : via.slice(0, -1),
    aim,
    toVisible,
    viewport: { w: vw, h: vh },
  };
}

// DOM events (untrusted) for drag and hold, when a background tab doesn't take real input in time. opts: { kind:
// "drag" | "hold", from, to, via, button, flags (modifier keys), hold | ms }. A native drag (draggable="true") gets
// HTML5 drag events with one DataTransfer, any other a pointer / mouse drag.
export async function domGesture(opts) {
  const o = opts || {};
  const right = o.button === "right";
  const btn = right ? 2 : 0;
  const mask = right ? 2 : 1;
  const flags = o.flags || {};
  const sleep = (ms) => new Promise((r) => setTimeout(r, Math.max(0, Number(ms) || 0)));
  const at = (p) => document.elementFromPoint(p.x, p.y) || document.body || document.documentElement;
  const init = (p, buttons, extra = {}) => ({
    bubbles: true, cancelable: true, composed: true, view: window, clientX: p.x, clientY: p.y, screenX: p.x,
    screenY: p.y, button: btn, buttons, ...flags, ...extra,
  });
  const pointer = (type, el, p, buttons) => {
    if (typeof PointerEvent === "function") {
      el.dispatchEvent(new PointerEvent(type, init(p, buttons, { pointerId: 1, pointerType: "mouse", isPrimary: true })));
    }
  };
  const mouse = (type, el, p, buttons, detail = 0) => el.dispatchEvent(new MouseEvent(type, init(p, buttons, { detail })));
  const from = { x: Number(o.from.x), y: Number(o.from.y) };
  const src = at(from);
  pointer("pointerover", src, from, 0);
  mouse("mouseover", src, from, 0);
  pointer("pointerdown", src, from, mask);
  mouse("mousedown", src, from, mask, 1);

  if (o.kind === "hold") {
    await sleep(o.ms);
    const el = at(from);
    pointer("pointerup", el, from, 0);
    mouse("mouseup", el, from, 0, 1);
    mouse(right ? "contextmenu" : "click", el, from, 0, 1);
    return { ok: true, x: Math.round(from.x), y: Math.round(from.y), heldMs: Number(o.ms) || 0 };
  }

  if (Number(o.hold) > 0) await sleep(o.hold);
  const points = [];
  let cur = from;
  for (const p of [...(o.via || []), o.to]) {
    const n = Math.max(1, Math.ceil(Math.hypot(p.x - cur.x, p.y - cur.y) / 12));
    for (let i = 1; i <= n; i += 1) points.push({ x: cur.x + ((p.x - cur.x) * i) / n, y: cur.y + ((p.y - cur.y) * i) / n });
    cur = p;
  }
  const end = points[points.length - 1] || from;
  const draggable = !right && src.closest ? src.closest('[draggable="true"]') : null;
  if (draggable && typeof DragEvent === "function" && typeof DataTransfer === "function") {
    const dt = new DataTransfer();
    const dragInit = (p) => init(p, mask, { dataTransfer: dt });
    if (!draggable.dispatchEvent(new DragEvent("dragstart", dragInit(from)))) {
      mouse("mouseup", at(from), from, 0, 1);
      return { ok: true, kind: "html5", x: Math.round(from.x), y: Math.round(from.y), note: "the page cancelled the drag" };
    }
    pointer("pointercancel", src, from, 0);
    let over = null;
    let canDrop = false;
    for (const p of points) {
      const el = at(p);
      if (el !== over) {
        if (over) over.dispatchEvent(new DragEvent("dragleave", dragInit(p)));
        el.dispatchEvent(new DragEvent("dragenter", dragInit(p)));
        over = el;
      }
      canDrop = !el.dispatchEvent(new DragEvent("dragover", dragInit(p)));  // a cancelled dragover allows the drop
      draggable.dispatchEvent(new DragEvent("drag", dragInit(p)));
    }
    if (over && canDrop) over.dispatchEvent(new DragEvent("drop", dragInit(end)));
    else if (over) over.dispatchEvent(new DragEvent("dragleave", dragInit(end)));
    draggable.dispatchEvent(new DragEvent("dragend", init(end, 0, { dataTransfer: dt })));
    return { ok: true, kind: "html5", x: Math.round(end.x), y: Math.round(end.y), dropped: canDrop };
  }
  for (const p of points) {
    const el = at(p);
    pointer("pointermove", el, p, mask);
    mouse("mousemove", el, p, mask);
  }
  const el = at(end);
  pointer("pointerup", el, end, 0);
  mouse("mouseup", el, end, 0, 1);
  return { ok: true, kind: "mouse", x: Math.round(end.x), y: Math.round(end.y) };
}
