const { contextBridge, ipcRenderer } = require("electron");

contextBridge.exposeInMainWorld("swarm", {
  connect:      (url)  => ipcRenderer.invoke("connect", url),
  retry:        (data) => ipcRenderer.invoke("retry", data),
  getConfig:    ()     => ipcRenderer.invoke("get-config"),
  saveSettings: (data) => ipcRenderer.invoke("save-settings", data),
  openExternal: (url)  => ipcRenderer.send("open-external", url),

  // Yerel Klasör Köprüsü
  selectTargetFolder:  ()        => ipcRenderer.invoke("select-target-folder"),
  saveProjectToFolder: (folder) => ipcRenderer.invoke("save-project-to-folder", folder),
  openTargetFolder:    ()        => ipcRenderer.invoke("open-target-folder"),

  // Yerel Yürütme Köprüsü (Tam Otonom Mod) — bkz. CLAUDE.md §1b
  localExec: (request) => ipcRenderer.invoke("local-exec", request),
});
