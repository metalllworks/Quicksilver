"use strict";
const $ = s => document.querySelector(s);
const status = (t, cls = "") => { const s = $("#status"); s.textContent = t; s.className = "status " + cls; };

function render(list) {
  const ul = $("#list");
  ul.innerHTML = "";
  if (!list.length) { ul.append(qsEl(`<li class="empty" style="display:block">No extensions yet. Pick one from a store above.</li>`)); return; }
  for (const x of list) {
    const li = qsEl(`<li class="${x.enabled ? "" : "off"}">
      ${x.icon ? `<img alt="" src="${qsEscape(x.icon)}">` : `<span class="ph">${qsEscape(x.name[0] || "?")}</span>`}
      <div class="meta"><b></b><span class="v"></span><p></p><div class="src"></div></div>
      <div class="ctl"></div></li>`);
    li.querySelector("b").textContent = x.name;
    li.querySelector(".v").textContent = x.version ? "v" + x.version : "";
    li.querySelector("p").textContent = x.description || "";
    li.querySelector(".src").textContent = { chrome: "Chrome Web Store", edge: "Edge Add-ons", firefox: "Firefox Add-ons", file: "From a file", folder: "Unpacked folder", web: "From the web" }[x.store] + (x.permissions.length ? " · " + x.permissions.join(" · ") : "");
    if (x.warnings.length) li.querySelector(".meta").append(qsEl(`<div class="warn">May not fully work: ${qsEscape(x.warnings.join(", "))}</div>`));
    const ctl = li.querySelector(".ctl");
    if (x.options) { const b = qsEl(`<button class="btn">Options</button>`); b.onclick = () => qs("ext.options", { id: x.id }); ctl.append(b); }
    const rm = qsEl(`<button class="btn danger">Remove</button>`);
    rm.onclick = async () => { if (confirm(`Remove “${x.name}”?`)) render(await qs("ext.remove", { id: x.id })); };
    const sw = qsEl(`<button class="switch" role="switch" aria-label="Enabled" aria-checked="${x.enabled}"></button>`);
    sw.onclick = async () => render(await qs("ext.toggle", { id: x.id, on: !x.enabled }));
    ctl.append(rm, sw);
    ul.append(li);
  }
}
const refresh = async () => render(await qs("ext.list"));

async function install(cmd, args) {
  status(cmd === "ext.install" ? "Downloading…" : "");
  try {
    const r = await qs(cmd, args);
    if (r) { status(`Added “${r.name}”.`, "ok"); $("#url").value = ""; } else status("");
  } catch (e) { status(String(e.message || e), "err"); }
  refresh();
}
$("#by-url").addEventListener("submit", e => { e.preventDefault(); const u = $("#url").value.trim(); if (u) install("ext.install", { url: u }); });
$("#from-file").onclick = () => install("ext.installFile", {});
$("#from-folder").onclick = () => install("ext.folder", {});
browser.extensions.onChanged.addListener(refresh);
(async () => {
  const S = await QSStore.getSettings();
  qsApplyAccent(S.theme.accent); qsApplyMode(S.theme.mode);
  refresh();
})();
