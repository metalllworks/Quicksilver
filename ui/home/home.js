/* Quicksilver home screen (new tab + home page). */
"use strict";

const $ = s => document.querySelector(s);
let S = null;                 // current settings
let homeFolderId = null;      // "Quicksilver Home" bookmark folder
let folderStack = [];         // [{id, title}] while browsing into folders
let engines = [];             // browser.search.get()

/* ================= boot ================= */
(async function boot() {
  S = await QSStore.getSettings();
  applyLook();
  renderClock();
  scheduleClock();
  fillIcons();
  await Promise.all([renderEvents(), initSearch(), renderTiles().catch(console.error)]);
  renderTip();
  renderWeather();
  wire();
  if (location.hash === "#customize") openDrawer();
})();

function fillIcons() {
  $("#add-event").innerHTML = QSIcons.plus;
  $("#close-drawer").innerHTML = QSIcons.close;
  $("#open-directory .i").innerHTML = QSIcons.compass;
  $("#open-quick .i").innerHTML = QSIcons.gear;
}

/* ================= look: accent, mode, wallpaper ================= */
let wallpaperURL = null;
async function applyLook() {
  qsApplyAccent(S.theme.accent);
  qsApplyMode(S.theme.mode);
  document.body.classList.toggle("no-search", !S.home.showSearch);
  $("#upcoming").hidden = !S.home.showEvents;
  $("#tiles-wrap").hidden = !S.home.showBookmarks;
  $("#search").hidden = !S.home.showSearch;
  $("#tip").hidden = !S.home.showTips;
  document.documentElement.style.setProperty("--dim", S.wallpaper.dim);
  await applyWallpaper();
}

async function applyWallpaper() {
  const wp = S.wallpaper, el = $("#wallpaper");
  el.style.filter = wp.blur ? `blur(${wp.blur}px)` : "";
  el.style.inset = wp.blur ? `-${wp.blur * 2}px` : "0";
  let bg = 'url("fern.jpg")', base = "#05090a";
  if (wp.type === "color") { base = wp.color; bg = "none"; }
  else if (wp.type === "gradient") { base = wp.gradient.from; bg = `linear-gradient(${wp.gradient.angle}deg, ${wp.gradient.from}, ${wp.gradient.to})`; }
  else if (wp.type === "image") {
    const rec = await QSWallpaperDB.get("custom").catch(() => null);
    if (rec?.blob) { setURL(URL.createObjectURL(rec.blob)); bg = `url("${wallpaperURL}")`; }
  }
  document.body.style.setProperty("--wp-base", base);
  el.style.backgroundImage = bg;
  requestAnimationFrame(() => el.classList.add("ready"));
}
function setURL(u) { if (wallpaperURL) URL.revokeObjectURL(wallpaperURL); wallpaperURL = u; }

/* ================= clock ================= */
function hour12() {
  if (S.clock.format === "12") return true;
  if (S.clock.format === "24") return false;
  return new Intl.DateTimeFormat(undefined, { hour: "numeric" }).resolvedOptions().hour12 ?? false;
}
function ordinal(n) {
  const s = ["th", "st", "nd", "rd"], v = n % 100;
  return s[(v - 20) % 10] || s[v] || s[0];
}
function renderClock() {
  const now = new Date();
  const h12 = hour12();
  let h = now.getHours();
  const ampm = h >= 12 ? "PM" : "AM";
  if (h12) h = h % 12 || 12;
  const hh = h12 ? String(h) : String(h).padStart(2, "0");
  const mm = String(now.getMinutes()).padStart(2, "0");
  let html = `${hh}:${mm}`;
  if (S.clock.seconds) html += `<span class="sec">${String(now.getSeconds()).padStart(2, "0")}</span>`;
  if (h12) html += `<span class="ampm">${ampm}</span>`;
  $("#time").innerHTML = html;
  $("#time").setAttribute("aria-label", now.toLocaleTimeString());
  const dEl = $("#date");
  dEl.hidden = !S.clock.showDate;
  if (S.clock.showDate) {
    const lang = /^[a-z]{2}/i.test(navigator.language) ? navigator.language : "en-US";   // a system with no language set says "C"
    if (lang.startsWith("en") && S.clock.ordinal) {
      const wd = now.toLocaleDateString(lang, { weekday: "long" });
      const mo = now.toLocaleDateString(lang, { month: "long" });
      dEl.innerHTML = `${wd}, ${mo} ${now.getDate()}<sup>${ordinal(now.getDate())}</sup>, ${now.getFullYear()}`;
    } else {
      dEl.textContent = now.toLocaleDateString(lang, { weekday: "long", year: "numeric", month: "long", day: "numeric" });
    }
  }
  if (now.getHours() === 0 && now.getMinutes() === 0 && now.getSeconds() < 2) renderEvents();
}
let clockTimer = null;
function scheduleClock() {
  clearTimeout(clockTimer);
  const step = S.clock.seconds ? 1000 : 60000;
  const delay = step - (Date.now() % step) + 15;
  clockTimer = setTimeout(() => { renderClock(); scheduleClock(); }, delay);
}
document.addEventListener("visibilitychange", () => { if (!document.hidden) { renderClock(); scheduleClock(); renderEvents(); renderWeather(); } });

/* ================= upcoming events ================= */
function dayStart(d) { const x = new Date(d); x.setHours(0, 0, 0, 0); return x; }

