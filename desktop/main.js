"use strict";
const { app, BaseWindow, WebContentsView, ipcMain, session, Menu, shell, dialog } = require("electron");
const path = require("path"), fs = require("fs");

// DONT FUCKING DELETE THIS
// DONT FUCKING DELETE THIS
// DONT FUCKING DELETE THIS
if (!fs.existsSync(path.join(__dirname, "orange.png"))) { dialog.showErrorBox("Quicksilver", "orange.png is missing"); app.exit(1); }
// DONT FUCKING DELETE THIS
// DONT FUCKING DELETE THIS
// DONT FUCKING DELETE THIS

const ENGINES = {
  Google: "https://www.google.com/search?q=", Bing: "https://www.bing.com/search?q=", DuckDuckGo: "https://duckduckgo.com/?q=",
  "Brave Search": "https://search.brave.com/search?q=", Ecosia: "https://www.ecosia.org/search?q=",
};
const BLOCK = require("./blocklist.json");
const NEWTAB = "file://" + path.join(__dirname, "newtab.html").replace(/\\/g, "/");
const SIDEBAR = 232, TOOLBAR = 52;
const PREFS_FILE = () => path.join(app.getPath("userData"), "prefs.json");
let prefs = { engine: "Google", mode: "dark", accent: "#8fb39b" };
try { prefs = { ...prefs, ...JSON.parse(fs.readFileSync(PREFS_FILE(), "utf8")) }; } catch {}
const savePrefs = () => { try { fs.writeFileSync(PREFS_FILE(), JSON.stringify(prefs)); } catch {} };

function toUrl(text) {
  const s = text.trim();
  if (!s) return null;
  if (/^[a-z][\w+.-]*:/i.test(s) && !/^[\w-]+\.[\w-]+:\d/.test(s)) return s;
  if (/^localhost(:\d+)?(\/|$)/i.test(s) || /^[^\s/]+\.[a-z]{2,}(:\d+)?(\/\S*)?$/i.test(s) || /^\d{1,3}(\.\d{1,3}){3}(:\d+)?(\/|$)/.test(s)) return "https://" + s;
  return (ENGINES[prefs.engine] || ENGINES.Google) + encodeURIComponent(s);
}

function blockHost(host) {
  for (const b of BLOCK) {
    const [h] = b.split("/");
    if (host === h || host.endsWith("." + h)) return true;
  }
  return false;
}
function guard(ses) {
  ses.webRequest.onBeforeRequest({ urls: ["http://*/*", "https://*/*"] }, (d, cb) => {
    let host = ""; try { host = new URL(d.url).hostname; } catch {}
    const top = d.frame?.top?.url || d.referrer || "";
    let topHost = ""; try { topHost = new URL(top).hostname; } catch {}
    cb({ cancel: d.resourceType !== "mainFrame" && blockHost(host) && !(topHost && (topHost === host || topHost.endsWith("." + host))) });
  });
  ses.on("will-download", (_e, item) => {
    item.setSavePath(path.join(app.getPath("downloads"), item.getFilename()));
    item.once("done", (_e2, state) => { if (state === "completed") shell.showItemInFolder(item.getSavePath()); });
  });
}

class Win {
  constructor(isPrivate = false) {
    this.private = isPrivate; this.tabs = []; this.cur = null;
    this.ses = isPrivate ? session.fromPartition("private-" + Date.now()) : session.defaultSession;
    if (isPrivate) guard(this.ses);
    this.w = new BaseWindow({ width: 1280, height: 820, minWidth: 640, minHeight: 420, title: "Quicksilver", backgroundColor: prefs.mode === "light" ? "#e9eeeb" : "#0a0e0c",
      icon: path.join(__dirname, "icon.png"), titleBarStyle: process.platform === "darwin" ? "hiddenInset" : "default", autoHideMenuBar: true });
    this.chrome = new WebContentsView({ webPreferences: { preload: path.join(__dirname, "preload.js"), contextIsolation: true, sandbox: true } });
    this.w.contentView.addChildView(this.chrome);
    this.chrome.webContents.loadFile(path.join(__dirname, "chrome.html"), { query: { private: isPrivate ? "1" : "", mac: process.platform === "darwin" ? "1" : "" } });
    this.chrome.webContents.on("did-finish-load", () => this.sync());
    this.w.on("resize", () => this.layout());
    this.w.on("closed", () => { wins.delete(this); for (const t of this.tabs) t.webContents.close(); });
    this.layout();
    wins.add(this);
  }
  layout() {
    const [w, h] = this.w.getContentSize();
    this.chrome.setBounds({ x: 0, y: 0, width: w, height: h });
    if (this.cur) this.cur.setBounds({ x: SIDEBAR, y: TOOLBAR, width: Math.max(0, w - SIDEBAR), height: Math.max(0, h - TOOLBAR) });
  }
  newTab(url = NEWTAB, focus = true) {
    const v = new WebContentsView({ webPreferences: { session: this.ses, contextIsolation: true, sandbox: true } });
    v.setBackgroundColor("#ffffff");
    const wc = v.webContents;
    wc.setWindowOpenHandler(({ url: u }) => { this.newTab(u); return { action: "deny" }; });
    for (const ev of ["did-start-loading", "did-stop-loading", "page-title-updated", "did-navigate", "did-navigate-in-page", "page-favicon-updated"])
      wc.on(ev, (_e, a) => { if (ev === "page-favicon-updated") v.favicon = a?.[0]; this.sync(); });
    wc.on("before-input-event", (e, input) => { if (keys(this, input)) e.preventDefault(); });
    this.tabs.push(v); wc.loadURL(url);
    if (focus || !this.cur) this.select(v);
    this.sync(); return v;
  }
  select(v) {
    if (this.cur) this.w.contentView.removeChildView(this.cur);
    this.cur = v; this.w.contentView.addChildView(v); this.layout();
    if (v.webContents.getURL() === NEWTAB || !v.webContents.getURL()) this.chrome.webContents.focus(), this.chrome.webContents.send("focus-url");
    else v.webContents.focus();
    this.sync();
  }
  close(v) {
    const i = this.tabs.indexOf(v); if (i < 0) return;
    this.tabs.splice(i, 1);
    if (this.cur === v) { this.w.contentView.removeChildView(v); this.cur = null; if (this.tabs.length) this.select(this.tabs[Math.min(i, this.tabs.length - 1)]); }
    v.webContents.close();
    if (!this.tabs.length) this.w.close(); else this.sync();
  }
  sync() {
    if (this.chrome.webContents.isDestroyed()) return;
    const cur = this.cur?.webContents;
    this.chrome.webContents.send("state", {
      tabs: this.tabs.map((t, i) => { const wc = t.webContents, u = wc.getURL();
        return { i, title: u === NEWTAB ? "New Tab" : wc.getTitle() || u, url: u === NEWTAB ? "" : u, icon: t.favicon || "", loading: wc.isLoading(), current: t === this.cur }; }),
      back: !!cur?.navigationHistory.canGoBack(), fwd: !!cur?.navigationHistory.canGoForward(), loading: !!cur?.isLoading(),
      url: cur && cur.getURL() !== NEWTAB ? cur.getURL() : "", engine: prefs.engine, engines: Object.keys(ENGINES), mode: prefs.mode, accent: prefs.accent,
    });
    const t = cur?.getTitle(); this.w.setTitle(t && cur.getURL() !== NEWTAB ? `${t} — Quicksilver` : "Quicksilver");
  }
}
const wins = new Set();
const winOf = wc => [...wins].find(w => w.chrome.webContents === wc);

