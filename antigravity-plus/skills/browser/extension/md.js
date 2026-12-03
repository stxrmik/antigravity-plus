// Safe, zero-innerHTML Markdown renderer for Antigravity Plus.
// Builds DOM nodes directly using createElement / createTextNode.
// Links are strictly restricted to http:// and https:// URLs.

export function isSafeHttpUrl(raw) {
  const s = String(raw || "").trim();
  if (!s) return false;
  try {
    const parsed = new URL(s);
    return parsed.protocol === "http:" || parsed.protocol === "https:";
  } catch (_err) {
    return false;
  }
}

function appendInline(parent, text) {
  const src = String(text || "");
  // Matches: `code`, **bold**, *italic*, [label](url), or bare https?://url
  const tokenRe =
    /(`[^`\n]+`|\*\*[^*\n]+\*\*|\*[^*\n]+\*|\[([^\]\n]+)\]\(([^)\s]+)\)|(https?:\/\/[^\s<>()]+))/g;
  let lastIndex = 0;
  let match;

  while ((match = tokenRe.exec(src)) !== null) {
    if (match.index > lastIndex) {
      parent.appendChild(document.createTextNode(src.slice(lastIndex, match.index)));
    }
    const full = match[0];

    if (full.startsWith("`") && full.endsWith("`")) {
      const code = document.createElement("code");
      code.className = "md-inline-code";
      code.textContent = full.slice(1, -1);
      parent.appendChild(code);
    } else if (full.startsWith("**") && full.endsWith("**")) {
      const strong = document.createElement("strong");
      strong.textContent = full.slice(2, -2);
      parent.appendChild(strong);
    } else if (full.startsWith("*") && full.endsWith("*")) {
      const em = document.createElement("em");
      em.textContent = full.slice(1, -1);
      parent.appendChild(em);
    } else if (match[2] !== undefined && match[3] !== undefined) {
      const label = match[2];
      const href = match[3];
      if (isSafeHttpUrl(href)) {
        const a = document.createElement("a");
        a.href = href;
        a.target = "_blank";
        a.rel = "noopener noreferrer";
        a.className = "md-link";
        a.textContent = label;
        parent.appendChild(a);
      } else {
        parent.appendChild(document.createTextNode(label));
      }
    } else if (match[4] !== undefined) {
      let href = match[4];
      let trail = "";
      while (/[.,;:!?)]$/.test(href)) {
        trail = href.slice(-1) + trail;
        href = href.slice(0, -1);
      }
      if (isSafeHttpUrl(href)) {
        const a = document.createElement("a");
        a.href = href;
        a.target = "_blank";
        a.rel = "noopener noreferrer";
        a.className = "md-link";
        a.textContent = href;
        parent.appendChild(a);
        if (trail) parent.appendChild(document.createTextNode(trail));
      } else {
        parent.appendChild(document.createTextNode(full));
      }
    } else {
      parent.appendChild(document.createTextNode(full));
    }

    lastIndex = tokenRe.lastIndex;
  }

  if (lastIndex < src.length) {
    parent.appendChild(document.createTextNode(src.slice(lastIndex)));
  }
}

function makeCodeBlock(lang, codeText, copyLabel = "Copy", copiedLabel = "Copied") {
  const wrap = document.createElement("div");
  wrap.className = "md-code-block";

  const bar = document.createElement("div");
  bar.className = "md-code-bar";

  const langEl = document.createElement("span");
  langEl.className = "md-code-lang";
  langEl.textContent = lang || "code";

  const btn = document.createElement("button");
  btn.type = "button";
  btn.className = "md-copy-btn";
  btn.textContent = copyLabel;
  btn.addEventListener("click", () => {
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(codeText).then(() => {
        btn.textContent = copiedLabel;
        setTimeout(() => {
          btn.textContent = copyLabel;
        }, 1400);
      }).catch(() => {});
    }
  });

  bar.appendChild(langEl);
  bar.appendChild(btn);

  const pre = document.createElement("pre");
  const code = document.createElement("code");
  code.textContent = codeText;
  pre.appendChild(code);

  wrap.appendChild(bar);
  wrap.appendChild(pre);
  return wrap;
}

export function renderMarkdown(text, opts = {}) {
  const copyLabel = opts.copyLabel || "Copy";
  const copiedLabel = opts.copiedLabel || "Copied";
  const frag = document.createDocumentFragment();
  const lines = String(text || "").replace(/\r\n/g, "\n").split("\n");

  let i = 0;
  while (i < lines.length) {
    const line = lines[i];

    // Fenced code block
    const fenceMatch = line.match(/^```([A-Za-z0-9_+-]*)\s*$/);
    if (fenceMatch) {
      const lang = fenceMatch[1] || "";
      const codeLines = [];
      i += 1;
      while (i < lines.length && !/^```\s*$/.test(lines[i])) {
        codeLines.push(lines[i]);
        i += 1;
      }
      if (i < lines.length) i += 1; // consume closing fence
      frag.appendChild(makeCodeBlock(lang, codeLines.join("\n"), copyLabel, copiedLabel));
      continue;
    }

    // Blank line
    if (!line.trim()) {
      i += 1;
      continue;
    }

    // Heading (# .. ####)
    const headingMatch = line.match(/^(#{1,4})\s+(.+)$/);
    if (headingMatch) {
      const level = Math.min(4, headingMatch[1].length);
      const h = document.createElement(`h${level + 1}`);
      h.className = `md-h md-h${level}`;
      appendInline(h, headingMatch[2].trim());
      frag.appendChild(h);
      i += 1;
      continue;
    }

    // Horizontal rule
    if (/^(\s*[-*_]\s*){3,}$/.test(line)) {
      const hr = document.createElement("hr");
      hr.className = "md-hr";
      frag.appendChild(hr);
      i += 1;
      continue;
    }

    // Blockquote
    if (/^>\s?/.test(line)) {
      const bq = document.createElement("blockquote");
      bq.className = "md-quote";
      const qLines = [];
      while (i < lines.length && /^>\s?/.test(lines[i])) {
        qLines.push(lines[i].replace(/^>\s?/, ""));
        i += 1;
      }
      appendInline(bq, qLines.join("\n"));
      frag.appendChild(bq);
      continue;
    }

    // Unordered list
    if (/^\s*[-*+]\s+/.test(line)) {
      const ul = document.createElement("ul");
      ul.className = "md-list";
      while (i < lines.length && /^\s*[-*+]\s+/.test(lines[i])) {
        const li = document.createElement("li");
        appendInline(li, lines[i].replace(/^\s*[-*+]\s+/, ""));
        ul.appendChild(li);
        i += 1;
      }
      frag.appendChild(ul);
      continue;
    }

    // Ordered list
    if (/^\s*\d+\.\s+/.test(line)) {
      const ol = document.createElement("ol");
      ol.className = "md-list";
      while (i < lines.length && /^\s*\d+\.\s+/.test(lines[i])) {
        const li = document.createElement("li");
        appendInline(li, lines[i].replace(/^\s*\d+\.\s+/, ""));
        ol.appendChild(li);
        i += 1;
      }
      frag.appendChild(ol);
      continue;
    }

    // Paragraph (collect consecutive plain lines)
    const pLines = [];
    while (
      i < lines.length &&
      lines[i].trim() &&
      !/^```/.test(lines[i]) &&
      !/^#{1,4}\s+/.test(lines[i]) &&
      !/^>\s?/.test(lines[i]) &&
      !/^\s*[-*+]\s+/.test(lines[i]) &&
      !/^\s*\d+\.\s+/.test(lines[i]) &&
      !/^(\s*[-*_]\s*){3,}$/.test(lines[i])
    ) {
      pLines.push(lines[i]);
      i += 1;
    }
    const p = document.createElement("p");
    p.className = "md-p";
    for (let j = 0; j < pLines.length; j += 1) {
      if (j > 0) p.appendChild(document.createElement("br"));
      appendInline(p, pLines[j]);
    }
    frag.appendChild(p);
  }

  return frag;
}