function expandLocal(ev, from, to) {
  const out = [];
  const [y, m, d] = ev.date.split("-").map(Number);
  const [hh, mi] = ev.time ? ev.time.split(":").map(Number) : [0, 0];
  const base = new Date(y, m - 1, d, hh, mi);
  const push = dt => { if (dt >= from && dt < to) out.push({ title: ev.title, start: dt, allDay: !ev.time, id: ev.id, local: true }); };
  if (!ev.repeat || ev.repeat === "none") { push(base); return out; }
  for (let i = 0; i < 400; i++) {
    const dt = new Date(base);
    if (ev.repeat === "weekly") dt.setDate(base.getDate() + 7 * i);
    else if (ev.repeat === "monthly") { dt.setMonth(base.getMonth() + i); if (dt.getDate() !== base.getDate()) continue; }
    else if (ev.repeat === "yearly") { dt.setFullYear(base.getFullYear() + i); if (dt.getDate() !== base.getDate()) continue; }
    if (dt >= to) break;
    push(dt);
  }
  return out;
}

async function upcomingOccurrences(days = 7) {
  const from = dayStart(new Date());
  const to = new Date(from); to.setDate(from.getDate() + days);
  const local = (await QSStore.getEvents()).flatMap(e => expandLocal(e, from, to));
  const feeds = await QSStore.getFeedEvents();
  const colors = Object.fromEntries(S.calendar.feeds.map(f => [f.id, f.color]));
  const remote = Object.entries(feeds).flatMap(([fid, list]) => (list || [])
    .map(o => ({ ...o, start: new Date(o.start), feed: fid, color: colors[fid] }))
    .filter(o => o.start >= from && o.start < to && colors[fid] !== undefined));
  return [...local, ...remote].sort((a, b) => a.start - b.start);
}

function dayLabel(dt) {
  const today = dayStart(new Date());
  const diff = Math.round((dayStart(dt) - today) / 86400000);
  if (diff === 0) return "Today";
  if (diff === 1) return "Tomorrow";
  return dt.toLocaleDateString(undefined, { weekday: "long" });
}

async function renderEvents() {
  if (!S.home.showEvents) return;
  const list = $("#event-list");
  const occ = await upcomingOccurrences(7);
  list.replaceChildren();
  if (!occ.length) {
    const li = qsEl(`<li><span class="empty">Nothing scheduled this week. <a id="empty-add" tabindex="0">Add an event</a></span></li>`);
    li.querySelector("a").addEventListener("click", () => openEventDialog());
    list.append(li);
    return;
  }
  for (const o of occ.slice(0, 12)) {
    const when = o.allDay ? "" : o.start.toLocaleTimeString(undefined, { hour: "numeric", minute: "2-digit", hour12: hour12() });
    const li = qsEl(`<li><span class="day">${qsEscape(dayLabel(o.start))}:</span><span class="what" title="${qsEscape(o.title)}">${qsEscape(o.title)}</span><span class="when">${qsEscape(when)}</span></li>`);
    if (o.feed) li.prepend(qsEl(`<span class="src" style="background:${qsEscape(o.color || "#888")}" title="From calendar subscription"></span>`));
    if (o.local) {
      li.classList.add("editable");
      li.tabIndex = 0;
      li.title = "Edit event";
      li.addEventListener("click", async () => openEventDialog((await QSStore.getEvents()).find(e => e.id === o.id)));
    }
    list.append(li);
  }
}

function openEventDialog(ev) {
  const dlg = $("#ev-dialog");
  $("#ev-title-h").textContent = ev ? "Edit event" : "New event";
  $("#ev-title").value = ev?.title || "";
  const today = new Date();
  $("#ev-date").value = ev?.date || `${today.getFullYear()}-${String(today.getMonth() + 1).padStart(2, "0")}-${String(today.getDate()).padStart(2, "0")}`;
  $("#ev-time").value = ev?.time || "";
  $("#ev-repeat").value = ev?.repeat || "none";
  $("#ev-delete").hidden = !ev;
  dlg.dataset.id = ev?.id || "";
  dlg.showModal();
  $("#ev-title").focus();
}
async function saveEvent() {
  const dlg = $("#ev-dialog");
  const events = await QSStore.getEvents();
  const data = { title: $("#ev-title").value.trim(), date: $("#ev-date").value, time: $("#ev-time").value, repeat: $("#ev-repeat").value };
  if (!data.title || !data.date) return;
  const id = dlg.dataset.id;
  if (id) Object.assign(events.find(e => e.id === id) || {}, data);
  else events.push({ id: QSStore.uid(), ...data });
  await QSStore.setEvents(events);
}
async function deleteEvent(id) {
  await QSStore.setEvents((await QSStore.getEvents()).filter(e => e.id !== id));
}

/* ================= bookmarks (real engine bookmarks) ================= */
function currentFolder() { return folderStack.length ? folderStack[folderStack.length - 1].id : homeFolderId; }

async function renderTiles() {
  if (!S.home.showBookmarks) return;
  homeFolderId = homeFolderId || await browser.runtime.sendMessage({ type: "homeFolder" });
  let children;
  try { children = await browser.bookmarks.getChildren(currentFolder()); }
  catch (e) { folderStack = []; children = await browser.bookmarks.getChildren(homeFolderId); }
  const tiles = $("#tiles");
  tiles.replaceChildren();
  // breadcrumbs
  const crumbs = $("#crumbs");
  crumbs.hidden = !folderStack.length;
  crumbs.replaceChildren();
  if (folderStack.length) {
    const back = qsEl(`<button type="button">${QSIcons.back}<span>Home</span></button>`);
    back.addEventListener("click", () => { folderStack.pop(); renderTiles(); });
    crumbs.append(back, qsEl(`<span>${qsEscape(folderStack.map(f => f.title).join(" / "))}</span>`));
  }
  for (const node of children) {
    if (node.type === "separator") continue;
    tiles.append(node.type === "folder" ? await folderTile(node) : bookmarkTile(node));
  }
  const add = qsEl(`<button class="tile add" type="button" role="listitem"><span class="ico">${QSIcons.plus}</span><span class="name">New bookmark</span></button>`);
  add.addEventListener("click", () => openBookmarkDialog(null));
  tiles.append(add);
}

