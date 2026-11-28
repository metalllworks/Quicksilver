/* Quicksilver WebExtensions runtime: the chrome.* / browser.* API for Chrome (MV2/MV3), Edge and Firefox
 * extensions. Injected into each extension's isolated content-script world and into its own pages
 * (background, popup, options). The config placeholder below is filled in by Quicksilver: {id, token, ctx, manifest, messages, lang}. */
(() => {
  "use strict";
  if (globalThis.__qsext) return;
  const C = __QS_CONFIG__;
  const BASE = C.base || "chrome-extension://" + C.id + "/";
  const handler = () => window.webkit.messageHandlers.qsext;
  const post = (m, a) => handler().postMessage({ t: C.token, m, a: a === undefined ? [] : a });

  class Ev {
    constructor() { this.l = []; }
    addListener(f) { if (typeof f === "function" && !this.l.includes(f)) this.l.push(f); }
    removeListener(f) { this.l = this.l.filter(x => x !== f); }
    hasListener(f) { return this.l.includes(f); }
    hasListeners() { return this.l.length > 0; }
    _fire(...a) { for (const f of [...this.l]) { try { f(...a); } catch (e) { console.error(e); } } }
  }

  const runtime = {};
  const errText = e => String((e && e.message) || e || "Unknown error");
  /* Every API returns a Promise, and also calls a trailing callback (Chrome style) with runtime.lastError set on failure. */
  function wrap(p, cb, map) {
    p = Promise.resolve(p).then(r => (map ? map(r) : r));
    if (typeof cb !== "function") return p.catch(e => { throw new Error(errText(e)); });
    p.then(r => cb(r), e => {
      runtime.lastError = { message: errText(e) };
      try { cb(); } finally { runtime.lastError = undefined; }
    });
  }
  const call = (m, args, map) => {
    args = [...args];
    while (args.length && args[args.length - 1] === undefined) args.pop();
    const cb = typeof args[args.length - 1] === "function" ? args.pop() : null;
    return wrap(post(m, args), cb, map);
  };
  const fn = m => (...a) => call(m, a);
  const local = (v, cb) => wrap(v, cb);

  /* Unknown APIs never throw: any namespace or method not implemented here resolves to undefined. */
  const stub = name => new Proxy({}, {
    get(t, p) {
      if (typeof p !== "string" || p === "then") return undefined;
      if (!(p in t)) t[p] = /^on[A-Z]/.test(p) ? new Ev() : /^[A-Z_]+$/.test(p) ? p : (...a) => { const cb = a.find(x => typeof x === "function"); return wrap(undefined, cb); };
      return t[p];
    },
  });

  /* ---- i18n ------------------------------------------------------------------------------------- */
  const msgs = C.messages || {};
  function getMessage(name, subs) {
    const m = msgs[String(name).toLowerCase()];
    if (name === "@@extension_id") return C.id;
    if (name === "@@ui_locale") return C.lang.replace("-", "_");
    if (name === "@@bidi_dir") return "ltr";
    if (!m) return "";
    subs = subs == null ? [] : Array.isArray(subs) ? subs.map(String) : [String(subs)];
    const ph = {};
    for (const [k, v] of Object.entries(m.placeholders || {})) ph[k.toLowerCase()] = v.content.replace(/\$(\d)/g, (_, i) => subs[i - 1] ?? "");
    return m.message.replace(/\$([A-Za-z0-9_@]+)\$/g, (_, k) => ph[k.toLowerCase()] ?? "").replace(/\$(\d)/g, (_, i) => subs[i - 1] ?? "").replace(/\$\$/g, "$");
  }

  /* ---- runtime & messaging ---------------------------------------------------------------------- */
  const onMessage = new Ev(), onConnect = new Ev();
  Object.assign(runtime, {
    id: C.id,
    lastError: undefined,
    getURL: p => BASE + String(p || "").replace(/^\//, ""),
    getManifest: () => JSON.parse(JSON.stringify(C.manifest)),
    sendMessage(...a) {
      if (a.length >= 2 && typeof a[0] === "string" && /^[a-p]{32}$|@|^\{/.test(a[0]) && typeof a[1] !== "function") a.shift();
      const cb = typeof a[a.length - 1] === "function" ? a.pop() : null;
      return wrap(post("runtime.sendMessage", [a[0]]), cb);
    },
    connect(...a) {
      if (typeof a[0] === "string") a.shift();
      return openPort((a[0] && a[0].name) || "", null);
    },
    onMessage, onConnect,
    onMessageExternal: new Ev(), onConnectExternal: new Ev(),
    onInstalled: new Ev(), onStartup: new Ev(), onSuspend: new Ev(), onUpdateAvailable: new Ev(),
    getPlatformInfo: cb => local({ os: C.os || "linux", arch: C.arch || "x86-64", nacl_arch: C.arch || "x86-64" }, cb),
    getBrowserInfo: cb => local({ name: "Quicksilver", vendor: "Quicksilver", version: "2.0", buildID: "0" }, cb),
    openOptionsPage: cb => call("runtime.openOptionsPage", [cb]),
    setUninstallURL: (u, cb) => local(undefined, cb),
    reload: () => post("runtime.reload"),
    requestUpdateCheck: cb => local(["no_update"], cb),
    getBackgroundPage: cb => local(C.ctx === "background" ? window : null, cb),
    getContexts: (f, cb) => local([], cb),
  });

  /* Long-lived ports (runtime.connect / tabs.connect). */
  const ports = new Map();
  function makePort(pid, name, sender, ready) {
    ready = ready || Promise.resolve();
    const port = {
      name, sender,
      onMessage: new Ev(), onDisconnect: new Ev(),
      /* messages sent before the other end is connected are delivered once it is */
      postMessage: msg => { ready.then(() => post("port.post", [pid, msg]), () => {}); },
      disconnect: () => { if (ports.delete(pid)) ready.then(() => post("port.close", [pid]), () => {}); },
    };
    ports.set(pid, port);
    return port;
  }
  function openPort(name, tabId) {
    const pid = Math.random().toString(36).slice(2) + Date.now().toString(36);
    let open;
    const ready = new Promise((res, rej) => { open = { res, rej }; });
    const port = makePort(pid, name, undefined, ready);
    post("port.open", [pid, name, tabId]).then(open.res, e => {
      open.rej(e);
      runtime.lastError = { message: errText(e) };
      try { if (ports.delete(pid)) port.onDisconnect._fire(port); } finally { runtime.lastError = undefined; }
    });
    return port;
  }

  /* Called by Quicksilver to deliver things into this context. */
  const __qsext = {
    dispatch(msg, sender) {
      if (!onMessage.hasListeners()) return Promise.resolve({ none: true });
      return new Promise(res => {
        let done = false, keep = false;
        const send = v => { if (!done) { done = true; res({ v: v === undefined ? null : v }); } };
        for (const f of [...onMessage.l]) {
          let r;
          try { r = f(msg, sender, send); } catch (e) { console.error(e); continue; }
          if (r === true) keep = true;
          else if (r && typeof r.then === "function") { keep = true; r.then(send, e => send(undefined)); }
        }
        if (!keep) send(undefined);
        else setTimeout(() => send(undefined), 5 * 60e3);
      });
    },
    portOpen(pid, name, sender) {
      if (!onConnect.hasListeners()) return false;
      onConnect._fire(makePort(pid, name, sender));
      return true;
    },
    portMessage(pid, msg) { const p = ports.get(pid); if (p) p.onMessage._fire(msg, p); },
    portClosed(pid) { const p = ports.get(pid); if (p) { ports.delete(pid); p.onDisconnect._fire(p); } },
    emit(path, args) {
      let o = api;
      for (const k of path.split(".")) o = o && o[k];
      if (o && o._fire) o._fire(...args);
    },
  };
  Object.defineProperty(globalThis, "__qsext", { value: __qsext });

  /* ---- storage ---------------------------------------------------------------------------------- */
  const area = name => ({
    get: (keys, cb) => (typeof keys === "function" ? call("storage.get", [name, null, keys]) : call("storage.get", [name, keys ?? null, cb])),
    set: (items, cb) => call("storage.set", [name, items, cb]),
    remove: (keys, cb) => call("storage.remove", [name, keys, cb]),
    clear: cb => call("storage.clear", [name, cb]),
    getBytesInUse: (k, cb) => local(0, typeof k === "function" ? k : cb),
    setAccessLevel: (o, cb) => local(undefined, cb),
    onChanged: new Ev(),
    QUOTA_BYTES: 10485760,
  });
  const storage = { local: area("local"), sync: area("sync"), session: area("session"), managed: { get: (k, cb) => local({}, typeof k === "function" ? k : cb), onChanged: new Ev() }, onChanged: new Ev() };

  /* ---- tabs / windows --------------------------------------------------------------------------- */
  const tabs = {
    query: fn("tabs.query"), get: fn("tabs.get"), getCurrent: fn("tabs.getCurrent"),
    create: fn("tabs.create"), update: (...a) => call("tabs.update", typeof a[0] === "object" ? [null, ...a] : a),
    remove: fn("tabs.remove"), reload: (...a) => call("tabs.reload", typeof a[0] === "number" ? a : [null, ...a]),
    duplicate: fn("tabs.duplicate"), highlight: (i, cb) => local(undefined, cb),
    sendMessage: (tabId, msg, opts, cb) => call("tabs.sendMessage", [tabId, msg, typeof opts === "function" ? opts : cb]),
    connect: (tabId, info) => openPort((info && info.name) || "", tabId),
    executeScript: (...a) => {
      const [tabId, d, cb] = typeof a[0] === "number" || a[0] == null && a.length > 1 ? a : [null, ...a];
      return call("tabs.executeScript", [tabId, d, cb]);
    },
    insertCSS: (...a) => {
      const [tabId, d, cb] = typeof a[0] === "number" || a[0] == null && a.length > 1 ? a : [null, ...a];
      return call("tabs.insertCSS", [tabId, d, cb]);
    },
    removeCSS: (...a) => local(undefined, a.find(x => typeof x === "function")),
    captureVisibleTab: fn("tabs.captureVisibleTab"),
    detectLanguage: (t, cb) => local(C.lang, typeof t === "function" ? t : cb),
    getZoom: (t, cb) => local(1, typeof t === "function" ? t : cb), setZoom: (...a) => local(undefined, a.find(x => typeof x === "function")),
    onCreated: new Ev(), onUpdated: new Ev(), onActivated: new Ev(), onRemoved: new Ev(), onHighlighted: new Ev(),
    onMoved: new Ev(), onReplaced: new Ev(), onAttached: new Ev(), onDetached: new Ev(), onZoomChange: new Ev(),
    TAB_ID_NONE: -1,
  };
  const windows = {
    get: fn("windows.get"), getCurrent: fn("windows.getCurrent"), getLastFocused: fn("windows.getCurrent"), getAll: fn("windows.getAll"),
    create: fn("windows.create"), update: (id, i, cb) => local({ id }, cb), remove: fn("windows.remove"),
    onCreated: new Ev(), onRemoved: new Ev(), onFocusChanged: new Ev(), onBoundsChanged: new Ev(),
    WINDOW_ID_NONE: -1, WINDOW_ID_CURRENT: -2,
  };

  /* ---- scripting (MV3) -------------------------------------------------------------------------- */
  const scripting = {
    executeScript: (d, cb) => call("scripting.executeScript", [{ ...d, func: d.func ? String(d.func) : undefined, function: undefined, args: d.args || [] }, cb]),
    insertCSS: (d, cb) => call("scripting.insertCSS", [d, cb]),
    removeCSS: (d, cb) => local(undefined, cb),
    registerContentScripts: (s, cb) => local(undefined, cb), unregisterContentScripts: (s, cb) => local(undefined, typeof s === "function" ? s : cb),
    getRegisteredContentScripts: (f, cb) => local([], typeof f === "function" ? f : cb),
    ExecutionWorld: { ISOLATED: "ISOLATED", MAIN: "MAIN" },
  };

  /* ---- toolbar button --------------------------------------------------------------------------- */
  const action = {
    setBadgeText: fn("action.setBadgeText"), getBadgeText: fn("action.getBadgeText"),
    setBadgeBackgroundColor: fn("action.setBadgeBackgroundColor"), getBadgeBackgroundColor: (d, cb) => local([217, 48, 37, 255], cb),
    setBadgeTextColor: (d, cb) => local(undefined, cb),
    setTitle: fn("action.setTitle"), getTitle: fn("action.getTitle"),
    setIcon: (d, cb) => call("action.setIcon", [{ path: d && d.path, tabId: d && d.tabId }, cb]),
    setPopup: fn("action.setPopup"), getPopup: fn("action.getPopup"),
    enable: (t, cb) => local(undefined, typeof t === "function" ? t : cb), disable: (t, cb) => local(undefined, typeof t === "function" ? t : cb),
    isEnabled: (t, cb) => local(true, typeof t === "function" ? t : cb),
    openPopup: fn("action.openPopup"), getUserSettings: cb => local({ isOnToolbar: true }, cb),
    onClicked: new Ev(),
  };

  /* ---- alarms (run in this context) ------------------------------------------------------------- */
  const alarmMap = new Map(), onAlarm = new Ev();
  const alarms = {
    create(name, info, cb) {
      if (typeof name === "object") { cb = info; info = name; name = ""; }
      info = info || {};
      const old = alarmMap.get(name); if (old) clearTimeout(old.timer);
      const delay = info.when ? Math.max(0, info.when - Date.now()) : (info.delayInMinutes ?? info.periodInMinutes ?? 0) * 60e3;
      const a = { name, scheduledTime: Date.now() + delay, periodInMinutes: info.periodInMinutes };
      const fire = () => {
        if (a.periodInMinutes) { a.scheduledTime = Date.now() + a.periodInMinutes * 60e3; a.timer = setTimeout(fire, a.periodInMinutes * 60e3); }
        else alarmMap.delete(name);
        onAlarm._fire({ name: a.name, scheduledTime: a.scheduledTime, periodInMinutes: a.periodInMinutes });
      };
      a.timer = setTimeout(fire, delay);
      alarmMap.set(name, a);
      return local(undefined, cb);
    },
    get: (name, cb) => { if (typeof name === "function") { cb = name; name = ""; } const a = alarmMap.get(name || ""); return local(a ? { name: a.name, scheduledTime: a.scheduledTime, periodInMinutes: a.periodInMinutes } : undefined, cb); },
    getAll: cb => local([...alarmMap.values()].map(a => ({ name: a.name, scheduledTime: a.scheduledTime, periodInMinutes: a.periodInMinutes })), cb),
    clear: (name, cb) => { if (typeof name === "function") { cb = name; name = ""; } const a = alarmMap.get(name || ""); if (a) clearTimeout(a.timer); return local(alarmMap.delete(name || ""), cb); },
    clearAll: cb => { for (const a of alarmMap.values()) clearTimeout(a.timer); alarmMap.clear(); return local(true, cb); },
    onAlarm,
  };

  /* ---- context menus: accepted (so extensions run), not shown yet -------------------------------- */
  let menuSeq = 0;
  const contextMenus = {
    create: (p, cb) => { setTimeout(() => cb && cb(), 0); return (p && p.id) || ++menuSeq; },
    update: (id, p, cb) => local(undefined, cb), remove: (id, cb) => local(undefined, cb), removeAll: cb => local(undefined, cb),
    onClicked: new Ev(), onShown: new Ev(), onHidden: new Ev(),
    ContextType: { ALL: "all", PAGE: "page", SELECTION: "selection", LINK: "link", IMAGE: "image", ACTION: "action" },
  };

  const api = {
    runtime,
    extension: {
      getURL: runtime.getURL, inIncognitoContext: false,
      getBackgroundPage: () => (C.ctx === "background" ? window : null), getViews: () => (C.ctx === "content" ? [] : [window]),
      isAllowedIncognitoAccess: cb => local(false, cb), isAllowedFileSchemeAccess: cb => local(false, cb),
      sendMessage: runtime.sendMessage, onMessage, onRequest: onMessage,
    },
    i18n: {
      getMessage, getUILanguage: () => C.lang, getAcceptLanguages: cb => local([C.lang, C.lang.split("-")[0]], cb),
      detectLanguage: (t, cb) => local({ isReliable: false, languages: [] }, cb),
    },
    storage, tabs, windows, scripting, alarms, contextMenus, menus: contextMenus,
    action, browserAction: action, pageAction: { ...action, show: (t, cb) => local(undefined, cb), hide: (t, cb) => local(undefined, cb) },
    notifications: {
      create: (...a) => { if (typeof a[0] !== "string") a.unshift(""); return call("notifications.create", a); },
      clear: (id, cb) => local(true, cb), getAll: cb => local({}, cb), update: (id, o, cb) => local(true, cb),
      onClicked: new Ev(), onClosed: new Ev(), onButtonClicked: new Ev(),
    },
    permissions: {
      contains: (p, cb) => local(true, cb), request: (p, cb) => local(true, cb), remove: (p, cb) => local(false, cb),
      getAll: cb => local({ permissions: (C.manifest.permissions || []).filter(x => !/[:/*<]/.test(x)), origins: [...(C.manifest.host_permissions || []), ...(C.manifest.permissions || []).filter(x => /[:/*<]/.test(x))] }, cb),
      onAdded: new Ev(), onRemoved: new Ev(),
    },
    downloads: { download: fn("downloads.download"), search: (q, cb) => local([], cb), onChanged: new Ev(), onCreated: new Ev(), onErased: new Ev() },
    idle: { queryState: (s, cb) => local("active", cb), setDetectionInterval: () => {}, onStateChanged: new Ev() },
    commands: { getAll: cb => local(Object.entries(C.manifest.commands || {}).map(([name, c]) => ({ name, description: c.description || "", shortcut: "" })), cb), onCommand: new Ev() },
  };

  const root = new Proxy(api, { get: (t, p) => (p in t || typeof p !== "string" ? t[p] : (t[p] = stub(p))) });
  globalThis.chrome = root;
  globalThis.browser = root;

  /* storage.onChanged also fires area.onChanged */
  const sc = storage.onChanged._fire.bind(storage.onChanged);
  storage.onChanged._fire = (changes, name) => { sc(changes, name); storage[name] && storage[name].onChanged && storage[name].onChanged._fire(changes); };

  if (C.ctx === "background") {
    /* Service-worker globals, so MV3 background scripts run as a page. */
    globalThis.importScripts = (...urls) => {
      for (const u of urls) {
        const r = new XMLHttpRequest();
        r.open("GET", new URL(u, location.href).href, false);
        r.send();
        (0, eval)(r.responseText + "\n//# sourceURL=" + u);
      }
    };
    globalThis.clients = globalThis.clients || { matchAll: async () => [], claim: async () => {}, get: async () => undefined, openWindow: async u => { api.tabs.create({ url: u }); } };
    globalThis.skipWaiting = async () => {};
    globalThis.registration = globalThis.registration || { scope: BASE, showNotification: (t, o) => api.notifications.create({ title: t, message: (o && o.body) || "", iconUrl: o && o.icon }), active: {} };
    addEventListener("load", () => { dispatchEvent(new Event("install")); dispatchEvent(new Event("activate")); });
  }
})();
