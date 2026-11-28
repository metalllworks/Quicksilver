"use strict";
if (!window.qs) {
  const handlers = {};
  window.qs = { cmd: (op, a) => webkit.messageHandlers.qs.postMessage(JSON.stringify({ op, a: a === undefined ? null : a })), on: (ch, fn) => { handlers[ch] = fn; } };
  window.__qsEmit = (ch, d) => { if (handlers[ch]) handlers[ch](d); };
}
const $ = s => document.querySelector(s), q = new URLSearchParams(location.search);
if (q.get("private")) document.documentElement.classList.add("private");
if (q.get("tor")) document.documentElement.classList.add("tor");
if (q.get("mac")) document.documentElement.classList.add("mac");
let S = null, editing = false;
const url = $("#url");
url.addEventListener("focus", () => { editing = true; url.select(); });
url.addEventListener("blur", () => { editing = false; if (S) url.value = S.url; });
$("#urlform").addEventListener("submit", e => { e.preventDefault(); qs.cmd("go", url.value); url.blur(); });
$("#back").onclick = () => qs.cmd("back"); $("#fwd").onclick = () => qs.cmd("fwd"); $("#reload").onclick = () => qs.cmd("reload");
$("#newtab").onclick = () => qs.cmd("new");
/* Menus draw over the page: while one is open, main keeps this layer on top (see Win.overlay). */
let menuOpen = false, popupOpen = false;
const syncMenus = () => { const o = !$("#pop").hidden || !$("#extpop").hidden; if (o !== menuOpen) { menuOpen = o; qs.cmd("menu", o); } };
const toggle = (id, e) => { e?.stopPropagation(); const el = $(id), show = el.hidden; $("#pop").hidden = $("#extpop").hidden = true; el.hidden = !show; if (show && id === "#extpop") fillExtPop(); syncMenus(); };
$("#menu").onclick = e => toggle("#pop", e);
$("#extbtn").onclick = e => toggle("#extpop", e);
qs.on("ext-panel", () => toggle("#extpop"));
/* Where the page can't sit under a see-through toolbar layer, main sends a picture of it to draw behind the menus instead. */
qs.on("overlay", o => {
  const on = typeof o === "object" ? !!o.on : !!o, b = document.body.style;
  document.documentElement.classList.toggle("overlay", on);
  if (on && o.shot) { b.backgroundImage = `url(${o.shot})`; b.backgroundPosition = `${o.x}px ${o.y}px`; b.backgroundSize = `${o.w}px ${o.h}px`; b.backgroundRepeat = "no-repeat"; }
  else b.backgroundImage = "";
  if (!on) popupOpen = false;
});
document.addEventListener("mousedown", e => {
  if (popupOpen && !e.target.closest("#exts")) { popupOpen = false; qs.cmd("dismiss"); }
  if (!$("#pop").contains(e.target) && !$("#extpop").contains(e.target) && e.target.closest("button") !== $("#menu") && e.target.closest("button") !== $("#extbtn")) { $("#pop").hidden = $("#extpop").hidden = true; syncMenus(); }
});
document.addEventListener("keydown", e => { if (e.key === "Escape" && menuOpen) { $("#pop").hidden = $("#extpop").hidden = true; syncMenus(); } }, true);
const el = (tag, props, ...kids) => { const n = Object.assign(document.createElement(tag), props); n.append(...kids); return n; };
function fillExtPop() {
  const p = $("#extpop"), list = S?.exts || [];
  const act = (text, op, a) => el("button", { className: "act", textContent: text, onclick: () => { toggle("#extpop"); qs.cmd(op, a); } });
  if (S?.extNote) return p.replaceChildren(el("h3", { textContent: "Extensions" }), el("div", { className: "none", textContent: S.extNote }));
  p.replaceChildren(el("h3", { textContent: "Extensions" }),
    ...(list.length ? list.map(x => el("div", { className: "row", title: x.name },
      x.icon ? el("img", { src: x.icon, alt: "" }) : el("span", { className: "ph" }), el("span", { className: "n", textContent: x.name }),
      el("input", { type: "checkbox", className: "sw", checked: x.enabled, title: x.enabled ? "Turn off" : "Turn on", onchange: e => qs.cmd("ext-toggle", { id: x.id, on: e.target.checked }) }),
      el("button", { textContent: "×", title: "Remove", onclick: () => { if (confirm(`Remove “${x.name}”?`)) qs.cmd("ext-remove", x.id); } })))
      : [el("div", { className: "none", textContent: "None yet." })]),
    el("hr"),
    ...(S?.store ? [act("Add this extension to Quicksilver", "ext-store")] : []),
    act("Get extensions from the Chrome Web Store", "ext-get"), act("Load unpacked extension…", "ext-folder"));
}
function fillExts(list) {
  $("#exts").replaceChildren(...list.filter(x => x.enabled && x.button).map(x => {
    const b = el("button", { title: x.title, ariaLabel: x.title }, x.icon ? el("img", { src: x.icon, alt: "" }) : el("span", { textContent: x.name[0] }));
    if (x.badge) { const g = el("span", { className: "badge", textContent: x.badge.slice(0, 4) }); g.style.background = x.color; b.append(g); }
    b.onclick = e => { e.stopPropagation(); const r = b.getBoundingClientRect(); popupOpen = true; qs.cmd("ext-click", { id: x.id, rect: { x: Math.round(r.left), y: Math.round(r.top), width: Math.round(r.width), height: Math.round(r.height) } }); };
    return b;
  }));
}
$("#pop").querySelectorAll("button[data-op]").forEach(b => b.onclick = () => { $("#pop").hidden = true; syncMenus(); qs.cmd(b.dataset.op); });
$("#engine").onchange = e => qs.cmd("engine", e.target.value);
$("#mode").onchange = e => qs.cmd("mode", e.target.value);
const findq = $("#findq");
findq.addEventListener("input", () => qs.cmd("find", findq.value));
findq.addEventListener("keydown", e => { if (e.key === "Escape") closeFind(); if (e.key === "Enter") qs.cmd("find", findq.value); });
$("#findx").onclick = () => closeFind();
function closeFind() { $("#find").hidden = true; qs.cmd("find", ""); }
qs.on("find", () => { $("#find").hidden = false; findq.focus(); findq.select(); });
qs.on("focus-url", () => { url.focus(); url.select(); });
document.addEventListener("keydown", e => {
  if (e.target === url && !e.ctrlKey && !e.metaKey && !e.altKey && !/^F\d/.test(e.key)) return;
  qs.cmd("key", { type: "keyDown", key: e.key, control: e.ctrlKey, meta: e.metaKey, alt: e.altKey, shift: e.shiftKey });
});
qs.on("state", s => {
  S = s;
  document.documentElement.classList.toggle("light", s.mode === "light");
  if (!q.get("tor")) document.documentElement.style.setProperty("--accent", s.accent);
  $("#back").disabled = !s.back; $("#fwd").disabled = !s.fwd;
  $("#reload").innerHTML = s.loading ? '<svg viewBox="0 0 24 24"><path d="M6 6l12 12M18 6L6 18"/></svg>' : '<svg viewBox="0 0 24 24"><path d="M20 12a8 8 0 1 1-2.3-5.6M20 4v5h-5"/></svg>';
  if (!editing) url.value = s.url;
  fillExts(s.exts || []); $("#extbtn").hidden = document.documentElement.classList.contains("private");
  const tor = $("#torstate"); tor.hidden = !s.tor; if (s.tor) tor.textContent = s.tor;
  if (!$("#extpop").hidden && !$("#extpop").contains(document.activeElement)) fillExtPop();
  const eng = $("#engine"); if (eng.options.length !== s.engines.length) eng.replaceChildren(...s.engines.map(n => new Option(n, n)));
  eng.value = s.engine; $("#mode").value = s.mode;
  const ul = $("#tabs"); ul.replaceChildren(...s.tabs.map(t => {
    const li = document.createElement("li"); li.className = t.current ? "cur" : ""; li.title = t.title;
    let ic;
    if (t.loading) { ic = document.createElement("span"); ic.className = "dot loading"; }
    else if (t.icon) { ic = document.createElement("img"); ic.src = t.icon; ic.alt = ""; ic.onerror = () => ic.replaceWith(Object.assign(document.createElement("span"), { className: "dot" })); }
    else { ic = document.createElement("span"); ic.className = "dot"; }
    const tt = document.createElement("span"); tt.className = "t"; tt.textContent = t.title;
    const x = document.createElement("button"); x.className = "x"; x.textContent = "×"; x.setAttribute("aria-label", "Close tab");
    x.onclick = e => { e.stopPropagation(); qs.cmd("close", t.i); };
    li.onclick = () => qs.cmd("select", t.i);
    li.onauxclick = e => { if (e.button === 1) qs.cmd("close", t.i); };
    li.append(ic, tt, x); return li;
  }));
});
