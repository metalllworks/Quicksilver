const { contextBridge, ipcRenderer } = require("electron");
contextBridge.exposeInMainWorld("qs", {
  cmd: (op, a) => ipcRenderer.send("cmd", op, a),
  on: (ch, fn) => ipcRenderer.on(ch, (_e, d) => fn(d)),
});
