/* Quicksilver Shell — settings schema, defaults and storage helpers.
 * Loaded by the background page and every Quicksilver page. Settings live in
 * the extension's storage.local (on disk, in the profile); bookmarks live in
 * the engine's real bookmark database (places.sqlite).
 */
"use strict";

const QS_VERSION = "1.0.0";

const QS_ACCENTS = [
  { name: "Sage", value: "#8fb39b" },
  { name: "Forest", value: "#3f7356" },
];

const QS_DEFAULTS = Object.freeze({
  theme: { mode: "dark", accent: "#8fb39b", applyToBrowser: true },
  wallpaper: {
    type: "fern",             // fern (built-in photo) | image | color | gradient
    color: "#0a1210",
    gradient: { from: "#0a1210", to: "#1d3a2e", angle: 160 },
    dim: 0,                 // 0..0.8 darkening overlay
    blur: 0,                  // px
  },
  clock: { format: "auto", seconds: false, showDate: true, ordinal: true },
  home: {
    showEvents: true, showBookmarks: true, showSearch: true, showTips: true,
    showWeather: false, searchEngine: "", suggestions: true,
  },
  weather: { mode: "auto", name: "", lat: null, lon: null, tz: null, units: "celsius" },
  calendar: { feeds: [] },        // [{id, name, url, color, lastSync, error}]
});

function qsClone(o) { return JSON.parse(JSON.stringify(o)); }

function qsMerge(base, over) {
  const out = qsClone(base);
  if (!over || typeof over !== "object") return out;
  for (const [k, v] of Object.entries(over)) {
    if (v && typeof v === "object" && !Array.isArray(v) && out[k] && typeof out[k] === "object" && !Array.isArray(out[k])) {
      out[k] = qsMerge(out[k], v);
    } else {
      out[k] = v;
    }
  }
  return out;
}

const QSStore = {
  async getSettings() {
    const { settings } = await browser.storage.local.get("settings");
    return qsMerge(QS_DEFAULTS, settings);
  },
  async patchSettings(patch) {
    const next = qsMerge(await this.getSettings(), patch);
    await browser.storage.local.set({ settings: next });
    return next;
  },
  async resetSettings() {
    await browser.storage.local.remove(["settings"]);
    return this.getSettings();
  },
  async getEvents() {
    const { events } = await browser.storage.local.get("events");
    return Array.isArray(events) ? events : [];
  },
  async setEvents(events) {
    await browser.storage.local.set({ events });
  },
  async getFeedEvents() {
    const { feedEvents } = await browser.storage.local.get("feedEvents");
    return feedEvents && typeof feedEvents === "object" ? feedEvents : {};
  },
  uid() {
    return crypto.randomUUID ? crypto.randomUUID() : Date.now() + Math.random().toString(16).slice(2);
  },
};

/* ---- Wallpaper image storage (IndexedDB holds large user images) -------- */
const QSWallpaperDB = {
  _db: null,
  open() {
    if (this._db) return Promise.resolve(this._db);
    return new Promise((resolve, reject) => {
      const req = indexedDB.open("qs-wallpapers", 1);
      req.onupgradeneeded = () => req.result.createObjectStore("images");
      req.onsuccess = () => { this._db = req.result; resolve(this._db); };
      req.onerror = () => reject(req.error);
    });
  },
  async _tx(mode, fn) {
    const db = await this.open();
    return new Promise((resolve, reject) => {
      const tx = db.transaction("images", mode);
      const r = fn(tx.objectStore("images"));
      tx.oncomplete = () => resolve(r && "result" in r ? r.result : undefined);
      tx.onerror = () => reject(tx.error);
    });
  },
  put(key, blob) { return this._tx("readwrite", s => { s.put(blob, key); }); },
  get(key) { return this._tx("readonly", s => s.get(key)); },
  delete(key) { return this._tx("readwrite", s => { s.delete(key); }); },
};

/* ---- Search suggestion endpoints for the home search box ---------------- */
const QS_SUGGEST = {
  "Google": q => `https://suggestqueries.google.com/complete/search?client=firefox&q=${encodeURIComponent(q)}`,
  "Bing": q => `https://api.bing.com/osjson.aspx?query=${encodeURIComponent(q)}`,
  "DuckDuckGo": q => `https://duckduckgo.com/ac/?q=${encodeURIComponent(q)}&type=list`,
  "Brave Search": q => `https://search.brave.com/api/suggest?q=${encodeURIComponent(q)}&rich=false`,
  "Ecosia": q => `https://ac.ecosia.org/autocomplete?q=${encodeURIComponent(q)}&type=list`,
};

function qsEscape(s) {
  return String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}

function qsHost(url) {
  try { return new URL(url).hostname.replace(/^www\./, ""); } catch (e) { return ""; }
}

/* Turn typed text into a navigable URL, or return null if it is a search. */
function qsToURL(input) {
  const s = String(input || "").trim();
  if (!s) return null;
  if (/^[a-z][a-z0-9+.-]*:\/\//i.test(s)) {
    try { return new URL(s).href; } catch (e) { return null; }
  }
  if (/\s/.test(s)) return null;
  if (/^(localhost|\d{1,3}(\.\d{1,3}){3}|\[[0-9a-f:]+\])(:\d+)?(\/.*)?$/i.test(s)) return "http://" + s;
  if (/^[\w-]+(\.[\w-]+)*\.[a-z][a-z0-9-]{1,62}(:\d+)?([/?#].*)?$/i.test(s)) {
    try { return new URL("https://" + s).href; } catch (e) { return null; }
  }
  return null;
}
