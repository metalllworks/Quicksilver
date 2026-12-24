/* Quicksilver Settings — every control here is wired to the browser core. */
"use strict";

const $ = s => document.querySelector(s);
let P = {};   // browser prefs (core)
let S = null; // look & home settings
let timers = [];

const SECTIONS = [["appearance", "Appearance"], ["general", "General"], ["search", "Search"], ["privacy", "Privacy & security"],
  ["permissions", "Site permissions"], ["passwords", "Passwords"], ["bookmarks", "Bookmarks"], ["history", "History"], ["downloads", "Downloads"],
  ["performance", "Performance"], ["advanced", "Advanced"], ["about", "About"]];

const h = qsEl;
const page = (title, lede) => h(`<div class="page"><h1>${qsEscape(title)}</h1>${lede ? `<p class="lede">${lede}</p>` : ""}</div>`);
const group = title => h(`<section class="group">${title ? `<h2>${qsEscape(title)}</h2>` : ""}</section>`);
function item(title, desc, ctl) {
  const el = h(`<div class="item"><div class="txt"><div class="t">${qsEscape(title)}</div>${desc ? `<div class="d">${desc}</div>` : ""}</div><div class="ctl"></div></div>`);
  if (ctl) el.querySelector(".ctl").append(...[].concat(ctl));
  el.dataset.s = (title + " " + (desc || "")).toLowerCase();
  return el;
}
function button(label, fn, cls = "") {
  const b = h(`<button type="button" class="btn ${cls}">${qsEscape(label)}</button>`);
  b.addEventListener("click", async () => { b.disabled = true; try { await fn(b); } catch (e) { qsToast(e.message || String(e)); } b.disabled = false; });
  return b;
}
function sw(on, fn) { const i = h(`<input type="checkbox" class="switch">`); i.checked = !!on; i.addEventListener("change", () => fn(i.checked)); return i; }
function select(opts, value, fn) {
  const s = h(`<select class="field"></select>`);
  for (const [v, l] of opts) s.append(new Option(l, String(v)));
  s.value = String(value);
  s.addEventListener("change", () => fn(s.value));
  return s;
}
function seg(opts, value, fn) {
  const g = h(`<div class="seg" role="radiogroup"></div>`);
  for (const [v, l] of opts) {
    const b = h(`<button type="button" role="radio" aria-checked="${v === value}">${qsEscape(l)}</button>`);
    b.addEventListener("click", () => { g.querySelectorAll("button").forEach(x => x.setAttribute("aria-checked", "false")); b.setAttribute("aria-checked", "true"); fn(v); });
    g.append(b);
  }
  return g;
}
async function setPref(k, v) { P = await qs("prefs.set", { [k]: v }); qsToast("Saved", 900); }
const prefSwitch = (k, t, d, invert) => item(t, d, sw(invert ? !P[k] : P[k], c => setPref(k, invert ? !c : c)));
const prefSelect = (k, t, d, opts, num) => item(t, d, select(opts, P[k], v => setPref(k, num ? Number(v) : v)));
async function setLook(patch) { S = await QSStore.patchSettings(patch); qsApplyAccent(S.theme.accent); qsApplyMode(S.theme.mode); qsToast("Saved", 900); }
const size = n => n == null ? "—" : n < 1024 ? `${n} B` : n < 1048576 ? `${(n / 1024).toFixed(1)} KB` : n < 1073741824 ? `${(n / 1048576).toFixed(1)} MB` : `${(n / 1073741824).toFixed(2)} GB`;
const open = path => qs("tabs.create", { url: path });