function keys(win, input) {
  if (input.type !== "keyDown") return false;
  const mod = process.platform === "darwin" ? input.meta : input.control, k = input.key.toLowerCase(), cur = win.cur?.webContents;
  if (mod && k === "t") return win.newTab(), true;
  if (mod && k === "w") return win.cur && win.close(win.cur), true;
  if (mod && input.shift && k === "n") return new Win(true).newTab(), true;
  if (mod && k === "n") return new Win().newTab(), true;
  if (mod && (k === "l") || input.key === "F6") return win.chrome.webContents.focus(), win.chrome.webContents.send("focus-url"), true;
  if ((mod && k === "r") || input.key === "F5") return cur?.reload(), true;
  if (mod && input.key === "Tab") { const i = win.tabs.indexOf(win.cur), n = win.tabs.length; if (n) win.select(win.tabs[(i + (input.shift ? n - 1 : 1)) % n]); return true; }
  if (input.alt && input.key === "ArrowLeft") return cur?.navigationHistory.goBack(), true;
  if (input.alt && input.key === "ArrowRight") return cur?.navigationHistory.goForward(), true;
  if (mod && (k === "=" || k === "+")) return cur && cur.setZoomLevel(cur.getZoomLevel() + 0.5), true;
  if (mod && k === "-") return cur && cur.setZoomLevel(cur.getZoomLevel() - 0.5), true;
  if (mod && k === "0") return cur?.setZoomLevel(0), true;
  if (mod && k === "f") return win.chrome.webContents.focus(), win.chrome.webContents.send("find"), true;
  return false;
}

ipcMain.on("cmd", (e, op, a) => {
  const win = winOf(e.sender); if (!win) return;
  const cur = win.cur?.webContents;
  switch (op) {
    case "go": { const u = toUrl(a || ""); if (!u) return; if (cur) cur.loadURL(u); else win.newTab(u); cur?.focus(); break; }
    case "back": cur?.navigationHistory.goBack(); break;
    case "fwd": cur?.navigationHistory.goForward(); break;
    case "reload": cur?.isLoading() ? cur.stop() : cur?.reload(); break;
    case "new": win.newTab(); break;
    case "private": new Win(true).newTab(); break;
    case "select": win.tabs[a] && win.select(win.tabs[a]); break;
    case "close": win.tabs[a] && win.close(win.tabs[a]); break;
    case "engine": if (ENGINES[a]) { prefs.engine = a; savePrefs(); wins.forEach(w => w.sync()); } break;
    case "mode": prefs.mode = a === "light" ? "light" : "dark"; savePrefs(); wins.forEach(w => w.sync()); break;
    case "find": cur && (a ? cur.findInPage(a) : cur.stopFindInPage("clearSelection")); break;
    case "key": keys(win, a); break;
  }
});

app.on("web-contents-created", (_e, wc) => wc.on("will-attach-webview", ev => ev.preventDefault()));
app.whenReady().then(() => {
  Menu.setApplicationMenu(process.platform === "darwin" ? Menu.buildFromTemplate([{ role: "appMenu" }, { role: "editMenu" }, { role: "windowMenu" }]) : null);
  guard(session.defaultSession);
  const args = process.argv.slice(app.isPackaged ? 1 : 2).filter(a => !a.startsWith("-"));
  const w = new Win(); if (args.length) args.forEach(a => w.newTab(toUrl(a) || NEWTAB)); else w.newTab();
  app.on("activate", () => { if (!wins.size) new Win().newTab(); });
});
app.on("window-all-closed", () => { if (process.platform !== "darwin") app.quit(); });
