/* Quicksilver first-run setup: welcome → sign in with Cinnabar → search → look → import → done. */
"use strict";

const CIN = "quicksilver://cinnabar/";
const STEPS = ["welcome", "search", "look", "import", "done"];
const $ = s => document.querySelector(s);
const done = new Set();
let cur = 0, account = null;

const ICONS = {
  doc: '<svg viewBox="0 0 24 24" fill="none" stroke="#ff7a52" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8z"/><path d="M14 3v5h5M9 13h6M9 17h6"/></svg>',
  cloud: '<svg viewBox="0 0 24 24" fill="none" stroke="#ff7a52" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M17.5 19a4.5 4.5 0 1 0-1.4-8.8A6 6 0 0 0 4 12.5 3.5 3.5 0 0 0 6.5 19z"/></svg>',
  users: '<svg viewBox="0 0 24 24" fill="none" stroke="#ff7a52" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="9" cy="8" r="3.5"/><path d="M2.5 20a6.5 6.5 0 0 1 13 0M16 4.5a3.5 3.5 0 0 1 0 7M21.5 20a6.5 6.5 0 0 0-4-6"/></svg>',
};

function dots() {
  $("#dots").innerHTML = STEPS.map((s, i) => `<li class="${i === cur ? "on" : i < cur ? "done" : ""}"></li>`).join("");
}

function show(i) {
  cur = Math.max(0, Math.min(STEPS.length - 1, i));
  history.replaceState(null, "", "#step=" + STEPS[cur]);
  dots();
  const sec = $("#step");
  sec.style.animation = "none"; void sec.offsetWidth; sec.style.animation = "";
  sec.innerHTML = "";
  RENDER[STEPS[cur]](sec);
  sec.querySelector(".btn.primary, .btn.cinnabar")?.focus();
}
const next = () => show(cur + 1);
const back = () => show(cur - 1);

function actions(sec, { primary = "Continue", onPrimary = next, skip, backBtn = true } = {}) {
  const row = qsEl(`<div class="actions">${backBtn ? '<button class="btn link" data-a="back">Back</button>' : ""}<span class="grow"></span>${skip ? `<button class="btn link" data-a="skip">${skip}</button>` : ""}<button class="btn primary" data-a="go">${primary}</button></div>`);
  row.querySelector('[data-a="go"]').onclick = onPrimary;
  row.querySelector('[data-a="back"]')?.addEventListener("click", back);
  row.querySelector('[data-a="skip"]')?.addEventListener("click", next);
  sec.append(row);
}

function choice(label, sub, on, onClick) {
  const b = qsEl(`<button class="choice" role="radio" aria-checked="${on}"><span class="radio"></span><span>${qsEscape(label)}</span>${sub ? `<small>${qsEscape(sub)}</small>` : ""}</button>`);
  b.onclick = () => { b.parentElement.querySelectorAll(".choice").forEach(c => c.setAttribute("aria-checked", "false")); b.setAttribute("aria-checked", "true"); onClick(); };
  return b;
}

