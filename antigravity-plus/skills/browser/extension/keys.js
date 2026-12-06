// Key combo parser for Chrome DevTools Protocol Input.dispatchKeyEvent.
// Modifiers bitmask: Alt=1, Control=2, Meta=4, Shift=8.

const MODIFIER_BITS = {
  alt: 1,
  option: 1,
  ctrl: 2,
  control: 2,
  meta: 4,
  cmd: 4,
  command: 4,
  super: 4,
  win: 4,
  shift: 8,
};

const SPECIAL_KEYS = {
  enter: { key: "Enter", code: "Enter", keyCode: 13, text: "\r" },
  return: { key: "Enter", code: "Enter", keyCode: 13, text: "\r" },
  tab: { key: "Tab", code: "Tab", keyCode: 9 },
  escape: { key: "Escape", code: "Escape", keyCode: 27 },
  esc: { key: "Escape", code: "Escape", keyCode: 27 },
  backspace: { key: "Backspace", code: "Backspace", keyCode: 8 },
  delete: { key: "Delete", code: "Delete", keyCode: 46 },
  del: { key: "Delete", code: "Delete", keyCode: 46 },
  space: { key: " ", code: "Space", keyCode: 32, text: " " },
  " ": { key: " ", code: "Space", keyCode: 32, text: " " },
  arrowup: { key: "ArrowUp", code: "ArrowUp", keyCode: 38 },
  up: { key: "ArrowUp", code: "ArrowUp", keyCode: 38 },
  arrowdown: { key: "ArrowDown", code: "ArrowDown", keyCode: 40 },
  down: { key: "ArrowDown", code: "ArrowDown", keyCode: 40 },
  arrowleft: { key: "ArrowLeft", code: "ArrowLeft", keyCode: 37 },
  left: { key: "ArrowLeft", code: "ArrowLeft", keyCode: 37 },
  arrowright: { key: "ArrowRight", code: "ArrowRight", keyCode: 39 },
  right: { key: "ArrowRight", code: "ArrowRight", keyCode: 39 },
  home: { key: "Home", code: "Home", keyCode: 36 },
  end: { key: "End", code: "End", keyCode: 35 },
  pageup: { key: "PageUp", code: "PageUp", keyCode: 33 },
  pagedown: { key: "PageDown", code: "PageDown", keyCode: 34 },
  insert: { key: "Insert", code: "Insert", keyCode: 45 },
  f1: { key: "F1", code: "F1", keyCode: 112 },
  f2: { key: "F2", code: "F2", keyCode: 113 },
  f3: { key: "F3", code: "F3", keyCode: 114 },
  f4: { key: "F4", code: "F4", keyCode: 115 },
  f5: { key: "F5", code: "F5", keyCode: 116 },
  f6: { key: "F6", code: "F6", keyCode: 117 },
  f7: { key: "F7", code: "F7", keyCode: 118 },
  f8: { key: "F8", code: "F8", keyCode: 119 },
  f9: { key: "F9", code: "F9", keyCode: 120 },
  f10: { key: "F10", code: "F10", keyCode: 121 },
  f11: { key: "F11", code: "F11", keyCode: 122 },
  f12: { key: "F12", code: "F12", keyCode: 123 },
};

const PUNCTUATION = {
  "-": { code: "Minus", keyCode: 189, shift: false },
  "_": { code: "Minus", keyCode: 189, shift: true },
  "=": { code: "Equal", keyCode: 187, shift: false },
  "+": { code: "Equal", keyCode: 187, shift: true },
  "[": { code: "BracketLeft", keyCode: 219, shift: false },
  "{": { code: "BracketLeft", keyCode: 219, shift: true },
  "]": { code: "BracketRight", keyCode: 221, shift: false },
  "}": { code: "BracketRight", keyCode: 221, shift: true },
  "\\": { code: "Backslash", keyCode: 220, shift: false },
  "|": { code: "Backslash", keyCode: 220, shift: true },
  ";": { code: "Semicolon", keyCode: 186, shift: false },
  ":": { code: "Semicolon", keyCode: 186, shift: true },
  "'": { code: "Quote", keyCode: 222, shift: false },
  "\"": { code: "Quote", keyCode: 222, shift: true },
  ",": { code: "Comma", keyCode: 188, shift: false },
  "<": { code: "Comma", keyCode: 188, shift: true },
  ".": { code: "Period", keyCode: 190, shift: false },
  ">": { code: "Period", keyCode: 190, shift: true },
  "/": { code: "Slash", keyCode: 191, shift: false },
  "?": { code: "Slash", keyCode: 191, shift: true },
  "`": { code: "Backquote", keyCode: 192, shift: false },
  "~": { code: "Backquote", keyCode: 192, shift: true },
  "!": { code: "Digit1", keyCode: 49, shift: true },
  "@": { code: "Digit2", keyCode: 50, shift: true },
  "#": { code: "Digit3", keyCode: 51, shift: true },
  "$": { code: "Digit4", keyCode: 52, shift: true },
  "%": { code: "Digit5", keyCode: 53, shift: true },
  "^": { code: "Digit6", keyCode: 54, shift: true },
  "&": { code: "Digit7", keyCode: 55, shift: true },
  "*": { code: "Digit8", keyCode: 56, shift: true },
  "(": { code: "Digit9", keyCode: 57, shift: true },
  ")": { code: "Digit0", keyCode: 48, shift: true },
};

