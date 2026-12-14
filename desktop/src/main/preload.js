const { contextBridge, ipcRenderer } = require("electron");

contextBridge.exposeInMainWorld("swarm", {
  connect:      (url) => ipcRenderer.invoke("connect", url),
  getConfig:    ()    => ipcRenderer.invoke("get-config"),
  openExternal: (url) => ipcRenderer.send("open-external", url),
});
