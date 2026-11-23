/* Quicksilver Shell — small UI helpers shared by pages. */
"use strict";

const QSIcons = {
  plus: '<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round"><path d="M8 3v10M3 8h10"/></svg>',
  gear: '<svg viewBox="0 0 16 16" fill="currentColor"><path fill-rule="evenodd" d="M6.7 1h2.6l.4 1.9c.4.15.8.37 1.15.62l1.85-.62 1.3 2.25-1.46 1.3a4.7 4.7 0 0 1 0 1.3l1.46 1.3-1.3 2.25-1.85-.62c-.35.25-.75.47-1.15.62L9.3 15H6.7l-.4-1.9a4.6 4.6 0 0 1-1.15-.62l-1.85.62-1.3-2.25 1.46-1.3a4.7 4.7 0 0 1 0-1.3L2 6.95l1.3-2.25 1.85.62c.35-.25.75-.47 1.15-.62L6.7 1zM8 10.4a2.4 2.4 0 1 0 0-4.8 2.4 2.4 0 0 0 0 4.8z"/></svg>',
  compass: '<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.4"><circle cx="8" cy="8" r="6.2"/><path d="M10.6 5.4 9.1 9.1 5.4 10.6l1.5-3.7z" fill="currentColor" stroke-linejoin="round"/></svg>',
  search: '<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round"><circle cx="7" cy="7" r="4.6"/><path d="m10.5 10.5 3.5 3.5"/></svg>',
  close: '<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round"><path d="m4 4 8 8M12 4l-8 8"/></svg>',
  folder: '<svg viewBox="0 0 16 16" fill="currentColor"><path d="M1.5 4A1.5 1.5 0 0 1 3 2.5h3.1l1.6 1.6H13A1.5 1.5 0 0 1 14.5 5.6v6.9A1.5 1.5 0 0 1 13 14H3a1.5 1.5 0 0 1-1.5-1.5z"/></svg>',
  back: '<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"><path d="M10 3 5 8l5 5"/></svg>',
  edit: '<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linejoin="round"><path d="M10.5 2.5 13.5 5.5 5.5 13.5H2.5v-3z"/></svg>',
  trash: '<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linecap="round"><path d="M2.5 4h11M6 4V2.5h4V4M4 4l.7 9.5h6.6L12 4"/></svg>',
  star: '<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linejoin="round"><path d="m8 1.8 1.9 3.9 4.3.6-3.1 3 .7 4.3L8 11.6l-3.8 2 .7-4.3-3.1-3 4.3-.6z"/></svg>',
  starFill: '<svg viewBox="0 0 16 16" fill="currentColor"><path d="m8 1.8 1.9 3.9 4.3.6-3.1 3 .7 4.3L8 11.6l-3.8 2 .7-4.3-3.1-3 4.3-.6z"/></svg>',
  open: '<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round"><path d="M9 2.5h4.5V7M13.5 2.5 7 9M11.5 9.5v3.5a.5.5 0 0 1-.5.5H3a.5.5 0 0 1-.5-.5V5a.5.5 0 0 1 .5-.5h3.5"/></svg>',
  calendar: '<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.4"><rect x="2" y="3" width="12" height="11" rx="2"/><path d="M2 6.5h12M5.5 1.5v3M10.5 1.5v3"/></svg>',
  refresh: '<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round"><path d="M13 8a5 5 0 1 1-1.5-3.6M13 2.5v3h-3"/></svg>',
};

function qsEl(html) {
  const t = document.createElement("template");
  t.innerHTML = html.trim();
  return t.content.firstElementChild;
}

function qsToast(text, ms = 2200) {
  const t = qsEl(`<div class="toast" role="status">${qsEscape(text)}</div>`);
  document.body.append(t);
  setTimeout(() => t.remove(), ms);
}

const QS_MONO_COLORS = ["#3b82a6", "#6b5bd6", "#c2556f", "#2f9c7d", "#b7791f", "#4a6fd1", "#8b5cf6", "#0f8b8d", "#c05621", "#5a67d8"];
function qsMonogram(name, size = 28) {
  const n = String(name || "?").trim();
  const ch = (n.match(/[\p{L}\p{N}]/u) || ["?"])[0];
  let h = 0; for (const c of n) h = (h * 31 + c.codePointAt(0)) >>> 0;
  const el = document.createElement("span");
  el.className = "monogram";
  el.style.cssText = `width:${size}px;height:${size}px;font-size:${Math.round(size * 0.48)}px;background:${QS_MONO_COLORS[h % QS_MONO_COLORS.length]}`;
  el.textContent = ch;
  return el;
}

/* Favicon element: monogram first, swapped for the real icon once resolved. */
function qsFaviconEl(url, name, size) {
  const wrap = document.createElement("span");
  wrap.className = "fav-wrap";
  wrap.style.cssText = `display:inline-grid;place-items:center;width:${size}px;height:${size}px;flex:none`;
  wrap.append(qsMonogram(name || qsHost(url), size));
  browser.runtime.sendMessage({ type: "favicon", url }).then(data => {
    if (!data) return;
    const img = new Image(size, size);
    img.className = "favicon";
    img.style.width = img.style.height = size + "px";
    img.alt = "";
    img.onload = () => { if (img.naturalWidth > 1) wrap.replaceChildren(img); };
    img.src = data;
  }).catch(() => {});
  return wrap;
}

function qsApplyAccent(accent) {
  const root = document.documentElement;
  root.style.setProperty("--accent", accent);
  // pick readable ink colour on top of the accent
  const [r, g, b] = [1, 3, 5].map(i => parseInt(accent.slice(i, i + 2), 16) / 255);
  const lum = 0.2126 * r + 0.7152 * g + 0.0722 * b;
  root.style.setProperty("--accent-ink", lum > 0.55 ? "#071a1f" : "#ffffff");
}

function qsApplyMode(mode) {
  const root = document.documentElement;
  if (mode === "dark") root.dataset.mode = "dark";
  else delete root.dataset.mode;
}