const EDITING_COMMANDS = {
  a: "selectAll",
  c: "copy",
  v: "paste",
  x: "cut",
  z: "undo",
  y: "redo",
};

export function parseKeyCombo(spec) {
  const raw = String(spec || "").trim();
  if (!raw) {
    throw new Error("Key specification is empty.");
  }

  // Handle literal "+" or combinations like "ctrl++".
  let parts;
  if (raw === "+") {
    parts = ["+"];
  } else if (raw.endsWith("++")) {
    parts = raw.slice(0, -2).split("+").filter(Boolean);
    parts.push("+");
  } else {
    parts = raw.split("+").map((p) => p.trim()).filter(Boolean);
  }

  let modifiers = 0;
  let mainToken = "";

  for (let i = 0; i < parts.length; i += 1) {
    const token = parts[i];
    const lower = token.toLowerCase();
    const isLast = i === parts.length - 1;
    if (!isLast && Object.prototype.hasOwnProperty.call(MODIFIER_BITS, lower)) {
      modifiers |= MODIFIER_BITS[lower];
    } else if (isLast) {
      mainToken = token;
    } else {
      throw new Error(`Unknown modifier "${token}" in key combo "${raw}".`);
    }
  }

  if (!mainToken) {
    throw new Error(`Missing key in combo "${raw}".`);
  }

  const lowerMain = mainToken.toLowerCase();
  if (Object.prototype.hasOwnProperty.call(SPECIAL_KEYS, lowerMain)) {
    const entry = SPECIAL_KEYS[lowerMain];
    const hasNonShiftMod = (modifiers & (1 | 2 | 4)) !== 0;
    return {
      modifiers,
      key: entry.key,
      code: entry.code,
      windowsVirtualKeyCode: entry.keyCode,
      text: !hasNonShiftMod && entry.text ? entry.text : undefined,
      commands: undefined,
    };
  }

  if (mainToken.length === 1) {
    let ch = mainToken;
    const upper = ch.toUpperCase();
    const lower = ch.toLowerCase();
    const isLetter = upper >= "A" && upper <= "Z";
    const isDigit = ch >= "0" && ch <= "9";
    if (isLetter) {
      if (ch === upper && ch !== lower) {
        modifiers |= MODIFIER_BITS.shift;
      } else if ((modifiers & MODIFIER_BITS.shift) !== 0) {
        ch = upper;
      }
    }
    const hasNonShiftMod = (modifiers & (1 | 2 | 4)) !== 0;
    let code = "";
    let keyCode = upper.charCodeAt(0);
    if (isLetter) {
      code = `Key${upper}`;
    } else if (isDigit) {
      code = `Digit${ch}`;
    } else if (Object.prototype.hasOwnProperty.call(PUNCTUATION, ch)) {
      const p = PUNCTUATION[ch];
      code = p.code;
      keyCode = p.keyCode;
      if (p.shift) {
        modifiers |= MODIFIER_BITS.shift;
      }
    }

    // CDP Input.dispatchKeyEvent requires explicit `commands` on macOS for Cmd+A/C/V/X/Z.
    let commands;
    const hasCtrlOrMeta = (modifiers & (MODIFIER_BITS.ctrl | MODIFIER_BITS.meta)) !== 0;
    const hasAlt = (modifiers & MODIFIER_BITS.alt) !== 0;
    const hasShift = (modifiers & MODIFIER_BITS.shift) !== 0;
    if (isLetter && hasCtrlOrMeta && !hasAlt) {
      if (lower === "z" && hasShift) {
        commands = ["redo"];
      } else if (!hasShift && Object.prototype.hasOwnProperty.call(EDITING_COMMANDS, lower)) {
        commands = [EDITING_COMMANDS[lower]];
      }
    }

    return {
      modifiers,
      key: ch,
      code,
      windowsVirtualKeyCode: keyCode,
      text: hasNonShiftMod ? undefined : ch,
      commands,
    };
  }

  throw new Error(`Unsupported key "${mainToken}" in combo "${raw}".`);
}

// Keys held down during a click, drag or hold: "shift", "alt+shift", "cmd"… → the CDP bitmask (`mask`) and the
// MouseEvent flags a DOM event needs (`flags`). An unknown word is an error that names the known ones.
export function parseModifiers(spec) {
  const flags = { altKey: false, ctrlKey: false, metaKey: false, shiftKey: false };
  const flag = { 1: "altKey", 2: "ctrlKey", 4: "metaKey", 8: "shiftKey" };
  let mask = 0;
  for (const word of String(spec || "").split(/[+,\s]+/).map((w) => w.trim().toLowerCase()).filter(Boolean)) {
    if (!Object.prototype.hasOwnProperty.call(MODIFIER_BITS, word)) {
      throw new Error(`Unknown modifier key "${word}": use shift, alt (option), ctrl or meta (cmd), joined with "+".`);
    }
    mask |= MODIFIER_BITS[word];
    flags[flag[MODIFIER_BITS[word]]] = true;
  }
  return { mask, flags };
}
