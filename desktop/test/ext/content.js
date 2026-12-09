window.__qsTestIsolated = 1;
const root = document.documentElement;
root.dataset.qsTest = "content";
chrome.runtime.sendMessage({ ping: "hello" }, r => {
  root.dataset.qsReply = r && r.pong === "hello" && typeof r.tab === "number" ? "ok" : "bad: " + JSON.stringify(r) + " " + JSON.stringify(chrome.runtime.lastError);
});
chrome.storage.local.set({ seen: location.href }).then(() => chrome.storage.local.get("seen")).then(v => { root.dataset.qsStored = v.seen === location.href ? "ok" : "bad"; });
chrome.runtime.sendMessage({ probe: 1 }, async r => {
  const out = r || { error: String(chrome.runtime.lastError && chrome.runtime.lastError.message) };
  try { await fetch("https://www.iana.org/favicon.ico", { mode: "no-cors", cache: "no-store" }); out.ruleBlocked = false; } catch (e) { out.ruleBlocked = true; }
  root.dataset.qsProbe = JSON.stringify(out);
});