function bookmarkTile(node) {
  const a = qsEl(`<a class="tile" role="listitem" draggable="true"><span class="ico"></span><span class="name"></span><button class="more" type="button" aria-label="Bookmark options" tabindex="-1">⋯</button></a>`);
  a.href = node.url;
  a.title = `${node.title}\n${node.url}`;
  a.dataset.id = node.id;
  a.querySelector(".name").textContent = node.title || qsHost(node.url);
  a.querySelector(".ico").append(qsFaviconEl(node.url, node.title, 28));
  a.addEventListener("contextmenu", e => { e.preventDefault(); tileMenu(e.clientX, e.clientY, node); });
  a.querySelector(".more").addEventListener("click", e => { e.preventDefault(); e.stopPropagation(); const r = e.currentTarget.getBoundingClientRect(); tileMenu(r.left, r.bottom + 4, node); });
  dnd(a, node);
  return a;
}

async function folderTile(node) {
  const kids = await browser.bookmarks.getChildren(node.id);
  const b = qsEl(`<button class="tile folder" type="button" role="listitem" draggable="true"><span class="count">${kids.length}</span><span class="ico">${QSIcons.folder}</span><span class="name"></span><span class="more" role="button" aria-label="Folder options">⋯</span></button>`);
  b.querySelector(".name").textContent = node.title || "Folder";
  b.dataset.id = node.id;
  b.addEventListener("click", e => {
    if (e.target.closest(".more")) { const r = e.target.getBoundingClientRect(); tileMenu(r.left, r.bottom + 4, node); return; }
    folderStack.push({ id: node.id, title: node.title }); renderTiles();
  });
  b.addEventListener("contextmenu", e => { e.preventDefault(); tileMenu(e.clientX, e.clientY, node); });
  dnd(b, node, true);
  return b;
}

/* drag & drop: reorder, or drop onto a folder to move it inside */
let dragId = null;
function dnd(el, node, isFolder = false) {
  el.addEventListener("dragstart", e => {
    dragId = node.id; el.classList.add("dragging");
    e.dataTransfer.effectAllowed = "move";
    e.dataTransfer.setData("text/plain", node.url || node.title);
    if (node.url) e.dataTransfer.setData("text/uri-list", node.url);
  });
  el.addEventListener("dragend", () => { dragId = null; el.classList.remove("dragging"); clearDrop(); });
  el.addEventListener("dragover", e => {
    if (!dragId || dragId === node.id) return;
    e.preventDefault();
    clearDrop();
    const r = el.getBoundingClientRect();
    const inner = isFolder && e.clientX > r.left + r.width * 0.25 && e.clientX < r.right - r.width * 0.25;
    el.classList.add(inner ? "drop-into" : "drop-before");
  });
  el.addEventListener("dragleave", () => el.classList.remove("drop-into", "drop-before"));
  el.addEventListener("drop", async e => {
    e.preventDefault();
    const into = el.classList.contains("drop-into");
    clearDrop();
    if (!dragId || dragId === node.id) return;
    try {
      if (into) await browser.bookmarks.move(dragId, { parentId: node.id });
      else {
        const [target] = await browser.bookmarks.get(node.id);
        const [src] = await browser.bookmarks.get(dragId);
        let index = target.index;
        if (src.parentId === target.parentId && src.index < target.index) index -= 1;
        await browser.bookmarks.move(dragId, { parentId: target.parentId, index });
      }
    } catch (err) { qsToast("Couldn't move bookmark: " + err.message); }
    renderTiles();
  });
}
function clearDrop() { document.querySelectorAll(".drop-into,.drop-before").forEach(x => x.classList.remove("drop-into", "drop-before")); }

/* context menu */
function tileMenu(x, y, node) {
  const m = $("#ctx");
  const items = node.type === "folder"
    ? [["Open folder", QSIcons.folder, () => { folderStack.push({ id: node.id, title: node.title }); renderTiles(); }],
       ["Open all in new tabs", QSIcons.open, async () => { for (const c of await browser.bookmarks.getChildren(node.id)) if (c.url) browser.tabs.create({ url: c.url, active: false }); }],
       ["Rename", QSIcons.edit, () => openBookmarkDialog(node)], "-",
       ["Delete folder", QSIcons.trash, () => removeNode(node), "danger"]]
    : [["Open in new tab", QSIcons.open, () => browser.tabs.create({ url: node.url, active: false })],
       ["Open in new window", QSIcons.open, () => browser.windows.create({ url: node.url })],
       ["Open in private window", QSIcons.open, () => browser.windows.create({ url: node.url, incognito: true }).catch(e => qsToast(e.message))],
       ["Edit", QSIcons.edit, () => openBookmarkDialog(node)], "-",
       ["Delete", QSIcons.trash, () => removeNode(node), "danger"]];
  m.replaceChildren(...items.map(it => {
    if (it === "-") return qsEl('<li class="sep" role="separator"></li>');
    const li = qsEl(`<li role="none"><button role="menuitem" class="${it[3] || ""}">${it[1]}<span>${qsEscape(it[0])}</span></button></li>`);
    li.querySelector("button").addEventListener("click", () => { closeMenu(); it[2](); });
    return li;
  }));
  m.hidden = false;
  const r = m.getBoundingClientRect();
  m.style.left = Math.min(x, innerWidth - r.width - 8) + "px";
  m.style.top = Math.min(y, innerHeight - r.height - 8) + "px";
  m.querySelector("button")?.focus();
}
function closeMenu() { $("#ctx").hidden = true; }

