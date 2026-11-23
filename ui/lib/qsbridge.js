/* Quicksilver page bridge: gives quicksilver:// pages access to the browser
 * core (storage, bookmarks, tabs, search, network). The core only answers
 * messages from quicksilver://app/ pages; web pages get "Not allowed". */
"use strict";

const qs = (m, a = {}) => window.webkit.messageHandlers.qs.postMessage({ m, a });
const qsListeners = { storage: [], bookmarks: [], extensions: [], sync: [] };
window.qsEmit = (kind, args) => (qsListeners[kind] || []).forEach(fn => { try { fn(...args); } catch (e) { console.error(e); } });
const qsEvent = kind => ({ addListener: fn => qsListeners[kind].push(fn) });

async function qsSyncCalendars() {
  const S = await QSStore.getSettings();
  const feeds = S.calendar.feeds.map(f => ({ ...f }));
  const prev = await QSStore.getFeedEvents();
  const feedEvents = {};
  const from = new Date(); from.setHours(0, 0, 0, 0);
  const to = new Date(from); to.setDate(to.getDate() + 60);
  for (const f of feeds) {
    try {
      const text = await qs("net.text", { url: f.url });
      if (!/BEGIN:VCALENDAR/.test(text)) throw new Error("Not an iCalendar feed");
      feedEvents[f.id] = qsIcsOccurrences(qsIcsParse(text), from, to).slice(0, 500)
        .map(o => ({ title: o.title, start: o.start.toISOString(), allDay: o.allDay, location: o.location }));
      f.lastSync = Date.now(); f.error = "";
    } catch (e) {
      f.error = String(e.message || e);
      if (prev[f.id]) feedEvents[f.id] = prev[f.id];
    }
  }
  await browser.storage.local.set({ feedEvents });
  await QSStore.patchSettings({ calendar: { feeds } });
  return feeds;
}

window.browser = {
  storage: {
    local: { get: keys => qs("kv.get", { keys: keys ?? null }), set: items => qs("kv.set", { items }), remove: keys => qs("kv.remove", { keys }) },
    onChanged: qsEvent("storage"),
  },
  bookmarks: {
    getChildren: id => qs("bm.children", { id }), get: id => qs("bm.get", { id }), getSubTree: id => qs("bm.subtree", { id }),
    create: o => qs("bm.create", o), update: (id, c) => qs("bm.update", { id, ...c }), move: (id, d) => qs("bm.move", { id, ...d }),
    remove: id => qs("bm.remove", { id }), removeTree: id => qs("bm.remove", { id }),
    search: q => qs("bm.search", typeof q === "string" ? { query: q } : q),
    onCreated: qsEvent("bookmarks"), onRemoved: qsEvent("bookmarks"), onChanged: qsEvent("bookmarks"), onMoved: qsEvent("bookmarks"),
  },
  extensions: { onChanged: qsEvent("extensions") },
  sync: { onChanged: qsEvent("sync") },
  runtime: {
    id: "quicksilver",
    getURL: path => "quicksilver://app/" + path,
    sendMessage: msg => (msg && msg.type === "syncCalendars" ? qsSyncCalendars() : qs("msg", msg)),
  },
  tabs: { getCurrent: () => qs("tabs.current"), update: (id, o) => qs("tabs.update", { id, ...o }), create: o => qs("tabs.create", o) },
  windows: { create: o => qs("windows.create", o) },
  search: { get: () => qs("search.get"), search: o => qs("search.search", o) },
};

// Calendar feeds refresh every 30 minutes while a home screen is open.
if (location.pathname.startsWith("/home/")) {
  const tick = async () => {
    try {
      const S = await QSStore.getSettings();
      const stale = S.calendar.feeds.some(f => Date.now() - (f.lastSync || 0) > 30 * 60e3);
      if (stale) await qsSyncCalendars();
    } catch (e) { console.error(e); }
  };
  setTimeout(tick, 2000);
  setInterval(tick, 30 * 60e3);
}