const PAGES = {
  appearance() {
    const p = page("Appearance", "Colours apply to the browser window, the home screen and Quicksilver pages.");
    const g = group("Theme");
    g.append(item("Mode", "Websites that support dark/light follow this too.", seg([["dark", "Dark"], ["light", "Light"], ["system", "System"]], S.theme.mode, v => setLook({ theme: { mode: v } }))));
    const sws = h(`<div style="display:flex;gap:8px"></div>`);
    for (const a of QS_ACCENTS) {
      const b = h(`<button class="swatch" title="${a.name}" aria-label="${a.name}" style="background:${a.value}" aria-pressed="${a.value === S.theme.accent}"></button>`);
      b.addEventListener("click", async () => { await setLook({ theme: { accent: a.value } }); sws.querySelectorAll("button").forEach(x => x.setAttribute("aria-pressed", String(x === b))); });
      sws.append(b);
    }
    g.append(item("Accent", "Sage or forest green.", sws));
    g.append(item("Colour the browser window", "Off = use your desktop's GTK theme for toolbars and tabs.", sw(S.theme.applyToBrowser, c => setLook({ theme: { applyToBrowser: c } }))));
    p.append(g);
    const g2 = group("Home screen");
    g2.append(item("Wallpaper, clock, widgets and events", "Fern photo, your own image, a colour or gradient; dim and blur; weather; calendar feeds.",
      button("Open home customizer", () => open("quicksilver://app/home/index.html#customize"))));
    p.append(g2);
    const g3 = group("Pages");
    g3.append(prefSelect("font_size", "Default font size", "", [12, 14, 15, 16, 17, 18, 20, 22, 24].map(n => [n, n + (n === 16 ? " (default)" : "")]), true));
    g3.append(prefSelect("default_zoom", "Default zoom", "Ctrl+plus/minus changes zoom per site and is remembered.", [0.8, 0.9, 1, 1.1, 1.25, 1.5].map(z => [z, Math.round(z * 100) + "%"]), true));
    g3.append(prefSwitch("smooth_scroll", "Smooth scrolling"));
    p.append(g3);
    return p;
  },

  general() {
    const p = page("General");
    const g = group("Startup");
    g.append(prefSelect("startup", "When Quicksilver starts", "", [["restore", "Reopen your previous windows and tabs"], ["home", "Open the home screen"]]));
    const hp = h(`<input class="field" placeholder="Quicksilver home (leave empty)">`); hp.value = P.homepage;
    hp.addEventListener("change", () => setPref("homepage", hp.value.trim()));
    g.append(item("Home page", "What the Home button and new windows open.", hp));
    p.append(g);
    const g2 = group("Downloads");
    const dir = h(`<span style="font:12px var(--mono);color:var(--text-2)"></span>`); dir.textContent = P.download_dir || "Downloads folder";
    g2.append(item("Save files to", "", [dir, button("Change…", async () => { const d = await qs("dialog.folder"); if (d) { await setPref("download_dir", d); dir.textContent = d; } })]));
    g2.append(prefSwitch("ask_download", "Ask where to save each file"));
    p.append(g2);
    const g3 = group("Tabs");
    g3.append(item("Shortcuts", "Ctrl+T new tab · Ctrl+W close · Ctrl+Shift+T reopen closed · Ctrl+Tab next · Ctrl+1…9 jump · Ctrl+Shift+A search tabs · right-click a tab to pin, duplicate, group, mute or move it"));
    p.append(g3);
    const g4 = group("Default browser");
    g4.append(item("Make Quicksilver your default browser", "Run in a terminal: <code>quicksilver --make-default</code>",
      button("Copy command", async () => { await navigator.clipboard.writeText("quicksilver --make-default"); qsToast("Copied"); })));
    p.append(g4);
    return p;
  },

  async search() {
    const engines = await qs("search.get");
    const p = page("Search", "Type a web address to go there, anything else searches with your default engine.");
    const g = group("Search engine");
    g.append(prefSelect("engine", "Default search engine", "Address bar, home screen and right-click searches.", engines.map(e => [e.name, e.name])));
    g.append(prefSwitch("suggestions", "Search suggestions", "Sends what you type in the address bar to your search engine."));
    g.append(item("Home screen engine", "", select([["", "Same as default"], ...engines.map(e => [e.name, e.name])], S.home.searchEngine, v => setLook({ home: { searchEngine: v } }))));
    p.append(g);
    return p;
  },

  privacy() {
    const p = page("Privacy & security", "Each tab runs in its own sandboxed web process. Private windows keep nothing on disk.");
    const g = group("Tracking");
    g.append(prefSwitch("itp", "Intelligent Tracking Prevention", "WebKit's tracker classifier: limits cross-site cookies and storage for trackers."));
    g.append(prefSelect("cookies", "Cookies", "", [["no-third-party", "Block third-party cookies"], ["all", "Allow all cookies"], ["none", "Block all cookies"]]));
    g.append(prefSwitch("adblock", "Block ads and trackers", "Uses a built-in content blocker compiled into the engine."));
    g.append(prefSwitch("https_upgrade", "Upgrade to HTTPS", "Tries the secure version of every http:// address first."));
    p.append(g);
    const g2 = group("History");
    g2.append(prefSwitch("history_enabled", "Remember browsing history"));
    g2.append(prefSwitch("clear_on_exit", "Delete cookies and site data when Quicksilver quits"));
    g2.append(item("Private window", "Nothing from it is written to disk.", button("Open private window", () => qs("windows.create", { incognito: true }))));
    p.append(g2);
    const g3 = group("Clear browsing data");
    const range = select([[3600, "Last hour"], [86400, "Last 24 hours"], [604800, "Last 7 days"], [2419200, "Last 4 weeks"], [0, "All time"]], 3600, () => {});
    const checks = h(`<div class="checks"></div>`);
    for (const [k, l, on] of [["history", "Browsing history", 1], ["cookies", "Cookies", 1], ["cache", "Cached files", 1], ["localStorage", "Local storage", 0],
      ["indexedDB", "IndexedDB", 0], ["serviceWorkers", "Service workers", 0], ["downloads", "Download list", 0], ["permissions", "Site permissions", 0], ["other", "Other site data", 0]])
      checks.append(h(`<label><input type="checkbox" value="${k}" ${on ? "checked" : ""}>${l}</label>`));
    g3.append(item("Time range", "", range));
    g3.append(checks);
    g3.append(item("", "", button("Clear now", async () => {
      const types = [...checks.querySelectorAll("input:checked")].map(i => i.value);
      if (!types.length) return;
      await qs("data.clear", { types, range: Number(range.value) });
      qsToast("Cleared");
    }, "primary")));
    p.append(g3);
    const g4 = group("Cookies and site data");
    const list = h(`<div></div>`);
    g4.append(list);
    qs("data.sites").then(sites => {
      if (!sites.length) { list.append(h(`<div class="empty">No site data stored.</div>`)); return; }
      for (const s of sites) {
        const r = h(`<div class="row"><span></span><div class="main"><div class="t"></div><div class="u">${s.cookies ? "cookies · " : ""}${size(s.size)}</div></div><span class="side"></span></div>`);
        r.querySelector(".t").textContent = s.domain;
        r.querySelector(".side").append(button("Remove", async () => { await qs("data.removeSite", { domain: s.domain }); r.remove(); }, "small"));
        list.append(r);
      }
    });
    p.append(g4);
    return p;
  },

  async permissions() {
    const p = page("Site permissions", "Defaults for what websites may ask. Sites you've answered are listed below.");
    const g = group("Defaults");
    for (const [k, l] of [["perm_geolocation", "Location"], ["perm_notifications", "Notifications"], ["perm_camera", "Camera"], ["perm_microphone", "Microphone"]])
      g.append(prefSelect(k, l, "", [["ask", "Ask"], ["block", "Block"]]));
    g.append(prefSwitch("popups_block", "Block pop-up windows", "Pop-ups opened by a click still work."));
    g.append(prefSelect("autoplay", "Autoplay", "", [["allow", "Allow"], ["block", "Block until I interact"]]));
    p.append(g);
    const g2 = group("Per site");
    const rows = await qs("perms.list");
    if (!rows.length) g2.append(h(`<div class="empty">No site has asked yet.</div>`));
    for (const r of rows) {
      const el = h(`<div class="row"><span></span><div class="main"><div class="t"></div><div class="u">${qsEscape(r.type)} — ${r.allow ? "allowed" : "blocked"}</div></div><span class="side"></span></div>`);
      el.querySelector(".t").textContent = r.origin;
      el.querySelector(".side").append(button("Reset", async () => { await qs("perms.remove", { origin: r.origin, type: r.type }); el.remove(); }, "small"));
      g2.append(el);
    }
    p.append(g2);
    return p;
  },

  async passwords() {
    const p = page("Passwords", "Stored in your system keyring (Secret Service — GNOME Keyring / KWallet), encrypted with your login. Quicksilver offers to save on sign-in and to fill on login pages.");
    const g = group("");
    g.append(prefSwitch("save_passwords", "Offer to save passwords"));
    const list = await qs("passwords.list");
    if (!list.length) g.append(h(`<div class="empty">No saved passwords.</div>`));
    for (const x of list) {
      const el = h(`<div class="row"><span></span><div class="main"><div class="t"></div><div class="u"></div></div><span class="side"></span></div>`);
      el.querySelector(".t").textContent = x.origin; el.querySelector(".u").textContent = x.username || "(no username)";
      el.querySelector(".side").append(button("Delete", async () => { if (confirm(`Delete the saved password for ${x.username} on ${x.origin}?`)) { await qs("passwords.delete", x); el.remove(); } }, "small danger"));
      g.append(el);
    }
    p.append(g);
    return p;
  },

  async bookmarks() {
    const p = page("Bookmarks", "Bookmarks also appear as tiles on the home screen (folder “Quicksilver Home”). Ctrl+D bookmarks the current page.");
    const g = group("Import");
    g.append(item("Import from another browser", "Copies bookmarks (into an “Imported” folder) and browsing history. Your other browser isn't changed.",
      [button("From Firefox", async () => { const r = await qs("import", { from: "firefox" }); qsToast(`Imported ${r.bookmarks} bookmarks, ${r.history} history entries`); render("bookmarks"); }),
       button("From Chrome / Chromium / Brave", async () => { const r = await qs("import", { from: "chrome" }); qsToast(`Imported ${r.bookmarks} bookmarks, ${r.history} history entries`); render("bookmarks"); })]));
    p.append(g);
    const g2 = group("All bookmarks");
    const bar = h(`<div class="toolbar"><input class="field" type="search" placeholder="Search bookmarks"></div>`);
    const list = h(`<div></div>`);
    g2.append(bar, list); p.append(g2);
    const all = await qs("bm.all");
    const draw = () => {
      const q = bar.querySelector("input").value.toLowerCase();
      list.replaceChildren();
      const items = all.filter(b => (b.title + " " + b.url).toLowerCase().includes(q)).slice(0, 500);
      if (!items.length) return list.append(h(`<div class="empty">No bookmarks.</div>`));
      for (const b of items) {
        const r = h(`<div class="row"><span></span><a class="main" href="${qsEscape(b.url)}"><div class="t"></div><div class="u"></div></a><span class="side"></span></div>`);
        r.children[0].append(qsFaviconEl(b.url, b.title, 16));
        r.querySelector(".t").textContent = b.title || b.url; r.querySelector(".u").textContent = b.url;
        r.querySelector(".side").append(button("Rename", async () => { const t = prompt("Bookmark name", b.title); if (t != null) { await qs("bm.update", { id: String(b.id), title: t }); b.title = t; draw(); } }, "small"),
          button("Delete", async () => { await qs("bm.remove", { id: String(b.id) }); all.splice(all.indexOf(b), 1); r.remove(); }, "small danger"));
        list.append(r);
      }
    };
    bar.querySelector("input").addEventListener("input", draw);
    draw();
    return p;
  },

  async history() {
    const p = page("History");
    const g = group("");
    const bar = h(`<div class="toolbar"><input class="field" type="search" placeholder="Search history"></div>`);
    const q = bar.querySelector("input");
    const range = select([["3600", "Last hour"], ["86400", "Last 24 hours"], ["604800", "Last 7 days"], ["custom", "Custom range…"], ["all", "Everything"]], "3600", v => { from.hidden = to.hidden = v !== "custom"; });
    const from = h(`<input class="field" type="date" hidden style="max-width:150px">`), to = h(`<input class="field" type="date" hidden style="max-width:150px">`);
    bar.append(range, from, to, button("Delete range", async () => {
      const now = Date.now() / 1000;
      let start = 0, end = now + 1;
      if (range.value === "custom") { if (!from.value || !to.value) return qsToast("Pick both dates"); start = new Date(from.value + "T00:00").getTime() / 1000; end = new Date(to.value + "T23:59:59").getTime() / 1000; }
      else if (range.value !== "all") start = now - Number(range.value);
      if (!confirm(range.value === "all" ? "Delete all history?" : `Delete history from ${new Date(start * 1000).toLocaleString()} to ${new Date(end * 1000).toLocaleString()}?`)) return;
      await qs("history.delete", { start, end }); load();
    }, "danger"));
    g.append(bar);
    const list = h(`<div></div>`);
    g.append(list);
    p.append(g);
    async function load() {
      const items = await qs("history.search", { text: q.value.trim() });
      list.replaceChildren();
      if (!items.length) return list.append(h(`<div class="empty">${q.value ? "No matches." : "No history yet."}</div>`));
      let day = "";
      for (const it of items) {
        const d = new Date(it.t * 1000), label = d.toLocaleDateString(undefined, { weekday: "long", month: "long", day: "numeric" });
        if (label !== day) list.append(h(`<div class="day">${qsEscape(day = label)}</div>`));
        const r = h(`<div class="row"><span></span><a class="main" href="${qsEscape(it.url)}"><div class="t"></div><div class="u"></div></a><span class="side">${d.toLocaleTimeString([], { hour: "numeric", minute: "2-digit" })}</span></div>`);
        r.children[0].append(qsFaviconEl(it.url, it.title || it.url, 16));
        r.querySelector(".t").textContent = it.title || it.url; r.querySelector(".u").textContent = it.url;
        const del = h(`<button class="icon-btn" title="Remove" aria-label="Remove from history">${QSIcons.trash}</button>`);
        del.addEventListener("click", async () => { await qs("history.delete", { url: it.url }); r.remove(); });
        r.querySelector(".side").append(del);
        list.append(r);
      }
    }
    let t; q.addEventListener("input", () => { clearTimeout(t); t = setTimeout(load, 200); });
    await load();
    return p;
  },

  async downloads() {
    const p = page("Downloads", "Pause/resume isn't supported by the WebKit engine; failed downloads can be retried.");
    const g = group("");
    g.append(h(`<div class="toolbar"></div>`));
    g.firstChild.append(button("Clear list", async () => { await qs("downloads.action", { id: 0, action: "clear" }); render(); }));
    const list = h(`<div></div>`);
    g.append(list); p.append(g);
    async function render() {
      const items = await qs("downloads.list");
      list.replaceChildren();
      if (!items.length) return list.append(h(`<div class="empty">No downloads yet.</div>`));
      for (const d of items) {
        const name = (d.path || d.url).split("/").pop();
        const r = h(`<div class="row"><span>⤓</span><div class="main"><div class="t"></div><div class="u"></div>${d.state === "in_progress" ? `<div class="bar"><i style="width:${Math.round(d.progress * 100)}%"></i></div>` : ""}</div><span class="side"></span></div>`);
        r.querySelector(".t").textContent = name; r.querySelector(".u").textContent = `${d.status} · ${new URL(d.url).hostname}`;
        const acts = d.state === "in_progress" ? [["Cancel", "cancel"]] : d.state === "done" && d.exists ? [["Open", "open"], ["Show in folder", "reveal"]] : [["Retry", "retry"]];
        for (const [l, a] of [...acts, ["Remove", "remove"]]) r.querySelector(".side").append(button(l, async () => { await qs("downloads.action", { id: d.id, action: a }); render(); }, "small"));
        list.append(r);
      }
    }
    await render();
    timers.push(setInterval(render, 1000));
    return p;
  },

  performance() {
    const p = page("Performance");
    const g = group("Engine");
    g.append(prefSelect("hw_accel", "Hardware acceleration", "GPU compositing for pages, video and WebGL.", [["on-demand", "On"], ["never", "Off (troubleshooting)"]]));
    g.append(prefSelect("memory_mode", "Memory mode", "Lean: tabs share 3 web processes and caches stay small — about 1.4 GB for 10 busy tabs. Balanced: tabs spread over 6 processes. Maximum isolation: every tab in its own process (most RAM, best crash isolation). Takes effect after restarting Quicksilver.",
      [["lean", "Lean (default)"], ["balanced", "Balanced"], ["isolated", "Maximum isolation"]]));
    g.append(prefSelect("memory_saver", "Memory Saver", "Frees memory from tabs you haven't used for a while; they reload when you return. Pinned and audio-playing tabs are kept.",
      [[0, "Off"], [15, "After 15 minutes"], [30, "After 30 minutes"], [60, "After 1 hour"], [240, "After 4 hours"]], true));
    g.append(item("Process model", "One sandboxed web process per tab: a crash or hang in one site can't take down the others."));
    p.append(g);
    return p;
  },

  async advanced() {
    const info = await qs("engine.info");
    const p = page("Advanced");
    const g = group("Developer");
    g.append(prefSwitch("devtools", "Developer tools", "Web Inspector: F12 or right-click → Inspect Element."));
    g.append(prefSwitch("javascript", "JavaScript", "Turning this off breaks most modern sites."));
    g.append(prefSwitch("spellcheck", "Spell checking in text fields"));
    if ("assistant" in P) g.append(prefSwitch("assistant", "Mercury Assistant", "Summaries, questions about the page and writing tools, on Mercury only. Open it with Alt+Shift+A."));
    p.append(g);
    const g2 = group("Engine");
    const t = h(`<table class="kv"><tbody></tbody></table>`);
    for (const [k, v] of [["Rendering engine", `WebKit ${info.webkit} (WebKitGTK)`], ["Toolkit", `GTK ${info.gtk}`], ["Sandbox", info.sandbox ? "bubblewrap — on" : "off"],
      ["Process model", info.processModel], ["User agent", info.userAgent], ["Data folder", info.dataDir], ["Startup to first window", info.startupMs + " ms"]])
      t.tBodies[0].append(h(`<tr><td>${qsEscape(k)}</td><td>${qsEscape(String(v))}</td></tr>`));
    g2.append(t);
    p.append(g2);
    const g3 = group("Reset");
    g3.append(item("Reset Quicksilver settings", "Bookmarks, history, passwords and events are kept.", button("Reset…", async () => {
      if (!confirm("Reset all settings to defaults?")) return;
      await qs("prefs.reset"); await QSStore.resetSettings(); location.reload();
    }, "danger")));
    p.append(g3);
    return p;
  },

  async about() {
    const info = await qs("engine.info");
    const p = page("About Quicksilver");
    const g = group("");
    g.append(h(`<div class="item"><img src="../icons/quicksilver.svg" width="56" height="56" alt=""><div class="txt"><div class="t" style="font-size:18px;font-weight:600">Quicksilver ${qsEscape(info.version)}</div>
      <div class="d">An independent browser. Quicksilver's own code runs the window, tabs, address bar, navigation, history, bookmarks, downloads, passwords and settings;
      the WebKit ${qsEscape(info.webkit)} engine (WebKitGTK, LGPL) renders and runs web pages.</div></div></div>`));
    p.append(g);
    return p;
  },
};