async function removeNode(node) {
  if (node.type === "folder") {
    const kids = await browser.bookmarks.getChildren(node.id);
    if (kids.length && !confirm(`Delete the folder "${node.title}" and its ${kids.length} item(s)?`)) return;
    await browser.bookmarks.removeTree(node.id);
  } else {
    await browser.bookmarks.remove(node.id);
  }
  qsToast(`Deleted "${node.title}"`);
  renderTiles();
}

/* folders available for the "Folder" picker (home folder subtree) */
async function folderOptions() {
  const [tree] = await browser.bookmarks.getSubTree(homeFolderId);
  const out = [];
  (function walk(n, depth) {
    if (n.type !== "folder") return;
    out.push({ id: n.id, title: depth === 0 ? "Home" : n.title, depth });
    (n.children || []).forEach(c => walk(c, depth + 1));
  })(tree, 0);
  return out;
}

let bmKind = "bookmark";
async function openBookmarkDialog(node) {
  const dlg = $("#bm-dialog");
  dlg.dataset.id = node?.id || "";
  bmKind = node ? (node.type === "folder" ? "folder" : "bookmark") : "bookmark";
  $("#bm-kind").hidden = !!node;
  setBmKind(bmKind);
  $("#bm-title").textContent = node ? (node.type === "folder" ? "Rename folder" : "Edit bookmark") : "New bookmark";
  $("#bm-name").value = node?.title || "";
  $("#bm-url").value = node?.url || "";
  $("#bm-delete").hidden = !node;
  $("#bm-error").hidden = true;
  const sel = $("#bm-folder");
  const opts = await folderOptions();
  sel.replaceChildren(...opts.filter(o => o.id !== node?.id).map(o => {
    const op = document.createElement("option");
    op.value = o.id; op.textContent = "  ".repeat(o.depth) + o.title;
    return op;
  }));
  sel.value = node?.parentId || currentFolder();
  dlg.showModal();
  (node || bmKind === "folder" ? $("#bm-name") : $("#bm-url")).focus();
}
function setBmKind(k) {
  bmKind = k;
  $("#bm-url-row").hidden = k === "folder";
  $("#bm-kind").querySelectorAll("button").forEach(b => b.setAttribute("aria-pressed", String(b.dataset.v === k)));
  if (!$("#bm-dialog").dataset.id) $("#bm-title").textContent = k === "folder" ? "New folder" : "New bookmark";
}

async function saveBookmark() {
  const id = $("#bm-dialog").dataset.id;
  let title = $("#bm-name").value.trim();
  const parentId = $("#bm-folder").value;
  const err = msg => { $("#bm-error").textContent = msg; $("#bm-error").hidden = false; return false; };
  if (bmKind === "folder") {
    if (!title) return err("Give the folder a name.");
    if (id) { await browser.bookmarks.update(id, { title }); const [n] = await browser.bookmarks.get(id); if (n.parentId !== parentId) await browser.bookmarks.move(id, { parentId }); }
    else await browser.bookmarks.create({ parentId, title });
    return true;
  }
  const raw = $("#bm-url").value.trim();
  const url = qsToURL(raw);
  if (!url || !/^(https?|ftp|file):/.test(url)) return err("Enter a valid web address, like example.com or https://example.com/page.");
  if (!title) title = qsHost(url);
  if (id) {
    await browser.bookmarks.update(id, { title, url });
    const [n] = await browser.bookmarks.get(id);
    if (n.parentId !== parentId) await browser.bookmarks.move(id, { parentId });
  } else {
    await browser.bookmarks.create({ parentId, title, url });
  }
  browser.runtime.sendMessage({ type: "favicon", url }).catch(() => {});
  return true;
}

/* ================= search ================= */
let homeEngine = null;
async function initSearch() {
  engines = await browser.search.get();
  const def = engines.find(e => e.isDefault) || engines[0];
  homeEngine = engines.find(e => e.name === S.home.searchEngine) || def;
  $("#q").placeholder = `Search ${homeEngine?.name || "the web"} or type a URL`;
  const icon = $("#search-engine-icon");
  icon.replaceChildren();
  if (homeEngine?.favIconUrl) {
    const img = new Image(); img.className = "favicon"; img.src = homeEngine.favIconUrl; img.alt = "";
    img.onerror = () => { icon.innerHTML = QSIcons.search; };
    icon.append(img);
  } else icon.innerHTML = QSIcons.search;
}

async function go(text, newTab = false) {
  const t = text.trim();
  if (!t) return;
  const url = qsToURL(t);
  const tab = await browser.tabs.getCurrent();
  if (url) {
    if (newTab) await browser.tabs.create({ url });
    else await browser.tabs.update(tab.id, { url });
    return;
  }
  if (newTab) {
    const nt = await browser.tabs.create({ url: "about:blank" });
    await browser.search.search({ query: t, engine: homeEngine?.name, tabId: nt.id });
  } else {
    await browser.search.search({ query: t, engine: homeEngine?.name, tabId: tab.id });
  }
}

