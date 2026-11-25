"use strict";
/* Runs in extension pages (background pages and popups). Electron implements only part of chrome.*;
   the toolbar button, tab, window and scripting calls it lacks are filled in here and carried out by Quicksilver (extensions.js).
   Electron runs no preload in extension service workers, so extensions.js copies install() from between the markers into those (see stage()). */
const { contextBridge, ipcRenderer } = require("electron");
if (/^chrome-extension:/.test(globalThis.location?.href || "")) {
  const bridge = {
    call: (m, a) => ipcRenderer.invoke("qsx", m, a),
    on: fn => ipcRenderer.on("qsx-ev", (_e, ev, args) => fn(ev, args)),
  };
  /* install:start */
  const install = q => {
    const c = globalThis.chrome; if (!c) return;
    class Ev {
      constructor() { this.l = []; }
      addListener(f) { this.l.push(f); } removeListener(f) { this.l = this.l.filter(x => x !== f); } hasListener(f) { return this.l.includes(f); } hasListeners() { return !!this.l.length; }
      fire(args) { for (const f of this.l) try { f(...args); } catch (e) { console.error(e); } }
    }
    const evs = {};
    const ev = name => evs[name] || (evs[name] = new Ev());
    q.on((name, args) => evs[name] && evs[name].fire(args));
    /* promise or callback, like Chrome */
    const fn = m => (...a) => {
      const cb = typeof a[a.length - 1] === "function" ? a.pop() : null;
      const p = q.call(m, JSON.parse(JSON.stringify(a, (_k, v) => typeof v === "function" ? String(v) : v === undefined ? null : v)));
      if (!cb) return p;
      p.then(r => { try { cb(r); } catch (e) { console.error(e); } }, e => { try { c.runtime.lastError = { message: String(e && e.message || e) }; cb(); } finally { delete c.runtime.lastError; } });
    };
    const touched = new Set();
    const def = (obj, name, val) => { if (obj === c) touched.add(name); try { Object.defineProperty(obj, name, { value: val, configurable: true, writable: true, enumerable: true }); } catch (e) {} };
    const action = {};
    for (const m of ["setBadgeText", "getBadgeText", "setBadgeBackgroundColor", "getBadgeBackgroundColor", "setTitle", "getTitle", "setPopup", "getPopup", "setIcon", "enable", "disable", "openPopup"]) action[m] = fn("action." + m);
    action.setBadgeTextColor = () => Promise.resolve();
    action.onClicked = ev("action.onClicked");
    def(c, "action", action); def(c, "browserAction", action); def(c, "pageAction", action);
    const tabs = c.tabs || {}; def(c, "tabs", tabs);
    for (const m of ["query", "get", "create", "update", "remove", "reload", "captureVisibleTab", "duplicate", "getCurrent"]) def(tabs, m, fn("tabs." + m));
    for (const e of ["onCreated", "onUpdated", "onActivated", "onRemoved"]) def(tabs, e, ev("tabs." + e));
    const windows = { WINDOW_ID_CURRENT: -2, WINDOW_ID_NONE: -1, onFocusChanged: ev("windows.onFocusChanged"), onCreated: ev("windows.onCreated"), onRemoved: ev("windows.onRemoved") };
    for (const m of ["getAll", "get", "getCurrent", "getLastFocused", "create", "update", "remove"]) windows[m] = fn("windows." + m);
    def(c, "windows", windows);
    const scripting = c.scripting || {}; def(c, "scripting", scripting);
    if (!scripting.executeScript) def(scripting, "executeScript", fn("scripting.executeScript"));
    if (!scripting.insertCSS) def(scripting, "insertCSS", fn("scripting.insertCSS"));
    if (!c.notifications) def(c, "notifications", { create: fn("notifications.create"), clear: () => Promise.resolve(true), onClicked: ev("notifications.onClicked") });
    const done = (v, a) => { const cb = typeof a[a.length - 1] === "function" ? a[a.length - 1] : null; if (cb) setTimeout(() => cb(v)); return Promise.resolve(v); };
    const man = c.runtime?.getManifest?.() || {};
    if (!c.permissions) def(c, "permissions", { contains: (...a) => done(true, a), request: (...a) => done(true, a), remove: (...a) => done(false, a),
      getAll: (...a) => done({ permissions: man.permissions || [], origins: man.host_permissions || [] }, a), onAdded: ev("permissions.onAdded"), onRemoved: ev("permissions.onRemoved") });
    if (!c.alarms) {
      const timers = {}, alarms = {};
      const clear = n => { clearTimeout(timers[n]); clearInterval(timers[n]); const had = n in alarms; delete alarms[n]; delete timers[n]; return had; };
      def(c, "alarms", {
        create: (...a) => {
          const name = typeof a[0] === "string" ? a[0] : "", o = (typeof a[0] === "string" ? a[1] : a[0]) || {};
          clear(name);
          const first = o.when ? Math.max(0, o.when - Date.now()) : (o.delayInMinutes ?? o.periodInMinutes ?? 0) * 60000;
          const al = alarms[name] = { name, scheduledTime: Date.now() + first, periodInMinutes: o.periodInMinutes };
          const fire = () => { al.scheduledTime = Date.now() + (o.periodInMinutes || 0) * 60000; evs["alarms.onAlarm"]?.fire([{ ...al }]); if (!o.periodInMinutes) clear(name); };
          timers[name] = setTimeout(() => { fire(); if (o.periodInMinutes && name in alarms) timers[name] = setInterval(fire, o.periodInMinutes * 60000); }, first);
          return done(undefined, a);
        },
        get: (...a) => done(alarms[typeof a[0] === "string" ? a[0] : ""], a), getAll: (...a) => done(Object.values(alarms), a),
        clear: (...a) => done(clear(typeof a[0] === "string" ? a[0] : ""), a), clearAll: (...a) => done(Object.keys(alarms).map(clear).length > 0, a), onAlarm: ev("alarms.onAlarm"),
      });
    }
    /* Anything else Electron lacks answers with nothing instead of throwing, so an extension that touches it still starts. */
    const stub = () => new Proxy({}, { get(t, p) {
      if (typeof p !== "string" || p === "then") return undefined;
      if (!(p in t)) t[p] = /^on[A-Z]/.test(p) ? new Ev() : /^[A-Z][A-Z_]+$/.test(p) ? p : (...a) => done(undefined, a);
      return t[p];
    } });
    for (const ns of ["commands", "contextMenus", "menus", "idle", "sidePanel", "declarativeNetRequest", "offscreen", "userScripts", "webNavigation", "cookies", "history",
      "bookmarks", "downloads", "sessions", "topSites", "tabGroups", "search", "fontSettings", "privacy", "proxy", "contentSettings", "browsingData", "identity", "system", "tts", "gcm", "omnibox"])
      if (!c[ns]) def(c, ns, stub());
    // Electron also defines a separate browser.* in service workers, which some extensions use instead of chrome.*
    const b = globalThis.browser;
    if (b && b !== c) for (const k of touched) def(b, k, c[k]);
  };
  /* install:end */
  // background pages run without context isolation, so this preload already shares their world
  if (process.contextIsolated) contextBridge.executeInMainWorld({ func: install, args: [bridge] });
  else install(bridge);
}
