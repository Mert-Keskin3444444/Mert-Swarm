const { contextBridge, ipcRenderer } = require("electron");

contextBridge.exposeInMainWorld("swarm", {
  connect:      (url) => ipcRenderer.invoke("connect", url),
  getConfig:    ()    => ipcRenderer.invoke("get-config"),
  openExternal: (url) => ipcRenderer.send("open-external", url),

  // Yerel Klasör Köprüsü
  selectTargetFolder:  ()        => ipcRenderer.invoke("select-target-folder"),
  saveProjectToFolder: (folder) => ipcRenderer.invoke("save-project-to-folder", folder),
  openTargetFolder:    ()        => ipcRenderer.invoke("open-target-folder"),
});
