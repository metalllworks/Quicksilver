chrome.tabs.query({ active: true, currentWindow: true }).then(tabs => chrome.storage.local.get(null).then(all => {
  document.getElementById("out").textContent = "Tab: " + (tabs[0] ? tabs[0].url : "none") + " | stored keys: " + Object.keys(all).join(", ");
}));
