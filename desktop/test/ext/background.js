chrome.runtime.onMessage.addListener((msg, sender, reply) => {
  if (msg && msg.ping) reply({ pong: msg.ping, tab: sender.tab ? sender.tab.id : null });
});
chrome.runtime.onInstalled.addListener(() => chrome.storage.local.set({ installedAt: Date.now() }));
