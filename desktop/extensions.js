"use strict";
/* Chrome extensions for Quicksilver on Windows and macOS. Electron loads them and runs their content scripts and background
   pages; ext-preload.js adds the APIs Electron leaves out, carried out here: toolbar buttons and popups, tabs, windows, scripting. */
const { app, ipcMain, dialog, net, WebContentsView, webContents, BaseWindow } = require("electron");
const path = require("path"), fs = require("fs"), zlib = require("zlib"), crypto = require("crypto"), http = require("http");

const STORE = /^https:\/\/(?:chromewebstore\.google\.com\/detail\/(?:[^/?#]+\/)?|chrome\.google\.com\/webstore\/detail\/(?:[^/?#]+\/)?|microsoftedge\.microsoft\.com\/addons\/detail\/(?:[^/?#]+\/)?)([a-p]{32})/;
let Q = null;           // { ses, wins, prefs, savePrefs, newTab(url), refresh() }
const exts = new Map(); // id -> { ext, path, enabled, badge: {tabId: text}, color, title, popup, icon }
const popups = new Map(); // window -> { view, id }

const dir = () => path.join(app.getPath("userData"), "Extensions");
const tabsAll = () => [...Q.wins].filter(w => !w.private).flatMap(w => w.tabs.map(t => ({ w, t })));
const findTab = id => tabsAll().find(x => x.t.webContents.id === id);
const focused = () => { const f = BaseWindow.getFocusedWindow(); return [...Q.wins].find(w => w.w === f && !w.private) || Q.lastWin?.() || [...Q.wins].find(w => !w.private); };
function info({ w, t }) {
  const wc = t.webContents;
  return { id: wc.id, index: w.tabs.indexOf(t), windowId: w.w.id, active: w.cur === t, highlighted: w.cur === t, selected: w.cur === t, pinned: false, incognito: false,
    url: wc.getURL(), title: wc.getTitle(), status: wc.isLoading() ? "loading" : "complete", audible: wc.isCurrentlyAudible(), mutedInfo: { muted: wc.isAudioMuted() },
    favIconUrl: t.favicon || undefined, discarded: false, autoDiscardable: true, groupId: -1 };
}
const winInfo = (w, populate) => ({ id: w.w.id, focused: w.w.isFocused(), incognito: false, type: "normal", state: w.w.isMaximized() ? "maximized" : "normal", alwaysOnTop: false,
  ...w.w.getBounds(), ...(populate ? { tabs: w.tabs.map(t => info({ w, t })) } : {}) });
const resolveTab = id => { if (id == null || id === -2) { const w = focused(); return w?.cur ? { w, t: w.cur } : null; } return findTab(id); };

/* ---- events to extension pages and service workers ---- */
function emit(name, args, only) {
  for (const wc of webContents.getAllWebContents()) {
    const m = /^chrome-extension:\/\/([a-p]{32})\//.exec(wc.getURL());
    if (m && (!only || m[1] === only) && exts.get(m[1])?.enabled) wc.send("qsx-ev", name, args);
  }
  for (const [id, q] of queues) if (!only || id === only) { q.list.push([name, args]); q.wake?.(); }
}
/* Service workers reach Quicksilver over 127.0.0.1 (Electron gives them no preload and no custom schemes). Only requests with this run's
   secret and an installed extension's origin are answered; calls go to /call, and events wait at /events. */
const queues = new Map(), SECRET = crypto.randomBytes(18).toString("hex");
let base = "";
function serve(req, res) {
  const id = /^chrome-extension:\/\/([a-p]{32})$/.exec(req.headers.origin || "")?.[1], route = (req.url || "").split("/");
  const send = (code, obj) => { res.writeHead(code, { "Access-Control-Allow-Origin": req.headers.origin || "*", "Content-Type": "application/json", "Cache-Control": "no-store" }); res.end(JSON.stringify(obj)); };
  if (route[1] !== SECRET || !id || !exts.get(id)?.enabled) return send(403, { error: "Not an extension" });
  if (route[2] === "events") {
    const q = queues.get(id) || (queues.set(id, { list: [] }), queues.get(id));
    const flush = () => { clearTimeout(t); q.wake = null; if (!res.writableEnded) send(200, q.list.splice(0)); };
    const t = setTimeout(flush, 25000);
    if (q.list.length) return flush();
    q.wake = flush; req.on("close", () => { if (q.wake === flush) { clearTimeout(t); q.wake = null; } }); return;
  }
  let body = ""; req.on("data", d => { body += d; if (body.length > 64 << 20) req.destroy(); });
  req.on("end", async () => { try { const { m, a } = JSON.parse(body); send(200, { result: (await call(id, m, a || [])) ?? null }); } catch (e) { send(200, { error: String(e?.message || e) }); } });
}
/* Manifest V3 runs its background in a service worker, where Electron runs no preload. Such an extension runs from a copy whose
   worker first loads qs-sw.js: install() from ext-preload.js, talking to Quicksilver over qsx://. The original folder is left alone. */
const manifestAt = p => JSON.parse(fs.readFileSync(path.join(p, "manifest.json"), "utf8").replace(/^\uFEFF/, ""));
function runPath(p) {
  const m = manifestAt(p);
  return m.manifest_version === 3 && m.background?.service_worker ? path.join(dir(), ".run", crypto.createHash("sha256").update(path.resolve(p)).digest("hex").slice(0, 16)) : p;
}
function stage(p) {
  const out = runPath(p); if (out === p) return p;
  const m = manifestAt(p), sw = m.background.service_worker;
  fs.rmSync(out, { recursive: true, force: true }); fs.cpSync(p, out, { recursive: true });
  const pre = fs.readFileSync(path.join(__dirname, "ext-preload.js"), "utf8"), src = pre.slice(pre.indexOf("/* install:start */"), pre.indexOf("/* install:end */"));
  const core = `(() => {\n${src}\n  const ask = (u, o) => fetch(${JSON.stringify(base)} + u, o).then(r => r.json());
  install({ call: (m, a) => ask("call", { method: "POST", headers: { "Content-Type": "text/plain" }, body: JSON.stringify({ m, a }) }).then(r => { if (r.error) throw new Error(r.error); return r.result ?? undefined; }),
    on: fn => { const poll = () => ask("events").then(l => l.forEach(([n, a]) => fn(n, a)), () => new Promise(r => setTimeout(r, 2000))).finally(poll); poll(); } });
})();\n`;
  const file = sw.replace(/^\//, "");
  // a module's imports run before its own body, so the setup is a module of its own, imported first
  if (m.background.type === "module") { fs.writeFileSync(path.join(out, "qs-core.js"), core); fs.writeFileSync(path.join(out, "qs-sw.js"), `import "./qs-core.js";\nimport ${JSON.stringify("./" + file)};\n`); }
  else fs.writeFileSync(path.join(out, "qs-sw.js"), core + `importScripts(${JSON.stringify("/" + file)});\n`);
  m.background.service_worker = "qs-sw.js";
  fs.writeFileSync(path.join(out, "manifest.json"), JSON.stringify(m, null, 1));
  return out;
}
function tabEvent(kind, w, t, extra) {
  if (w.private || t.webContents.isDestroyed()) return;
  const i = info({ w, t });
  if (kind === "created") emit("tabs.onCreated", [i]);
  if (kind === "updated") emit("tabs.onUpdated", [i.id, extra || { status: i.status }, i]);
  if (kind === "activated") emit("tabs.onActivated", [{ tabId: i.id, windowId: i.windowId }]);
  if (kind === "removed") emit("tabs.onRemoved", [i.id, { windowId: i.windowId, isWindowClosing: false }]);
}

/* ---- the API calls ---- */
async function call(id, m, a) {
  const e = exts.get(id);
  if (!e || !e.enabled) throw new Error("This extension is turned off.");
  const tabId = x => (x && typeof x === "object" ? x.tabId : undefined);
  switch (m) {
    case "tabs.query": {
      const q = a[0] || {}, fw = focused();
      return tabsAll().filter(x => (q.active == null || (x.w.cur === x.t) === q.active)
        && (!(q.currentWindow || q.lastFocusedWindow) || x.w === fw) && (q.windowId == null || q.windowId === -2 ? !(q.windowId === -2) || x.w === fw : x.w.w.id === q.windowId)
        && (!q.url || [].concat(q.url).some(p => new RegExp("^" + p.replace(/[.+?^${}()|[\]\\]/g, "\\$&").replace(/\*/g, ".*") + "$").test(x.t.webContents.getURL())))
        && (!q.status || (x.t.webContents.isLoading() ? "loading" : "complete") === q.status)).map(info);
    }
    case "tabs.get": { const x = findTab(a[0]); if (!x) throw new Error("No tab with id: " + a[0]); return info(x); }
    case "tabs.getCurrent": return undefined;
    case "tabs.create": {
      const p = a[0] || {}, w = (p.windowId && [...Q.wins].find(x => x.w.id === p.windowId)) || focused();
      const url = p.url ? new URL(p.url, `chrome-extension://${id}/`).href : undefined;
      const t = w ? w.newTab(url, p.active !== false) : Q.newWindowTab(url);
      return info(findTab(t.webContents.id));
    }
    case "tabs.duplicate": { const x = findTab(a[0]); return x ? info(findTab(x.w.newTab(x.t.webContents.getURL()).webContents.id)) : undefined; }
    case "tabs.update": {
      const x = resolveTab(typeof a[0] === "number" ? a[0] : null), p = (typeof a[0] === "number" ? a[1] : a[0]) || {};
      if (!x) throw new Error("No tab");
      if (p.url) x.t.webContents.loadURL(new URL(p.url, `chrome-extension://${id}/`).href);
      if (p.active || p.highlighted) { x.w.select(x.t); x.w.w.focus(); }
      if ("muted" in p) x.t.webContents.setAudioMuted(!!p.muted);
      return info(x);
    }
    case "tabs.remove": for (const i of [].concat(a[0])) { const x = findTab(i); if (x) x.w.close(x.t); } return;
    case "tabs.reload": { const x = resolveTab(typeof a[0] === "number" ? a[0] : null); if (x) (a.some(o => o && o.bypassCache) ? x.t.webContents.reloadIgnoringCache() : x.t.webContents.reload()); return; }
    case "tabs.captureVisibleTab": {
      const w = (typeof a[0] === "number" && [...Q.wins].find(x => x.w.id === a[0])) || focused();
      if (!w?.cur) throw new Error("No tab to capture");
      const img = await w.cur.webContents.capturePage(), o = a.find(x => x && typeof x === "object") || {};
      return o.format === "jpeg" ? "data:image/jpeg;base64," + img.toJPEG(o.quality ?? 90).toString("base64") : img.toDataURL();
    }
    case "windows.getAll": return [...Q.wins].filter(w => !w.private).map(w => winInfo(w, a[0]?.populate));
    case "windows.get": case "windows.getCurrent": case "windows.getLastFocused": {
      const w = (m === "windows.get" && [...Q.wins].find(x => x.w.id === a[0])) || focused();
      return w ? winInfo(w, a.find(x => x && typeof x === "object")?.populate) : undefined;
    }
    case "windows.create": { const t = Q.newWindowTab([].concat(a[0]?.url || [])[0]); return winInfo(findTab(t.webContents.id).w, true); }
    case "windows.update": { const w = [...Q.wins].find(x => x.w.id === a[0]); if (w && a[1]?.focused) w.w.focus(); return w && winInfo(w); }
    case "windows.remove": { const w = [...Q.wins].find(x => x.w.id === a[0]); w?.w.close(); return; }
    case "scripting.executeScript": {
      const d = a[0] || {}, x = findTab(d.target?.tabId);
      if (!x) throw new Error("No tab with id: " + d.target?.tabId);
      let code;
      if (d.func) code = `(async () => (${d.func})(...${JSON.stringify(d.args || [])}))()`;
      else code = (d.files || []).map(f => fs.readFileSync(path.join(e.path, f.replace(/^\//, "")), "utf8")).join("\n;\n");
      const wc = x.t.webContents;
      const result = d.world === "MAIN" ? await wc.executeJavaScript(code, true) : await wc.executeJavaScriptInIsolatedWorld(worldOf(id), [{ code }], true);
      return [{ frameId: 0, documentId: "", result }];
    }
    case "scripting.insertCSS": {
      const d = a[0] || {}, x = findTab(d.target?.tabId); if (!x) throw new Error("No tab");
      await x.t.webContents.insertCSS(d.css || (d.files || []).map(f => fs.readFileSync(path.join(e.path, f), "utf8")).join("\n")); return;
    }
    case "notifications.create": {
      const { Notification } = require("electron"), o = typeof a[0] === "object" ? a[0] : a[1] || {};
      new Notification({ title: o.title || e.ext.name, body: o.message || "" }).show(); return typeof a[0] === "string" ? a[0] : String(Date.now());
    }
  }
  if (m.startsWith("action.")) {
    const op = m.slice(7), d = a[0] || {}, t = tabId(d);
    const key = t == null ? "*" : t, cur = focused()?.cur?.webContents.id;
    switch (op) {
      case "setBadgeText": e.badge[key] = String(d.text ?? ""); break;
      case "getBadgeText": return e.badge[t ?? cur] ?? e.badge["*"] ?? "";
      case "setBadgeBackgroundColor": e.color = Array.isArray(d.color) ? `rgba(${d.color.slice(0, 3).join(",")},${(d.color[3] ?? 255) / 255})` : d.color; break;
      case "getBadgeBackgroundColor": return [217, 119, 59, 255];
      case "setTitle": e.title = d.title; break;
      case "getTitle": return e.title || actionOf(e).default_title || e.ext.name;
      case "setPopup": e.popup = d.popup; break;
      case "getPopup": return popupOf(e) ? `chrome-extension://${id}/${popupOf(e)}` : "";
      case "setIcon": if (typeof d.path === "string" || (d.path && typeof d.path === "object")) e.icon = iconData(e, d.path); break;
      case "openPopup": { const w = focused(); if (w) openPopup(w, id, null); break; }
    }
    Q.refresh(); return;
  }
  throw new Error(`${m} isn't supported in Quicksilver yet.`);
}
const worlds = new Map();
const worldOf = id => worlds.get(id) || (worlds.set(id, 1000 + worlds.size), worlds.get(id));

/* ---- toolbar ---- */
const actionOf = e => e.ext.manifest.action || e.ext.manifest.browser_action || e.ext.manifest.page_action || {};
const popupOf = e => e.popup ?? actionOf(e).default_popup ?? "";
function iconData(e, p) {
  const icons = p || actionOf(e).default_icon || e.ext.manifest.icons || {};
  const file = typeof icons === "string" ? icons : (icons[32] || icons[38] || icons[48] || icons[24] || icons[19] || icons[16] || Object.values(icons).pop());
  try { return "data:image/png;base64," + fs.readFileSync(path.join(e.path, String(file).replace(/^\//, ""))).toString("base64"); } catch { return ""; }
}
function list(win) {
  const tid = win?.cur?.webContents.id;
  return [...exts.entries()].map(([id, e]) => ({ id, name: e.ext?.name || path.basename(e.path), enabled: e.enabled, icon: e.icon ?? (e.icon = e.ext ? iconData(e) : ""),
    badge: e.badge[tid] ?? e.badge["*"] ?? "", color: e.color || "#d9773b", title: e.title || actionOf(e).default_title || e.ext?.name || "",
    button: !!e.ext && !!(e.ext.manifest.action || e.ext.manifest.browser_action || e.ext.manifest.page_action) })).sort((x, y) => x.name.localeCompare(y.name));
}
function click(win, id, rect) {
  const e = exts.get(id); if (!e?.enabled) return;
  if (popups.get(win)?.id === id) return closePopup(win);
  if (popupOf(e)) openPopup(win, id, rect);
  else if (win.cur) emit("action.onClicked", [info({ w: win, t: win.cur })], id);
}
function openPopup(win, id, rect) {
  closePopup(win);
  const e = exts.get(id), v = new WebContentsView({ webPreferences: { session: Q.ses, sandbox: true, contextIsolation: true, enablePreferredSizeMode: true } });
  v.setBackgroundColor("#ffffff");
  const [W] = win.w.getContentSize(), r = rect || { x: W - 60, y: 8, width: 32, height: 32 };
  const place = (w, h) => { w = Math.min(Math.max(w, 120), 800); h = Math.min(Math.max(h, 40), 600); v.setBounds({ x: Math.max(8, Math.min(r.x + r.width - w, W - w - 8)), y: r.y + r.height + 6, width: w, height: h }); };
  place(320, 200);
  v.webContents.on("preferred-size-changed", (_e, s) => place(s.width, s.height));
  v.webContents.setWindowOpenHandler(({ url }) => { win.newTab(url); return { action: "deny" }; });
  v.webContents.on("before-input-event", (ev, i) => { if (i.type === "keyDown" && i.key === "Escape") { ev.preventDefault(); closePopup(win); } });
  v.webContents.on("destroyed", () => { if (popups.get(win)?.view === v) popups.delete(win); });
  popups.set(win, { view: v, id });
  win.overlay(true); win.w.contentView.addChildView(v);
  v.webContents.loadURL(`chrome-extension://${id}/${popupOf(e).replace(/^\//, "")}`); v.webContents.focus();
}
function closePopup(win) {
  const p = popups.get(win); if (!p) return false;
  popups.delete(win); try { win.w.contentView.removeChildView(p.view); } catch {}
  if (!p.view.webContents.isDestroyed()) p.view.webContents.close();
  win.overlay(false); return true;
}

/* ---- installing ---- */
function save() { Q.prefs.extensions = [...exts.values()].map(e => ({ path: e.path, enabled: e.enabled })); Q.savePrefs(); }
async function load(p, enabled = true) {
  if (!fs.existsSync(path.join(p, "manifest.json"))) {
    const inner = fs.readdirSync(p, { withFileTypes: true }).filter(d => d.isDirectory() && fs.existsSync(path.join(p, d.name, "manifest.json")));
    if (inner.length !== 1) throw new Error("That folder has no manifest.json. Pick the folder the extension's manifest.json is in.");
    p = path.join(p, inner[0].name);
  }
  const ext = enabled ? await Q.ses.extensions.loadExtension(stage(p), { allowFileAccess: true }) : null;
  const id = ext ? ext.id : idFor(p, runPath(p)), old = exts.get(id);
  exts.set(id, { ext, path: p, enabled, badge: {}, color: old?.color, title: undefined, popup: undefined, icon: undefined });
  if (!ext) exts.get(id).ext = { name: JSON.parse(fs.readFileSync(path.join(p, "manifest.json"), "utf8")).name, manifest: JSON.parse(fs.readFileSync(path.join(p, "manifest.json"), "utf8")) };
  return id;
}
function idFor(p, at = p) {   // Chromium's id for an unpacked extension: from the key if it has one, else from the folder it runs from
  const m = manifestAt(p);
  const h = crypto.createHash("sha256").update(m.key ? Buffer.from(m.key, "base64") : Buffer.from(process.platform === "win32" ? path.resolve(at).toLowerCase() : path.resolve(at))).digest("hex");
  return [...h.slice(0, 32)].map(c => "abcdefghijklmnop"[parseInt(c, 16)]).join("");
}
async function setEnabled(id, on) {
  const e = exts.get(id); if (!e) return;
  if (on && !e.enabled) { e.enabled = true; e.ext = await Q.ses.extensions.loadExtension(stage(e.path), { allowFileAccess: true }); e.icon = undefined; }
  if (!on && e.enabled) { e.enabled = false; for (const w of Q.wins) if (popups.get(w)?.id === id) closePopup(w); try { Q.ses.extensions.removeExtension(id); } catch {} }
  save(); Q.refresh();
}
function remove(id) {
  const e = exts.get(id); if (!e) return;
  setEnabled(id, false); exts.delete(id);
  if (runPath(e.path) !== e.path) fs.rmSync(runPath(e.path), { recursive: true, force: true });
  if (e.path.startsWith(dir() + path.sep)) fs.rmSync(e.path, { recursive: true, force: true });
  save(); Q.refresh();
}
async function addFolder(win) {
  const r = await dialog.showOpenDialog(win.w, { title: "Load unpacked extension", properties: ["openDirectory"] });
  if (r.canceled || !r.filePaths[0]) return;
  try { await load(r.filePaths[0]); save(); Q.refresh(); }
  catch (e) { dialog.showMessageBox(win.w, { type: "warning", message: "The extension couldn't be added", detail: String(e?.message || e) }); }
}
async function addFromStore(win, url) {
  const m = STORE.exec(url || ""); if (!m) return;
  const id = m[1], edge = url.includes("microsoftedge");
  try {
    const src = edge ? `https://edge.microsoft.com/extensionwebstorebase/v1/crx?response=redirect&prodversion=${process.versions.chrome}&x=id%3D${id}%26installsource%3Dondemand%26uc`
      : `https://clients2.google.com/service/update2/crx?response=redirect&prodversion=${process.versions.chrome}&acceptformat=crx2,crx3&x=id%3D${id}%26uc`;
    const r = await net.fetch(src); if (!r.ok) throw new Error(`The store answered ${r.status}.`);
    const crx = Buffer.from(await r.arrayBuffer());
    const { response } = await dialog.showMessageBox(win.w, { type: "question", buttons: ["Add extension", "Cancel"], defaultId: 0, cancelId: 1,
      message: `Add “${manifestName(crx) || id}” to Quicksilver?`, detail: "It can read and change what it asks for on the sites you visit." });
    if (response) return;
    const out = path.join(dir(), id); fs.rmSync(out, { recursive: true, force: true }); unzip(crxToZip(crx), out);
    await load(out); save(); Q.refresh();
  } catch (e) { dialog.showMessageBox(win.w, { type: "warning", message: "The extension couldn't be added", detail: String(e?.message || e) }); }
}
function crxToZip(b) {
  if (b.slice(0, 4).toString() !== "Cr24") return b;
  const v = b.readUInt32LE(4);
  return v === 3 ? b.slice(12 + b.readUInt32LE(8)) : b.slice(16 + b.readUInt32LE(8) + b.readUInt32LE(12));
}
function zipEntries(z) {
  let e = z.length - 22; while (e >= 0 && z.readUInt32LE(e) !== 0x06054b50) e--;
  if (e < 0) throw new Error("The download isn't an extension package.");
  const out = []; let p = z.readUInt32LE(e + 16);
  for (let n = z.readUInt16LE(e + 10); n--;) {
    const method = z.readUInt16LE(p + 10), csize = z.readUInt32LE(p + 20), nlen = z.readUInt16LE(p + 28), xlen = z.readUInt16LE(p + 30), clen = z.readUInt16LE(p + 32), off = z.readUInt32LE(p + 42);
    const name = z.slice(p + 46, p + 46 + nlen).toString(); p += 46 + nlen + xlen + clen;
    const start = off + 30 + z.readUInt16LE(off + 26) + z.readUInt16LE(off + 28), raw = z.slice(start, start + csize);
    out.push({ name, data: () => method === 8 ? zlib.inflateRawSync(raw) : raw });
  }
  return out;
}
function unzip(z, out) {
  let total = 0;
  for (const f of zipEntries(z)) {
    if (f.name.endsWith("/") || f.name.startsWith("/") || f.name.split(/[\\/]/).includes("..")) continue;
    const d = f.data(); total += d.length; if (total > 600e6) throw new Error("The extension unpacks too large.");
    const dest = path.join(out, f.name); fs.mkdirSync(path.dirname(dest), { recursive: true }); fs.writeFileSync(dest, d);
  }
}
function manifestName(crx) {
  try {
    const files = zipEntries(crxToZip(crx)), read = n => JSON.parse(files.find(f => f.name === n).data().toString().replace(/^\uFEFF/, ""));
    const m = read("manifest.json"), k = /^__MSG_(\w+)__$/.exec(m.name);
    if (!k) return m.name;
    const hit = Object.entries(read(`_locales/${m.default_locale || "en"}/messages.json`)).find(([n]) => n.toLowerCase() === k[1].toLowerCase());
    return hit ? hit[1].message : "";
  } catch { return ""; }
}

/* ---- setup ---- */
async function init(q) {
  Q = q;
  const srv = http.createServer(serve); await new Promise(r => srv.listen(0, "127.0.0.1", r));
  base = `http://127.0.0.1:${srv.address().port}/${SECRET}/`;
  Q.ses.registerPreloadScript({ type: "frame", id: "qs-ext", filePath: path.join(__dirname, "ext-preload.js") });
  ipcMain.handle("qsx", (ev, m, a) => {
    const id = /^chrome-extension:\/\/([a-p]{32})\//.exec(ev.sender?.getURL?.() || "")?.[1];
    if (!id) throw new Error("Not an extension page");
    return call(id, m, a || []);
  });
  for (const x of Q.prefs.extensions || []) try { await load(x.path, x.enabled !== false); } catch (e) { console.error("extension", x.path, e?.message || e); }
  Q.refresh();
}
module.exports = { init, list, click, closePopup, tabEvent, setEnabled, remove, addFolder, addFromStore, isStorePage: u => STORE.test(u || ""), popupOpen: w => popups.has(w) };
