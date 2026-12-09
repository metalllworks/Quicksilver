chrome.runtime.onMessage.addListener((msg, sender, reply) => {
  if (msg && msg.ping) reply({ pong: msg.ping, tab: sender.tab ? sender.tab.id : null });
});
chrome.runtime.onInstalled.addListener(() => chrome.storage.local.set({ installedAt: Date.now() }));
chrome.runtime.onMessage.addListener((msg, sender, reply) => {
  if (!msg || !msg.probe) return;
  const get = u => fetch(u, { cache: "no-store" }).then(r => r.status, e => "failed");
  (async () => {
    const out = { allowedHost: await get("https://example.com/"), otherHost: await get("https://www.iana.org/") };
    const dnr = chrome.declarativeNetRequest;
    if (dnr && dnr.updateSessionRules) {
      try {
        await dnr.updateSessionRules({ removeRuleIds: [1], addRules: [{ id: 1, priority: 1, action: { type: "block" }, condition: { urlFilter: "||www.iana.org^", resourceTypes: ["image", "xmlhttprequest", "other"] } }] });
        out.sessionRules = (await dnr.getSessionRules()).length;
      } catch (e) { out.sessionRules = String(e && e.message || e); }
    }
    reply(out);
  })();
  return true;
});
