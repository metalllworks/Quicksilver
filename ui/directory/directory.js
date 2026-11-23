/* Quicksilver Discover — searchable directory of 300 websites. */
"use strict";

const $ = s => document.querySelector(s);
const ALL = QS_DIRECTORY.flatMap(c => c.sites.map(([name, url, desc, flag]) => ({ name, url, desc, flag: flag || "", cat: c.id, catName: c.name, host: qsHost(url) })));
const FLAG_LABEL = { paid: "Subscription", region: "Regional", app: "App download" };
let S, bookmarked = new Set(), activeCat = "", homeFolderId = null;

(async function boot() {
  S = await QSStore.getSettings();
  qsApplyAccent(S.theme.accent);
  qsApplyMode(S.theme.mode);
  $("#search-icon").innerHTML = QSIcons.search;
  $("#home-link").href = browser.runtime.getURL("home/index.html");
  homeFolderId = await browser.runtime.sendMessage({ type: "homeFolder" });
  await refreshBookmarked();
  renderCats();
  const params = new URLSearchParams(location.search);
  if (params.get("q")) $("#filter").value = params.get("q");
  render();
  $("#filter").addEventListener("input", () => { activeCat = ""; render(); });
  document.addEventListener("keydown", e => {
    if (e.key === "/" && document.activeElement !== $("#filter")) { e.preventDefault(); $("#filter").focus(); }
    if (e.key === "Escape" && document.activeElement === $("#filter")) { $("#filter").value = ""; render(); }
  });
  for (const ev of ["onCreated", "onRemoved", "onChanged"]) browser.bookmarks[ev].addListener(async () => { await refreshBookmarked(); updateStars(); });
})();

async function refreshBookmarked() {
  const urls = new Set();
  await Promise.all(ALL.map(async s => {
    const hits = await browser.bookmarks.search({ url: s.url }).catch(() => []);
    if (hits.length) urls.add(s.url);
  }));
  bookmarked = urls;
}

function renderCats() {
  const nav = $("#cats");
  const allBtn = qsEl(`<button type="button" data-cat="">All categories<span class="n">${ALL.length}</span></button>`);
  nav.replaceChildren(allBtn, ...QS_DIRECTORY.map(c => qsEl(`<button type="button" data-cat="${c.id}">${qsEscape(c.name)}<span class="n">${c.sites.length}</span></button>`)));
  nav.addEventListener("click", e => {
    const b = e.target.closest("button"); if (!b) return;
    activeCat = b.dataset.cat;
    $("#filter").value = "";
    render();
    if (activeCat) document.getElementById("cat-" + activeCat)?.scrollIntoView({ block: "start" });
    else $("#results").scrollTop = 0;
  });
}

function highlight(text, terms) {
  let html = qsEscape(text);
  for (const t of terms) {
    if (t.length < 2) continue;
    html = html.replace(new RegExp(`(${t.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")})`, "ig"), "<mark>$1</mark>");
  }
  return html;
}

function render() {
  const q = $("#filter").value.trim().toLowerCase();
  const terms = q.split(/\s+/).filter(Boolean);
  const match = s => terms.every(t => (s.name + " " + s.desc + " " + s.host + " " + s.catName).toLowerCase().includes(t));
  const items = terms.length ? ALL.filter(match) : ALL;
  $("#count").textContent = terms.length ? `${items.length} of ${ALL.length} sites` : `${ALL.length} sites · ${QS_DIRECTORY.length} categories`;
  document.querySelectorAll("#cats button").forEach(b => b.setAttribute("aria-current", String(b.dataset.cat === activeCat && !terms.length)));
  const main = $("#results");
  main.replaceChildren();
  if (!items.length) { main.append(qsEl(`<p class="empty">No websites match “${qsEscape(q)}”. Press Enter to search the web instead.</p>`)); return; }
  for (const c of QS_DIRECTORY) {
    const list = items.filter(s => s.cat === c.id);
    if (!list.length) continue;
    const sec = qsEl(`<section class="cat" id="cat-${c.id}"><h2>${qsEscape(c.name)} <span class="n">${list.length}</span></h2><div class="grid"></div></section>`);
    const grid = sec.querySelector(".grid");
    for (const s of list) grid.append(card(s, terms));
    main.append(sec);
  }
  lazyIcons();
}

function card(s, terms) {
  const a = qsEl(`<a class="card" href="${qsEscape(s.url)}">
      <span class="ico" data-url="${qsEscape(s.url)}" data-name="${qsEscape(s.name)}"></span>
      <span class="title"><span>${highlight(s.name, terms)}</span>${s.flag ? `<span class="badge" title="${FLAG_LABEL[s.flag]}">${FLAG_LABEL[s.flag]}</span>` : ""}</span>
      <span class="actions">
        <button class="icon-btn star" type="button" title="Add to Quicksilver Home" aria-label="Bookmark ${qsEscape(s.name)}"></button>
        <button class="icon-btn newtab" type="button" title="Open in new tab" aria-label="Open ${qsEscape(s.name)} in a new tab">${QSIcons.open}</button>
      </span>
      <span class="desc">${highlight(s.desc, terms)} <span class="host">· ${highlight(s.host, terms)}</span></span>
    </a>`);
  a.dataset.url = s.url;
  a.querySelector(".ico").append(qsMonogram(s.name, 22));
  const star = a.querySelector(".star");
  setStar(star, bookmarked.has(s.url));
  star.addEventListener("click", async e => {
    e.preventDefault(); e.stopPropagation();
    if (bookmarked.has(s.url)) {
      for (const b of await browser.bookmarks.search({ url: s.url })) await browser.bookmarks.remove(b.id);
      bookmarked.delete(s.url); qsToast(`Removed ${s.name} from bookmarks`);
    } else {
      await browser.bookmarks.create({ parentId: homeFolderId, title: s.name, url: s.url });
      bookmarked.add(s.url); qsToast(`Added ${s.name} to Quicksilver Home`);
    }
    setStar(star, bookmarked.has(s.url));
  });
  a.querySelector(".newtab").addEventListener("click", e => { e.preventDefault(); e.stopPropagation(); browser.tabs.create({ url: s.url, active: !e.shiftKey }); });
  return a;
}
function setStar(btn, on) {
  btn.innerHTML = on ? QSIcons.starFill : QSIcons.star;
  btn.classList.toggle("on", on);
  btn.title = on ? "Bookmarked — click to remove" : "Add to Quicksilver Home";
}
function updateStars() {
  document.querySelectorAll(".card").forEach(c => setStar(c.querySelector(".star"), bookmarked.has(c.dataset.url)));
}

const io = new IntersectionObserver(entries => {
  for (const e of entries) {
    if (!e.isIntersecting) continue;
    io.unobserve(e.target);
    const el = e.target;
    el.replaceChildren(qsFaviconEl(el.dataset.url, el.dataset.name, 22));
  }
}, { rootMargin: "200px" });
function lazyIcons() { document.querySelectorAll(".card .ico").forEach(el => io.observe(el)); }

$("#filter")?.addEventListener("keydown", async e => {
  if (e.key !== "Enter") return;
  const first = document.querySelector(".card");
  const q = $("#filter").value.trim();
  if (first && !e.altKey) { location.assign(first.dataset.url); return; }
  if (q) { const tab = await browser.tabs.getCurrent(); browser.search.search({ query: q, tabId: tab.id }); }
});
