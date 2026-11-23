/* Runs in an isolated world on Chrome Web Store, Edge Add-ons and Firefox Add-ons pages:
 * adds an "Add to Quicksilver" button to extension pages. Quicksilver checks the page address itself. */
(() => {
  "use strict";
  const DETAIL = /^https:\/\/(chromewebstore\.google\.com\/detail\/|chrome\.google\.com\/webstore\/detail\/|microsoftedge\.microsoft\.com\/addons\/detail\/|addons\.mozilla\.org\/([^/]+\/)?(firefox|android)\/addon\/)/;
  let btn = null, busy = false;
  const css = `
    #qs-add{position:fixed;z-index:2147483647;top:14px;right:18px;display:flex;align-items:center;gap:8px;height:40px;padding:0 18px 0 12px;
      border:0;border-radius:20px;background:#3f7356;color:#fff;font:600 14px/1 system-ui,sans-serif;cursor:pointer;
      box-shadow:0 6px 20px rgba(0,0,0,.28)}
    #qs-add:hover{background:#4c8a67}#qs-add[disabled]{cursor:default;opacity:.85}
    #qs-add svg{width:20px;height:20px}`;
  const ICON = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round"><path d="M12 5v14M5 12h14"/></svg>';
  function sync() {
    const want = DETAIL.test(location.href);
    if (want && !btn) {
      const st = document.createElement("style"); st.textContent = css; document.documentElement.append(st);
      btn = document.createElement("button"); btn.id = "qs-add";
      btn.onclick = async () => {
        if (busy) return;
        busy = true; btn.disabled = true; btn.lastChild.textContent = "Adding…";
        try {
          const r = await window.webkit.messageHandlers.qsstore.postMessage({ url: location.href });
          btn.lastChild.textContent = r && r.installed ? "Added to Quicksilver" : "Add to Quicksilver";
          btn.disabled = !!(r && r.installed);
        } catch (e) {
          btn.lastChild.textContent = "Couldn't add: " + String((e && e.message) || e).slice(0, 60);
          btn.disabled = false;
        }
        busy = false;
      };
      btn.innerHTML = ICON + "<span>Add to Quicksilver</span>";
      document.documentElement.append(btn);
      window.webkit.messageHandlers.qsstore.postMessage({ check: location.href }).then(r => {
        if (r && r.installed) { btn.lastChild.textContent = "Added to Quicksilver"; btn.disabled = true; }
      }, () => {});
    } else if (!want && btn) { btn.remove(); btn = null; }
  }
  /* The stores are single-page apps: follow in-page navigation. */
  let last = "";
  setInterval(() => { if (location.href !== last) { last = location.href; if (btn) { btn.remove(); btn = null; } sync(); } }, 700);
  if (document.readyState !== "loading") sync(); else addEventListener("DOMContentLoaded", sync);
})();
