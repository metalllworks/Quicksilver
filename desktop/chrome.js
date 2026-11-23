"use strict";
const $ = s => document.querySelector(s), q = new URLSearchParams(location.search);
if (q.get("private")) document.documentElement.classList.add("private");
if (q.get("mac")) document.documentElement.classList.add("mac");
let S = null, editing = false;
const url = $("#url");
url.addEventListener("focus", () => { editing = true; url.select(); });
url.addEventListener("blur", () => { editing = false; if (S) url.value = S.url; });
$("#urlform").addEventListener("submit", e => { e.preventDefault(); qs.cmd("go", url.value); url.blur(); });
$("#back").onclick = () => qs.cmd("back"); $("#fwd").onclick = () => qs.cmd("fwd"); $("#reload").onclick = () => qs.cmd("reload");
$("#newtab").onclick = () => qs.cmd("new");
$("#menu").onclick = e => { e.stopPropagation(); $("#pop").hidden = !$("#pop").hidden; };
document.addEventListener("click", e => { if (!$("#pop").contains(e.target)) $("#pop").hidden = true; });
$("#pop").querySelectorAll("button[data-op]").forEach(b => b.onclick = () => { $("#pop").hidden = true; qs.cmd(b.dataset.op); });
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
  document.documentElement.style.setProperty("--accent", s.accent);
  $("#back").disabled = !s.back; $("#fwd").disabled = !s.fwd;
  $("#reload").innerHTML = s.loading ? '<svg viewBox="0 0 24 24"><path d="M6 6l12 12M18 6L6 18"/></svg>' : '<svg viewBox="0 0 24 24"><path d="M20 12a8 8 0 1 1-2.3-5.6M20 4v5h-5"/></svg>';
  if (!editing) url.value = s.url;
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