async function render(id) {
  if (!PAGES[id]) id = "appearance";
  timers.forEach(clearInterval); timers = [];
  document.querySelectorAll("#sections a").forEach(a => a.setAttribute("aria-current", a.dataset.id === id ? "page" : "false"));
  try { $("#main").replaceChildren(await PAGES[id]()); }
  catch (e) { $("#main").replaceChildren(h(`<div class="page"><h1>Couldn't load this section</h1><p class="lede">${qsEscape(e.message || e)}</p></div>`)); }
  $("#main").scrollTop = 0;
  find();
  document.title = SECTIONS.find(s => s[0] === id)[1] + " — Settings";
}
function find() {
  const q = $("#find").value.trim().toLowerCase();
  document.querySelectorAll(".item[data-s]").forEach(el => el.classList.toggle("hide", !!q && !el.dataset.s.includes(q)));
}

(async () => {
  [P, S] = await Promise.all([qs("prefs.get"), QSStore.getSettings()]);
  qsApplyAccent(S.theme.accent); qsApplyMode(S.theme.mode);
  $("#ver").textContent = "Version " + (await qs("engine.info")).version;
  for (const [id, l] of SECTIONS) $("#sections").append(h(`<a href="#${id}" data-id="${id}">${qsEscape(l)}</a>`));
  addEventListener("hashchange", () => render(location.hash.slice(1)));
  $("#find").addEventListener("input", find);
  render(location.hash.slice(1));
})();