const RENDER = {
  welcome(sec) {
    sec.append(qsEl(`<div><div class="hero"><img src="../icons/quicksilver.svg" alt=""></div>
      <h1>Welcome to Quicksilver <span class="beta">Public Beta</span></h1>
      <p class="lead">A fast, private browser that stays light on memory, even with lots of tabs open. Setup takes about a minute, and you can change all of it later in Settings.</p><p class="lead small">This is a public beta: expect rough edges, and please report anything that breaks.</p></div>`));
    actions(sec, { primary: "Get started", backBtn: false });
  },

  cinnabar(sec) {
    sec.append(qsEl(`<div class="cin"><img class="logo" src="${CIN}assets/logo.png" alt="Cinnabar"><p>Docs, Sheets &amp; Slides, built into Quicksilver.</p></div>`));
    if (account) {
      sec.append(qsEl(`<div><h1>You're signed in</h1><p class="lead">Your Cinnabar files are one click away on the home screen, or press Alt+Shift+C at any time.</p></div>`));
      const s = qsEl(`<div class="signed"><span class="av"></span><div><b></b><small></small></div></div>`);
      s.querySelector(".av").textContent = (account.name || account.email || "?")[0];
      s.querySelector("b").textContent = account.name || account.email;
      s.querySelector("small").textContent = account.email || "";
      sec.append(s);
      done.add("Signed in to Cinnabar as " + (account.name || account.email));
      actions(sec);
      return;
    }
    sec.append(qsEl(`<div><h1>Sign in with Cinnabar</h1>
      <p class="lead">One free account for writing, spreadsheets and presentations, saved to the cloud and ready on any device running Quicksilver.</p>
      <ul class="perks">
        <li><span class="ic">${ICONS.doc}</span><span><b>Docs, Sheets &amp; Slides</b>Formulas, charts, themes and export, with no extra apps to install.</span></li>
        <li><span class="ic">${ICONS.cloud}</span><span><b>Saves as you type</b>Everything goes to your Cinnabar Drive, so nothing gets lost.</span></li>
        <li><span class="ic">${ICONS.users}</span><span><b>Share and edit together</b>Invite people to view or edit and see who else is in the file.</span></li>
      </ul></div>`));
    const row = qsEl(`<div class="actions"><button class="btn link" data-a="back">Back</button><span class="grow"></span>
      <button class="btn link" data-a="skip">Not now</button>
      <button class="btn" data-a="new">Create account</button>
      <button class="btn cinnabar" data-a="in"><img src="${CIN}assets/mark.png" alt="">Sign in</button></div>`);
    row.querySelector('[data-a="back"]').onclick = back;
    row.querySelector('[data-a="skip"]').onclick = next;
    row.querySelector('[data-a="in"]').onclick = () => location.assign(CIN + "index.html?from=setup");
    row.querySelector('[data-a="new"]').onclick = () => location.assign(CIN + "index.html?from=setup&mode=signup");
    sec.append(row);
  },

  async search(sec) {
    sec.append(qsEl(`<div><h1>Choose your search engine</h1><p class="lead">Used when you type in the address bar or the home-screen search box.</p></div>`));
    const list = qsEl(`<div class="choices" role="radiogroup"></div>`);
    sec.append(list);
    actions(sec, { onPrimary: () => { done.add("Search with " + (list.querySelector('[aria-checked="true"] span:nth-child(2)')?.textContent || "default")); next(); } });
    const engines = await browser.search.get();
    const notes = { DuckDuckGo: "Private", Google: "Popular", Brave: "Independent index", Startpage: "Google results, privately" };
    for (const e of engines) list.append(choice(e.name, notes[e.name], e.isDefault, () => qs("prefs.set", { engine: e.name })));
  },

  async look(sec) {
    const S = await QSStore.getSettings();
    sec.append(qsEl(`<div><h1>Pick a look</h1><p class="lead">Applies to the home screen and the browser's own controls.</p></div>`));
    sec.append(qsEl(`<div class="label">Mode</div>`));
    const modes = qsEl(`<div class="choices cols" role="radiogroup"></div>`);
    const setMode = async mode => { await QSStore.patchSettings({ theme: { mode } }); qsApplyMode(mode); };
    modes.append(choice("Dark", "", S.theme.mode === "dark", () => setMode("dark")));
    modes.append(choice("Light", "", S.theme.mode === "light", () => setMode("light")));
    sec.append(modes);
    sec.append(qsEl(`<div class="label">Accent</div>`));
    const sw = qsEl(`<div class="swatches"></div>`);
    for (const a of QS_ACCENTS) {
      const b = qsEl(`<button title="${a.name}" aria-label="${a.name}" aria-pressed="${a.value.toLowerCase() === S.theme.accent.toLowerCase()}" style="background:${a.value}"></button>`);
      b.onclick = async () => { sw.querySelectorAll("button").forEach(x => x.setAttribute("aria-pressed", "false")); b.setAttribute("aria-pressed", "true"); await QSStore.patchSettings({ theme: { accent: a.value } }); qsApplyAccent(a.value); };
      sw.append(b);
    }
    sec.append(sw);
    actions(sec, { onPrimary: () => { done.add("Theme set"); next(); } });
  },

  import(sec) {
    sec.append(qsEl(`<div><h1>Bring your bookmarks</h1><p class="lead">Copy bookmarks and history from another browser on this computer. Nothing is changed in the other browser.</p></div>`));
    const list = qsEl(`<div class="choices"></div>`);
    const res = qsEl(`<div class="result"></div>`);
    for (const [id, label] of [["firefox", "Firefox"], ["chrome", "Chrome, Chromium, Brave, Edge or Vivaldi"]]) {
      const b = qsEl(`<button class="choice"><span>Import from ${label}</span></button>`);
      b.onclick = async () => {
        list.querySelectorAll("button").forEach(x => (x.disabled = true));
        res.className = "result"; res.textContent = "Importing…";
        try {
          const r = await qs("import", { from: id });
          res.className = "result ok";
          res.textContent = `Imported ${r.bookmarks} bookmarks and ${r.history} history entries.`;
          done.add(`Imported ${r.bookmarks} bookmarks from ${id === "firefox" ? "Firefox" : "Chrome"}`);
        } catch (e) {
          res.className = "result err"; res.textContent = String(e.message || e);
        }
        list.querySelectorAll("button").forEach(x => (x.disabled = false));
      };
      list.append(b);
    }
    sec.append(list, res);
    actions(sec, { skip: "Skip" });
  },

  done(sec) {
    sec.append(qsEl(`<div><div class="hero"><img src="../icons/quicksilver.svg" alt=""></div><h1>You're all set</h1>
      <p class="lead">Tip: press Ctrl+L to search, Ctrl+T for a new tab, and Alt+Shift+C to open Cinnabar.</p></div>`));
    const ul = qsEl(`<ul class="summary"></ul>`);
    for (const d of done) ul.append(qsEl(`<li>${qsEscape(d)}</li>`));
    if (done.size) sec.append(ul);
    actions(sec, {
      primary: "Start browsing",
      onPrimary: async () => { await browser.storage.local.set({ setup_done: true }); location.assign("quicksilver://app/home/index.html"); },
    });
  },
};

(async () => {
  const S = await QSStore.getSettings();
  qsApplyAccent(S.theme.accent);
  qsApplyMode(S.theme.mode);
  ({ cinnabar_account: account } = await browser.storage.local.get("cinnabar_account"));
  browser.storage.onChanged.addListener(ch => {
    if (!("cinnabar_account" in ch)) return;
    account = ch.cinnabar_account.newValue || null;
    if (STEPS[cur] === "cinnabar") show(cur);
  });
  const h = location.hash;
  const want = h === "#signedin" ? "cinnabar" : (h.match(/^#step=(\w+)/) || [])[1];
  show(Math.max(0, STEPS.indexOf(want)));
})();