let sugIndex = -1, sugSeq = 0;
async function updateSuggestions() {
  const q = $("#q").value;
  const ul = $("#suggestions");
  const seq = ++sugSeq;
  if (!S.home.suggestions || !q.trim() || qsToURL(q)) { ul.hidden = true; return; }
  const items = await browser.runtime.sendMessage({ type: "suggest", engine: homeEngine?.name, query: q });
  if (seq !== sugSeq) return;
  sugIndex = -1;
  ul.replaceChildren(...items.filter(s => s.toLowerCase() !== q.toLowerCase()).slice(0, 7).map((s, i) => {
    const li = qsEl(`<li role="option" id="sug-${i}">${QSIcons.search}<span></span></li>`);
    li.querySelector("span").textContent = s;
    li.addEventListener("mousedown", e => { e.preventDefault(); go(s, e.button === 1 || e.ctrlKey); });
    return li;
  }));
  ul.hidden = !ul.children.length;
}
function moveSuggestion(delta) {
  const items = [...$("#suggestions").children];
  if (!items.length || $("#suggestions").hidden) return false;
  sugIndex = (sugIndex + delta + items.length + 1) % (items.length + 1) - 0;
  if (sugIndex === items.length) sugIndex = -1;
  items.forEach((li, i) => li.setAttribute("aria-selected", String(i === sugIndex)));
  if (sugIndex >= 0) { $("#q").value = items[sugIndex].textContent; $("#q").setAttribute("aria-activedescendant", items[sugIndex].id); }
  return true;
}

/* ================= weather (Mercury's shared weather: MET Norway) ================= */
let wxAbout = null;   // the addresses to credit, or null where there is no weather service
let wxTurn = 0;

function skyIcon(k) {
  const back = k.cloud, out = [];
  if (k.light && k.day) {
    const [x, y, r] = back ? [8.5, 7.5, 2.8] : [12, 12, 4.2];
    const rays = [...Array(8)].map((_, i) => { const a = i * Math.PI / 4, c = Math.cos(a), s = Math.sin(a); return `M${(x + c * (r + 1.7)).toFixed(1)} ${(y + s * (r + 1.7)).toFixed(1)}l${(c * 1.7).toFixed(1)} ${(s * 1.7).toFixed(1)}`; });
    out.push(`<circle cx="${x}" cy="${y}" r="${r}"/><path d="${(back ? rays.filter((_, i) => i > 2) : rays).join("")}"/>`);
  } else if (k.light) out.push(back ? '<path d="M10.6 9A4.2 4.2 0 0 1 7 3a4.2 4.2 0 1 0 3.6 6z"/>' : '<path d="M19 14.2A7.5 7.5 0 0 1 9.8 5a7.5 7.5 0 1 0 9.2 9.2z"/>');
  if (k.cloud) {
    const d = "M8 17a3.4 3.4 0 0 1-.3-6.8 4.8 4.8 0 0 1 9.2-.9A3.9 3.9 0 0 1 17 17z";
    if (out.length) out.splice(0, out.length, `<mask id="wx-behind"><path d="M0 0h24v24H0z" fill="#fff" stroke="none"/><path d="${d}" fill="#000" stroke="#000" stroke-width="3"/></mask><g mask="url(#wx-behind)">${out.join("")}</g>`);
    out.push(`<path d="${d}" fill="rgba(233,238,243,.16)"/>`);
  }
  const drop = x => `<path d="M${x} 19l-.9 2.6"/>`, flake = x => `<circle cx="${x}" cy="20.4" r=".7" fill="currentColor"/>`;
  if (k.falls === "fog") out.push('<path d="M6 19.8h12M8 22.2h8"/>');
  else if (k.falls) out.push([8.5, 12, 15.5].map((x, i) => k.thunder && i === 1 ? "" : k.falls === "snow" || k.falls === "sleet" && i !== 1 ? flake(x) : drop(x)).join(""));
  if (k.thunder) out.push('<path d="m12.6 17.6-1.8 2.8h2.6l-1.8 2.8"/>');
  return `<svg viewBox="0 0 24 24" width="34" height="34" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round">${out.join("")}</svg>`;
}
async function locate() {
  if (S.weather.lat != null && S.weather.lon != null) return S.weather;
  const pos = await new Promise((res, rej) => navigator.geolocation.getCurrentPosition(res, rej, { timeout: 10000, maximumAge: 3600e3 }))
    .catch(() => { throw new Error("Your location isn't available. Set a city in Customize."); });
  return { lat: +pos.coords.latitude.toFixed(2), lon: +pos.coords.longitude.toFixed(2), name: "" };
}
async function renderWeather(again = false) {
  const box = $("#weather"), turn = ++wxTurn;
  wxAbout = await qs("weather.about").catch(() => null);
  $("#weather-row").hidden = !wxAbout;
  box.hidden = !wxAbout || !S.home.showWeather;
  if (box.hidden) { $("#weather-opts").hidden = true; return; }
  const credit = `<span class="by"><a href="${wxAbout.source}">Data from MET Norway</a> · <a href="${wxAbout.license}">CC BY 4.0</a></span>`;
  try {
    const loc = await locate(), fahrenheit = S.weather.units === "fahrenheit";
    const w = await qs("weather.get", { lat: loc.lat, lon: loc.lon, tz: loc.tz || null, fahrenheit, again });
    if (!w || turn !== wxTurn) return;
    const deg = v => v == null ? "–" : `${v}°`, old = Date.now() / 1000 - w.at > 3 * 3600;
    const words = w.sky ? w.sky.words : "", span = `<span class="range">${w.whole ? "" : "Rest of today: "}H ${deg(w.high)} L ${deg(w.low)}</span>`;
    box.innerHTML = `${w.sky ? `<span class="wx" aria-hidden="true">${skyIcon(w.sky)}</span>` : ""}<span class="temp">${deg(w.temp)}${fahrenheit ? "F" : "C"}</span>
      <span class="meta"><b>${qsEscape(loc.name || words || "Weather")}</b><br>${loc.name && words ? qsEscape(words) + "<br>" : ""}${span}<br>${credit}</span>`;
    box.title = [w.feels == null ? "" : `Feels like ${deg(w.feels)}${fahrenheit ? "F" : "C"}`, old ? `From ${new Date(w.at * 1000).toLocaleString([], { weekday: "short", hour: "numeric", minute: "2-digit" })}` : ""].filter(Boolean).join(" · ");
  } catch (e) {
    if (turn !== wxTurn) return;
    box.innerHTML = `<span class="meta">${qsEscape(e.message || String(e))}<br>${credit}</span>`; box.title = "";
  }
}
setInterval(() => { if (!document.hidden && S) renderWeather(); }, 30 * 60e3);   // the service answers from disk until there is something newer

