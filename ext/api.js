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

  /* WebKitGTK has no requestIdleCallback; extensions written for Chrome call it unguarded. */
  if (typeof globalThis.requestIdleCallback !== "function") {
    globalThis.requestIdleCallback = (f, o) => {
      const t0 = Date.now();
      return setTimeout(() => f({ didTimeout: false, timeRemaining: () => Math.max(0, 50 - (Date.now() - t0)) }), 1);
    };
    globalThis.cancelIdleCallback = id => clearTimeout(id);
  }

  /* Unknown APIs never throw: any namespace or method not implemented here resolves to undefined. */
  const stub = name => new Proxy({}, {
    get(t, p) {
      if (typeof p !== "string" || p === "then") return undefined;
      if (!(p in t)) t[p] = /^on[A-Z]/.test(p) ? new Ev() : /^[A-Z_]+$/.test(p) ? p : (...a) => { const cb = a.find(x => typeof x === "function"); return wrap(undefined, cb); };
      return t[p];
    },
  });

  /* permissions the manifest asks for, required or optional */
  const asked = new Set([...(C.manifest.permissions || []), ...(C.manifest.optional_permissions || [])].filter(x => typeof x === "string"));
  if (C.manifest.omnibox) asked.add("omnibox");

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
    getContexts: (f, cb) => call("runtime.getContexts", typeof f === "function" ? [{}, f] : [f || {}, cb]),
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
    registerContentScripts: fn("scripting.registerContentScripts"), updateContentScripts: fn("scripting.updateContentScripts"),
    unregisterContentScripts: (f, cb) => call("scripting.unregisterContentScripts", typeof f === "function" ? [null, f] : [f, cb]),
    getRegisteredContentScripts: (f, cb) => call("scripting.getRegisteredContentScripts", typeof f === "function" ? [null, f] : [f, cb]),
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

  if (C.os !== "win") {
    if (asked.has("cookies")) api.cookies = {
      get: fn("cookies.get"), getAll: fn("cookies.getAll"), set: fn("cookies.set"), remove: fn("cookies.remove"), getAllCookieStores: fn("cookies.getAllCookieStores"),
      onChanged: new Ev(), SameSiteStatus: { NO_RESTRICTION: "no_restriction", LAX: "lax", STRICT: "strict", UNSPECIFIED: "unspecified" },
      OnChangedCause: { EVICTED: "evicted", EXPIRED: "expired", EXPLICIT: "explicit", EXPIRED_OVERWRITE: "expired_overwrite", OVERWRITE: "overwrite" },
    };
    if (C.ctx === "background" && C.firefox) api.contentScripts = {
      register: (o, cb) => call("contentScripts.register", [o, cb], id => ({ unregister: () => post("contentScripts.unregister", [id]) })),
    };
    Object.assign(api.permissions, { contains: fn("permissions.contains"), request: fn("permissions.request"), remove: fn("permissions.remove"), getAll: fn("permissions.getAll") });
    const nav = () => ({ onBeforeNavigate: new Ev(), onCommitted: new Ev(), onDOMContentLoaded: new Ev(), onCompleted: new Ev(), onErrorOccurred: new Ev(),
                         onCreatedNavigationTarget: new Ev(), onReferenceFragmentUpdated: new Ev(), onTabReplaced: new Ev(), onHistoryStateUpdated: new Ev() });
    api.webNavigation = { ...nav(), getFrame: fn("webNavigation.getFrame"), getAllFrames: fn("webNavigation.getAllFrames") };
    api.offscreen = {
      createDocument: fn("offscreen.createDocument"), hasDocument: fn("offscreen.hasDocument"), closeDocument: fn("offscreen.closeDocument"),
      Reason: Object.fromEntries(["TESTING", "AUDIO_PLAYBACK", "IFRAME_SCRIPTING", "DOM_SCRAPING", "BLOBS", "DOM_PARSER", "USER_MEDIA", "DISPLAY_MEDIA", "WEB_RTC",
                                  "CLIPBOARD", "LOCAL_STORAGE", "WORKERS", "BATTERY_STATUS", "MATCH_MEDIA", "GEOLOCATION"].map(k => [k, k])),
    };
    api.sidePanel = {
      open: fn("sidePanel.open"), setOptions: fn("sidePanel.setOptions"), getOptions: fn("sidePanel.getOptions"),
      setPanelBehavior: fn("sidePanel.setPanelBehavior"), getPanelBehavior: fn("sidePanel.getPanelBehavior"),
    };
  }

  if (C.os !== "win") {
    const setting = k => {
      const st = { onChange: new Ev() };
      st.get = (d, cb) => call("privacy.get", [k, typeof d === "function" ? d : cb]);
      st.set = (d, cb) => call("privacy.set", [k, d && d.value, cb]);
      st.clear = (d, cb) => call("privacy.clear", [k, typeof d === "function" ? d : cb]);
      return st;
    };
    const group = (g, keys) => Object.fromEntries(keys.map(k => [k, setting(g + "." + k)]));
    api.privacy = {
      network: group("network", ["networkPredictionEnabled", "webRTCIPHandlingPolicy"]),
      services: group("services", ["alternateErrorPagesEnabled", "autofillAddressEnabled", "autofillCreditCardEnabled", "autofillEnabled", "passwordSavingEnabled",
                                   "safeBrowsingEnabled", "safeBrowsingExtendedReportingEnabled", "searchSuggestEnabled", "spellingServiceEnabled", "translationServiceEnabled"]),
      websites: group("websites", ["hyperlinkAuditingEnabled", "referrersEnabled", "thirdPartyCookiesAllowed", "doNotTrackEnabled", "protectedContentEnabled",
                                   "topicsEnabled", "fledgeEnabled", "adMeasurementEnabled"]),
      IPHandlingPolicy: { DEFAULT: "default", DEFAULT_PUBLIC_AND_PRIVATE_INTERFACES: "default_public_and_private_interfaces",
                          DEFAULT_PUBLIC_INTERFACE_ONLY: "default_public_interface_only", DISABLE_NON_PROXIED_UDP: "disable_non_proxied_udp" },
    };
  }

  {
    const d = m => fn("dnr." + m);
    api.declarativeNetRequest = {
      MAX_NUMBER_OF_DYNAMIC_RULES: 30000, MAX_NUMBER_OF_SESSION_RULES: 5000, MAX_NUMBER_OF_UNSAFE_DYNAMIC_RULES: 5000, MAX_NUMBER_OF_UNSAFE_SESSION_RULES: 5000,
      MAX_NUMBER_OF_REGEX_RULES: 1000, MAX_NUMBER_OF_STATIC_RULESETS: 100, MAX_NUMBER_OF_ENABLED_STATIC_RULESETS: 50, GUARANTEED_MINIMUM_STATIC_RULES: 30000,
      DYNAMIC_RULESET_ID: "_dynamic", SESSION_RULESET_ID: "_session",
      RuleActionType: { BLOCK: "block", REDIRECT: "redirect", ALLOW: "allow", UPGRADE_SCHEME: "upgradeScheme", MODIFY_HEADERS: "modifyHeaders", ALLOW_ALL_REQUESTS: "allowAllRequests" },
      ResourceType: { MAIN_FRAME: "main_frame", SUB_FRAME: "sub_frame", STYLESHEET: "stylesheet", SCRIPT: "script", IMAGE: "image", FONT: "font", OBJECT: "object", XMLHTTPREQUEST: "xmlhttprequest", PING: "ping", CSP_REPORT: "csp_report", MEDIA: "media", WEBSOCKET: "websocket", WEBTRANSPORT: "webtransport", WEBBUNDLE: "webbundle", OTHER: "other" },
      DomainType: { FIRST_PARTY: "firstParty", THIRD_PARTY: "thirdParty" },
      getEnabledRulesets: d("getEnabledRulesets"), updateEnabledRulesets: d("updateEnabledRulesets"),
      getDynamicRules: d("getDynamicRules"), updateDynamicRules: d("updateDynamicRules"),
      getSessionRules: d("getSessionRules"), updateSessionRules: d("updateSessionRules"),
      isRegexSupported: d("isRegexSupported"), getAvailableStaticRuleCount: d("getAvailableStaticRuleCount"),
      getMatchedRules: d("getMatchedRules"), setExtensionActionOptions: d("setExtensionActionOptions"), testMatchOutcome: d("testMatchOutcome"),
      onRuleMatchedDebug: new Ev(),
    };
  }

  if (C.ctx === "devtools") {
    const onNavigated = new Ev();
    const panels = [];
    api.webNavigation.onCommitted.addListener(d => { if (d.tabId === C.tabId) onNavigated._fire(d.url); });
    const evalIn = (code, o, cb) => {
      if (typeof o === "function") cb = o;
      post("devtools.eval", [String(code)]).then(r => cb && ("x" in r ? cb(undefined, { isException: true, value: r.x }) : cb(r.v, undefined)),
        e => cb && cb(undefined, { isError: true, code: "E_PROTOCOLERROR", description: errText(e) }));
    };
    let strip = null, body = null;
    const show = p => {
      for (const q of panels) {
        const on = q === p;
        q.tab.setAttribute("aria-selected", on);
        q.frame.hidden = !on;
        if (!on && q.on) q.panel.onHidden._fire();
        if (on && q.ready && !q.on) q.panel.onShown._fire(q.frame.contentWindow);
        q.on = on && q.ready;
      }
    };
    const chromeUi = () => {
      if (strip) return;
      const host = document.createElement("div");
      host.style.cssText = "position:fixed;inset:0;z-index:2147483647";
      const root = host.attachShadow({ mode: "closed" });
      root.innerHTML = `<style>
        :host{display:flex;flex-direction:column;background:#111614;color:#fff;font:13px system-ui,sans-serif}
        nav{display:flex;gap:6px;padding:8px}
        button{all:unset;cursor:pointer;padding:6px 14px;border-radius:14px;color:#ffffffb0;border:1px solid transparent}
        button:hover{color:#fff}
        button:focus-visible{outline:2px solid #fff}
        button[aria-selected=true]{color:#fff;background:#ffffff14;border-color:#ffffff30;border-top-color:#ffffff80;border-left-color:#ffffff60}
        main{flex:1;position:relative} iframe{position:absolute;inset:0;width:100%;height:100%;border:0;background:#fff} iframe[hidden]{display:none}
      </style><nav role="tablist"></nav><main></main>`;
      strip = root.querySelector("nav"); body = root.querySelector("main");
      (document.body || document.documentElement).append(host);
    };
    const create = (title, icon, page, cb) => {
      chromeUi();
      const panel = { onShown: new Ev(), onHidden: new Ev(), onSearch: new Ev(), createStatusBarButton: () => ({ onClicked: new Ev(), update() {} }), show: () => show(p) };
      const p = { panel, ready: false, on: false, tab: document.createElement("button"), frame: document.createElement("iframe") };
      p.tab.textContent = title; p.tab.setAttribute("role", "tab"); p.tab.onclick = () => show(p);
      p.frame.hidden = true; p.frame.src = new URL(page, BASE).href;
      p.frame.onload = () => { p.ready = true; if (p.tab.getAttribute("aria-selected") === "true") show(p); };
      panels.push(p); strip.append(p.tab); body.append(p.frame);
      if (panels.length === 1) p.tab.setAttribute("aria-selected", "true");
      return wrap(panel, cb);
    };
    api.devtools = {
      inspectedWindow: { tabId: C.tabId, eval: evalIn, reload: () => api.tabs.reload(C.tabId), getResources: cb => local([], cb), onResourceAdded: new Ev(), onResourceContentCommitted: new Ev() },
      network: { onNavigated, onRequestFinished: new Ev(), getHAR: cb => local({ entries: [] }, cb) },
      panels: {
        create, themeName: matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "default", onThemeChanged: new Ev(),
        elements: { onSelectionChanged: new Ev() }, sources: { onSelectionChanged: new Ev() }, openResource: (u, l, c, cb) => local(undefined, typeof c === "function" ? c : cb), setOpenResourceHandler() {},
      },
    };
  }

  /* Extensions feature-detect (`if (browser.publicSuffix)`), so a namespace Quicksilver lacks is undefined, as in Chrome,
     unless the manifest asked for its permission: then it answers quietly instead of throwing. */
  const QUIET = new Set(["bookmarks", "browsingData", "contentSettings", "cookies", "debugger", "declarativeContent", "desktopCapture", "fontSettings", "gcm", "history",
    "identity", "management", "omnibox", "pageCapture", "power", "proxy", "search", "sessions", "tabCapture", "tabGroups", "topSites", "tts", "webRequest"]);
  if (asked.has("fontSettings") && C.os !== "win") {
    api.fontSettings = stub("fontSettings"); api.fontSettings.getFontList = fn("fonts.list");
  }
  if (asked.has("nativeMessaging")) {
    const gone = "Specified native messaging host not found.";
    runtime.sendNativeMessage = (h, m, cb) => wrap(Promise.reject(new Error(gone)), cb);
    runtime.connectNative = h => {
      const port = { name: h, onMessage: new Ev(), onDisconnect: new Ev(), postMessage() {}, disconnect() {} };
      setTimeout(() => { runtime.lastError = { message: gone }; port.error = { message: gone }; port.onDisconnect._fire(port); runtime.lastError = undefined; }, 0);
      return port;
    };
  }
  const root = new Proxy(api, { get: (t, p) => (p in t || typeof p !== "string" ? t[p] : QUIET.has(p) && asked.has(p) ? (t[p] = stub(p)) : undefined) });
  globalThis.chrome = root;
  globalThis.browser = root;

  /* storage.onChanged also fires area.onChanged */
  const sc = storage.onChanged._fire.bind(storage.onChanged);
  storage.onChanged._fire = (changes, name) => { sc(changes, name); storage[name] && storage[name].onChanged && storage[name].onChanged._fire(changes); };

  if (C.os === "win" && C.ctx !== "content") {
    /* Extension pages on Windows reach other sites through Quicksilver, limited to the hosts the extension declared. */
    const nativeFetch = globalThis.fetch.bind(globalThis);
    const toB64 = buf => { const b = new Uint8Array(buf); let s = ""; for (let i = 0; i < b.length; i += 0x8000) s += String.fromCharCode.apply(null, b.subarray(i, i + 0x8000)); return btoa(s); };
    const fromB64 = s => { const t = atob(s || ""); const b = new Uint8Array(t.length); for (let i = 0; i < t.length; i++) b[i] = t.charCodeAt(i); return b; };
    const elsewhere = u => { try { const x = new URL(u, location.href); return /^https?:$/.test(x.protocol) && x.origin !== location.origin; } catch (e) { return false; } };
    const skip = new Set(["content-encoding", "content-length", "transfer-encoding"]);
    const viaQuicksilver = async (url, method, headers, body, signal) => {
      if (signal && signal.aborted) throw new DOMException("The operation was aborted.", "AbortError");
      let r;
      try { r = await post("net.fetch", [url, method, headers, body]); } catch (e) { throw new TypeError("Failed to fetch"); }
      if (signal && signal.aborted) throw new DOMException("The operation was aborted.", "AbortError");
      return r;
    };
    globalThis.fetch = async (input, init) => {
      const req = new Request(input, init);
      if (!elsewhere(req.url)) return nativeFetch(input, init);
      const body = req.method === "GET" || req.method === "HEAD" ? null : toB64(await req.arrayBuffer());
      const r = await viaQuicksilver(req.url, req.method, [...req.headers], body, req.signal);
      const empty = req.method === "HEAD" || [101, 204, 205, 304].includes(r.status);
      const res = new Response(empty ? null : fromB64(r.body), { status: r.status, statusText: r.statusText, headers: r.headers.filter(([k]) => !skip.has(k.toLowerCase())) });
      Object.defineProperty(res, "url", { value: r.url });
      Object.defineProperty(res, "redirected", { value: r.url !== req.url });
      return res;
    };
    const NativeXHR = globalThis.XMLHttpRequest;
    globalThis.XMLHttpRequest = class extends EventTarget {
      constructor() {
        super();
        this._x = null; this._h = []; this._rh = []; this._state = 0; this._status = 0; this._statusText = ""; this._body = null; this._url = "";
        this.responseType = ""; this.timeout = 0; this.withCredentials = false; this.upload = new EventTarget();
        for (const n of ["readystatechange", "load", "error", "abort", "timeout", "loadend", "loadstart", "progress"]) this["on" + n] = null;
      }
      _fire(n) { const ev = new Event(n); this.dispatchEvent(ev); if (typeof this["on" + n] === "function") this["on" + n].call(this, ev); }
      _wire(x) {
        for (const n of ["readystatechange", "load", "error", "abort", "timeout", "loadend", "loadstart", "progress"]) x.addEventListener(n, () => this._fire(n));
        return x;
      }
      open(method, url, async = true, user, pass) {
        this._m = String(method).toUpperCase(); this._u = new URL(url, location.href).href;
        if (!elsewhere(this._u) || async === false) {
          this._x = this._wire(new NativeXHR());
          this._x.open(method, url, async, user, pass);
          return;
        }
        this._x = null; this._h = []; this._state = 1; this._fire("readystatechange");
      }
      setRequestHeader(k, v) { if (this._x) return this._x.setRequestHeader(k, v); this._h.push([k, String(v)]); }
      overrideMimeType(m) { if (this._x) this._x.overrideMimeType(m); }
      getResponseHeader(k) { if (this._x) return this._x.getResponseHeader(k); const f = this._rh.filter(([n]) => n.toLowerCase() === String(k).toLowerCase()); return f.length ? f.map(([, v]) => v).join(", ") : null; }
      getAllResponseHeaders() { if (this._x) return this._x.getAllResponseHeaders(); return this._rh.map(([k, v]) => k.toLowerCase() + ": " + v + "\r\n").join(""); }
      abort() { if (this._x) return this._x.abort(); if (this._state && this._state < 4) { this._aborted = true; this._state = 4; this._fire("readystatechange"); this._fire("abort"); this._fire("loadend"); } }
      async send(data) {
        if (this._x) {
          this._x.responseType = this.responseType; this._x.timeout = this.timeout; this._x.withCredentials = this.withCredentials;
          return this._x.send(data);
        }
        let body = null;
        if (data != null && this._m !== "GET" && this._m !== "HEAD") {
          const req = new Request(this._u, { method: this._m, body: data, headers: this._h });
          body = toB64(await req.arrayBuffer());
          if (!this._h.some(([k]) => k.toLowerCase() === "content-type") && req.headers.get("content-type")) this._h.push(["Content-Type", req.headers.get("content-type")]);
        }
        this._fire("loadstart");
        let timer = null, timedOut = false;
        if (this.timeout > 0) timer = setTimeout(() => { timedOut = true; }, this.timeout);
        let r = null;
        try { r = await viaQuicksilver(this._u, this._m, this._h, body); } catch (e) { r = null; }
        clearTimeout(timer);
        if (this._aborted) return;
        if (timedOut || !r) {
          this._state = 4; this._fire("readystatechange"); this._fire(timedOut ? "timeout" : "error"); this._fire("loadend");
          return;
        }
        this._status = r.status; this._statusText = r.statusText; this._rh = r.headers; this._url = r.url;
        this._bytes = fromB64(r.body);
        this._state = 2; this._fire("readystatechange");
        this._state = 3; this._fire("readystatechange");
        this._state = 4; this._fire("readystatechange"); this._fire("load"); this._fire("loadend");
      }
      _text() { return new TextDecoder().decode(this._bytes || new Uint8Array()); }
      get readyState() { return this._x ? this._x.readyState : this._state; }
      get status() { return this._x ? this._x.status : this._status; }
      get statusText() { return this._x ? this._x.statusText : this._statusText; }
      get responseURL() { return this._x ? this._x.responseURL : this._url; }
      get responseXML() { return this._x ? this._x.responseXML : this._state === 4 ? new DOMParser().parseFromString(this._text(), "text/xml") : null; }
      get responseText() { return this._x ? this._x.responseText : this._state === 4 ? this._text() : ""; }
      get response() {
        if (this._x) return this._x.response;
        if (this._state !== 4) return this.responseType === "" || this.responseType === "text" ? "" : null;
        const t = this.getResponseHeader("content-type") || "";
        switch (this.responseType) {
          case "json": try { return JSON.parse(this._text()); } catch (e) { return null; }
          case "arraybuffer": return this._bytes.buffer;
          case "blob": return new Blob([this._bytes], { type: t });
          case "document": return new DOMParser().parseFromString(this._text(), t.includes("xml") ? "text/xml" : "text/html");
          default: return this._text();
        }
      }
    };
    for (const [k, v] of Object.entries({ UNSENT: 0, OPENED: 1, HEADERS_RECEIVED: 2, LOADING: 3, DONE: 4 })) globalThis.XMLHttpRequest[k] = v;
  }

  if (C.os !== "win" && C.ctx !== "content") {
    /* WebKit counts every site as third-party to an extension page and withholds its cookies. Requests that ask for them go
       through Quicksilver, which adds them only for hosts the extension may access. */
    const nativeFetch = globalThis.fetch.bind(globalThis);
    const toB64 = buf => { const b = new Uint8Array(buf); let t = ""; for (let i = 0; i < b.length; i += 0x8000) t += String.fromCharCode.apply(null, b.subarray(i, i + 0x8000)); return btoa(t); };
    globalThis.fetch = async (input, init) => {
      const creds = (init && init.credentials) || (input instanceof Request ? input.credentials : "same-origin");
      const url = new URL(input instanceof Request ? input.url : String(input), location.href);
      if (creds !== "include" || !/^https?:$/.test(url.protocol)) return nativeFetch(input, init);
      const req = new Request(input instanceof Request ? input.clone() : input, init);
      if (req.redirect !== "follow") return nativeFetch(input, init);
      const body = req.method === "GET" || req.method === "HEAD" ? null : toB64(await req.arrayBuffer());
      const aborted = () => new DOMException("The operation was aborted.", "AbortError");
      if (req.signal.aborted) throw aborted();
      let r;
      try {
        r = await Promise.race([post("net.fetch", [req.url, req.method, [...req.headers], body]), new Promise((_, no) => req.signal.addEventListener("abort", () => no(aborted())))]);
      } catch (e) { if (e && e.name === "AbortError") throw e; throw new TypeError("Failed to fetch"); }
      if (r.denied) return nativeFetch(input, init);
      const skip = new Set(["content-encoding", "content-length", "transfer-encoding", "set-cookie"]);
      const res = new Response(req.method === "HEAD" || [101, 204, 205, 304].includes(r.status) ? null : Uint8Array.from(atob(r.body), c => c.charCodeAt(0)),
        { status: r.status, statusText: r.statusText, headers: r.headers.filter(([k]) => !skip.has(k.toLowerCase())) });
      Object.defineProperty(res, "url", { value: r.url });
      Object.defineProperty(res, "redirected", { value: r.url !== req.url });
      return res;
    };
  }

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