async function pickCity(c) {
  await patch({ weather: { name: c.name, lat: c.lat, lon: c.lon, tz: c.tz } });
  $("#weather-found").replaceChildren();
  qsToast(`Weather location: ${c.label}`);
  renderWeather(true); syncDrawer();
}
async function findCity() {
  const text = $("#weather-city").value.trim(), found = $("#weather-found");
  found.replaceChildren();
  if (!text) { await patch({ weather: { name: "", lat: null, lon: null, tz: null } }); renderWeather(true); return; }
  try {
    const list = await qs("weather.find", { text });
    if (!list.length) { qsToast(`Couldn't find "${text}"`); return; }
    if (list.length === 1) { await pickCity(list[0]); return; }
    found.append(...list.map(c => { const b = qsEl('<button class="btn small" type="button"></button>'); b.textContent = c.label; b.addEventListener("click", () => pickCity(c)); return b; }));
    found.firstChild.focus();
  } catch (e) { qsToast("City search failed: " + (e.message || e)); }
}

/* ================= tips ================= */
const TIPS = [
  "Tip: add an upcoming event in <b>Customize</b>, or subscribe to your calendar's iCal link.",
  "Tip: <kbd>Ctrl</kbd>+<kbd>Shift</kbd>+<kbd>T</kbd> reopens the tab you just closed.",
  "Tip: <kbd>Ctrl</kbd>+<kbd>D</kbd> bookmarks the current page to this home screen.",
  "Tip: drag a tile onto a folder to file it away; drag between tiles to reorder.",
  "Tip: <kbd>Alt</kbd>+<kbd>Shift</kbd>+<kbd>D</kbd> opens Discover — 300 hand-picked websites.",
  "Tip: <kbd>Ctrl</kbd>+<kbd>Shift</kbd>+<kbd>P</kbd> opens a private window.",
  "Tip: <kbd>Ctrl</kbd>+<kbd>Shift</kbd>+<kbd>A</kbd> searches your open tabs.",
  "Tip: <kbd>Ctrl</kbd>+<kbd>F</kbd> finds in page, <kbd>F9</kbd> toggles reader view.",
  "Tip: right-click a tab to pin it, duplicate it, or add it to a tab group.",
  "Tip: press <kbd>F12</kbd> for the developer tools.",
];
function renderTip() {
  if (!S.home.showTips) return;
  const i = Math.floor(Date.now() / 3.6e6) % TIPS.length; // changes hourly
  $("#tip").innerHTML = TIPS[i];
}

/* ================= quick settings drawer ================= */
function openDrawer() { $("#drawer").hidden = false; syncDrawer(); $("#close-drawer").focus(); }
function closeDrawer() { $("#drawer").hidden = true; }

async function patch(p) {
  S = await QSStore.patchSettings(p);
  return S;
}
function setPath(obj, path, value) {
  const keys = path.split("."); const out = {}; let o = out;
  keys.forEach((k, i) => { o[k] = i === keys.length - 1 ? value : {}; o = o[k]; });
  return out;
}
function getPath(obj, path) { return path.split(".").reduce((o, k) => o?.[k], obj); }

async function syncDrawer() {
  // wallpaper swatches
  const fern = $("#wp-fern");
  fern.setAttribute("aria-pressed", String(S.wallpaper.type === "fern"));
  $("#wp-color").value = S.wallpaper.color;
  $("#wp-grad-a").value = S.wallpaper.gradient.from;
  $("#wp-grad-b").value = S.wallpaper.gradient.to;
  $("#wp-dim").value = S.wallpaper.dim;
  $("#wp-blur").value = S.wallpaper.blur;
  $("#apply-browser").checked = S.theme.applyToBrowser;
  // theme + accent
  $("#mode-seg").querySelectorAll("button").forEach(b => b.setAttribute("aria-checked", String(b.dataset.v === S.theme.mode)));
  const as = $("#accent-swatches");
  as.replaceChildren(...QS_ACCENTS.map(a => {
    const b = qsEl(`<button type="button" title="${a.name}" aria-label="${a.name} accent" style="background:${a.value}"></button>`);
    b.setAttribute("aria-pressed", String(a.value.toLowerCase() === S.theme.accent.toLowerCase()));
    b.addEventListener("click", async () => { await patch({ theme: { accent: a.value } }); qsApplyAccent(a.value); syncDrawer(); });
    return b;
  }));
  // clock
  $("#clock-seg").querySelectorAll("button").forEach(b => b.setAttribute("aria-checked", String(b.dataset.v === S.clock.format)));
  // toggles
  document.querySelectorAll("[data-setting]").forEach(inp => { inp.checked = !!getPath(S, inp.dataset.setting); });
  $("#weather-opts").hidden = !wxAbout || !S.home.showWeather;
  $("#weather-city").value = S.weather.name || "";
  $("#units-seg").querySelectorAll("button").forEach(b => b.setAttribute("aria-pressed", String(b.dataset.v === S.weather.units)));
  // engines
  const sel = $("#home-engine");
  sel.replaceChildren(qsEl(`<option value="">Browser default (${qsEscape(engines.find(e => e.isDefault)?.name || "")})</option>`),
    ...engines.map(e => { const o = document.createElement("option"); o.value = o.textContent = e.name; return o; }));
  sel.value = S.home.searchEngine;
  // events
  const evs = (await QSStore.getEvents()).sort((a, b) => (a.date + a.time).localeCompare(b.date + b.time));
  $("#event-manage").replaceChildren(...(evs.length ? evs.map(ev => {
    const li = qsEl(`<li><span class="grow"></span><span class="muted"></span><button class="icon-btn" aria-label="Edit">${QSIcons.edit}</button><button class="icon-btn" aria-label="Delete">${QSIcons.trash}</button></li>`);
    li.querySelector(".grow").textContent = ev.title;
    li.querySelector(".muted").textContent = `${ev.date}${ev.time ? " " + ev.time : ""}${ev.repeat !== "none" ? " ↻" : ""}`;
    const [ed, del] = li.querySelectorAll("button");
    ed.addEventListener("click", () => openEventDialog(ev));
    del.addEventListener("click", async () => { await deleteEvent(ev.id); syncDrawer(); renderEvents(); });
    return li;
  }) : [qsEl('<li><span class="grow muted">No events yet.</span></li>')]));
  // feeds
  $("#feed-list").replaceChildren(...S.calendar.feeds.map(f => {
    const li = qsEl(`<li><span class="src" style="width:8px;height:8px;border-radius:50%;background:${qsEscape(f.color)}"></span><span class="grow"></span><span class="${f.error ? "err" : "muted"}"></span><button class="icon-btn" aria-label="Refresh">${QSIcons.refresh}</button><button class="icon-btn" aria-label="Remove">${QSIcons.trash}</button></li>`);
    li.querySelector(".grow").textContent = f.name || qsHost(f.url);
    li.querySelector(".grow").title = f.url;
    li.querySelector(".err,.muted").textContent = f.error ? f.error : (f.lastSync ? "synced " + new Date(f.lastSync).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" }) : "pending");
    const [rf, rm] = li.querySelectorAll("button");
    rf.addEventListener("click", async () => { await browser.runtime.sendMessage({ type: "syncCalendars" }); S = await QSStore.getSettings(); syncDrawer(); renderEvents(); });
    rm.addEventListener("click", async () => {
      const feeds = S.calendar.feeds.filter(x => x.id !== f.id);
      S = await QSStore.patchSettings({ calendar: { feeds } });
      const fe = await QSStore.getFeedEvents(); delete fe[f.id]; await browser.storage.local.set({ feedEvents: fe });
      syncDrawer(); renderEvents();
    });
    return li;
  }));
}

/* ================= wiring ================= */
function wire() {
  $("#open-quick").addEventListener("click", openDrawer);
  $("#close-drawer").addEventListener("click", closeDrawer);
  renderCinnabar();
  $("#open-directory").addEventListener("click", () => location.assign(browser.runtime.getURL("directory/directory.html")));
  $("#add-event").addEventListener("click", () => openEventDialog());
  $("#add-event-2").addEventListener("click", () => openEventDialog());

  // event dialog
  $("#ev-form").addEventListener("submit", async e => { e.preventDefault(); await saveEvent(); $("#ev-dialog").close(); renderEvents(); if (!$("#drawer").hidden) syncDrawer(); });
  $("#ev-cancel").addEventListener("click", () => $("#ev-dialog").close());
  $("#ev-delete").addEventListener("click", async () => { await deleteEvent($("#ev-dialog").dataset.id); $("#ev-dialog").close(); renderEvents(); if (!$("#drawer").hidden) syncDrawer(); });

  // bookmark dialog
  $("#bm-kind").querySelectorAll("button").forEach(b => b.addEventListener("click", () => setBmKind(b.dataset.v)));
  $("#bm-form").addEventListener("submit", async e => {
    e.preventDefault();
    try { if (await saveBookmark()) { $("#bm-dialog").close(); renderTiles(); } }
    catch (err) { $("#bm-error").textContent = err.message; $("#bm-error").hidden = false; }
  });
  $("#bm-cancel").addEventListener("click", () => $("#bm-dialog").close());
  $("#bm-delete").addEventListener("click", async () => { const [n] = await browser.bookmarks.get($("#bm-dialog").dataset.id); $("#bm-dialog").close(); removeNode(n); });
  $("#bm-url").addEventListener("change", () => { if (!$("#bm-name").value.trim()) { const u = qsToURL($("#bm-url").value); if (u) $("#bm-name").value = qsHost(u).split(".").slice(-2, -1)[0]?.replace(/^./, c => c.toUpperCase()) || ""; } });

  // context menu dismissal
  document.addEventListener("click", e => { if (!e.target.closest("#ctx")) closeMenu(); });
  document.addEventListener("keydown", e => {
    if (e.key === "Escape") { closeMenu(); if (!$("#drawer").hidden && !document.querySelector("dialog[open]")) closeDrawer(); }
  });
  window.addEventListener("blur", closeMenu);

  // search
  const q = $("#q");
  q.addEventListener("input", () => updateSuggestions());
  q.addEventListener("keydown", e => {
    if (e.key === "ArrowDown") { if (moveSuggestion(1)) e.preventDefault(); }
    else if (e.key === "ArrowUp") { if (moveSuggestion(-1)) e.preventDefault(); }
    else if (e.key === "Escape") { $("#suggestions").hidden = true; }
  });
  q.addEventListener("blur", () => setTimeout(() => { $("#suggestions").hidden = true; }, 120));
  $("#search").addEventListener("submit", e => { e.preventDefault(); go(q.value); });
  q.addEventListener("keydown", e => { if (e.key === "Enter" && (e.altKey || e.ctrlKey)) { e.preventDefault(); go(q.value, true); } });

  // drawer controls
  $("#wp-fern").addEventListener("click", async () => { await patch({ wallpaper: { type: "fern" } }); applyWallpaper(); syncDrawer(); });
  $("#wp-file").addEventListener("change", async e => {
    const f = e.target.files[0];
    if (!f) return;
    if (f.size > 40e6) { qsToast("That image is larger than 40 MB."); return; }
    await QSWallpaperDB.put("custom", { blob: f, name: f.name });
    await patch({ wallpaper: { type: "image" } });
    applyWallpaper(); syncDrawer(); qsToast("Wallpaper updated");
  });
  $("#wp-color").addEventListener("change", async e => { await patch({ wallpaper: { type: "color", color: e.target.value } }); applyWallpaper(); syncDrawer(); });
  for (const id of ["#wp-grad-a", "#wp-grad-b"]) {
    $(id).addEventListener("change", async () => { await patch({ wallpaper: { type: "gradient", gradient: { from: $("#wp-grad-a").value, to: $("#wp-grad-b").value } } }); applyWallpaper(); syncDrawer(); });
  }
  $("#wp-dim").addEventListener("input", e => document.documentElement.style.setProperty("--dim", e.target.value));
  $("#wp-dim").addEventListener("change", e => patch({ wallpaper: { dim: +e.target.value } }));
  $("#wp-blur").addEventListener("change", async e => { await patch({ wallpaper: { blur: +e.target.value } }); applyWallpaper(); });
  $("#apply-browser").addEventListener("change", e => patch({ theme: { applyToBrowser: e.target.checked } }));
  $("#mode-seg").addEventListener("click", async e => { const v = e.target.dataset.v; if (!v) return; await patch({ theme: { mode: v } }); qsApplyMode(v); syncDrawer(); });
  $("#clock-seg").addEventListener("click", async e => { const v = e.target.dataset.v; if (!v) return; await patch({ clock: { format: v } }); renderClock(); renderEvents(); syncDrawer(); });
  $("#units-seg").addEventListener("click", async e => { const v = e.target.dataset.v; if (!v) return; await patch({ weather: { units: v } }); renderWeather(); syncDrawer(); });
  document.querySelectorAll("[data-setting]").forEach(inp => inp.addEventListener("change", async () => {
    await patch(setPath(S, inp.dataset.setting, inp.checked));
    applyLook(); renderClock(); scheduleClock(); renderEvents(); renderTiles(); renderTip(); renderWeather(); syncDrawer();
  }));
  $("#weather-save").addEventListener("click", findCity);
  $("#weather-city").addEventListener("keydown", e => { if (e.key === "Enter") { e.preventDefault(); findCity(); } });
  $("#home-engine").addEventListener("change", async e => { await patch({ home: { searchEngine: e.target.value } }); initSearch(); });
  $("#feed-form").addEventListener("submit", async e => {
    e.preventDefault();
    const url = $("#feed-url").value.trim();
    if (!/^(https?|webcal):\/\//i.test(url)) { qsToast("Enter an https:// or webcal:// calendar address"); return; }
    const palette = ["#8fb39b", "#c9a86a", "#9a8fc9", "#6fa8b5", "#c98f9a"];
    const feeds = [...S.calendar.feeds, { id: QSStore.uid(), url, name: qsHost(url.replace(/^webcal/i, "https")), color: palette[S.calendar.feeds.length % palette.length], lastSync: 0, error: "" }];
    S = await QSStore.patchSettings({ calendar: { feeds } });
    $("#feed-url").value = "";
    syncDrawer();
    await browser.runtime.sendMessage({ type: "syncCalendars" });
    S = await QSStore.getSettings(); syncDrawer(); renderEvents();
  });

  // live updates from other tabs / settings page
  browser.storage.onChanged.addListener(async (ch, area) => {
    if (area !== "local") return;
    if (ch.settings) { S = await QSStore.getSettings(); applyLook(); renderClock(); scheduleClock(); renderTip(); initSearch(); }
    if (ch.events || ch.feedEvents || ch.settings) renderEvents();
    if (ch.cinnabar_account || ch.cinnabar_card_hidden) renderCinnabar();
  });
  browser.bookmarks.onCreated.addListener(debounceTiles);
  browser.bookmarks.onRemoved.addListener(debounceTiles);
  browser.bookmarks.onChanged.addListener(debounceTiles);
  browser.bookmarks.onMoved.addListener(debounceTiles);
}
let tilesTimer = null;
function debounceTiles() { clearTimeout(tilesTimer); tilesTimer = setTimeout(() => renderTiles().catch(console.error), 120); }

/* Cinnabar card: advertises the suite and shows who is signed in. */
async function renderCinnabar() {
  if (!$("#cinnabar-card")) return;
  const { cinnabar_account: acc, cinnabar_card_hidden: hidden } = await browser.storage.local.get(["cinnabar_account", "cinnabar_card_hidden"]);
  $("#cinnabar-card").hidden = !!hidden;
  const who = $("#cc-who"), go = $("#cc-go");
  who.hidden = !acc;
  who.textContent = acc ? "Signed in as " + (acc.name || acc.email) : "";
  go.textContent = acc ? "Open Drive" : "Sign in with Cinnabar";
  go.href = "quicksilver://cinnabar/index.html";
}
