/**
 * MertSwarm.exe — İnce istemci kabuğu.
 * Tüm işlem (vLLM, ajanlar, UI) RunPod'da çalışır.
 * Bu .exe sadece RunPod URL'ini bir Electron penceresinde açar.
 * RunPod her güncellenince burada ekstra kurulum gerekmez.
 */
const { app, BrowserWindow, ipcMain, shell, dialog } = require("electron");
const path  = require("path");
const fs    = require("fs");
const https = require("https");

// Ayar dosyası: %APPDATA%\MertSwarm\config.json
const CONFIG_PATH = path.join(app.getPath("userData"), "config.json");

function loadConfig() {
  try {
    return JSON.parse(fs.readFileSync(CONFIG_PATH, "utf8"));
  } catch {
    return { runpodUrl: "", lastConnected: null };
  }
}

function saveConfig(cfg) {
  fs.mkdirSync(path.dirname(CONFIG_PATH), { recursive: true });
  fs.writeFileSync(CONFIG_PATH, JSON.stringify(cfg, null, 2));
}

// RunPod URL'inin erişilebilir olup olmadığını kontrol et
function checkUrl(url) {
  return new Promise((resolve) => {
    try {
      const u = new URL(url);
      const mod = u.protocol === "https:" ? https : require("http");
      const req = mod.get(url + "/health", { timeout: 5000 }, (res) => {
        resolve(res.statusCode < 500);
      });
      req.on("error", () => resolve(false));
      req.on("timeout", () => { req.destroy(); resolve(false); });
    } catch { resolve(false); }
  });
}

let mainWindow;
let cfg = loadConfig();

function createWindow(url) {
  mainWindow = new BrowserWindow({
    width: 1400,
    height: 900,
    minWidth: 1024,
    minHeight: 600,
    backgroundColor: "#0d1117",
    titleBarStyle: "hidden",
    titleBarOverlay: {
      color: "#161b22",
      symbolColor: "#8b949e",
      height: 32,
    },
    webPreferences: {
      nodeIntegration: false,
      contextIsolation: true,
      preload: path.join(__dirname, "preload.js"),
    },
    icon: path.join(__dirname, "../../assets/icon.ico"),
  });

  mainWindow.loadURL(url);

  // Dış linkleri tarayıcıda aç
  mainWindow.webContents.setWindowOpenHandler(({ url: u }) => {
    shell.openExternal(u);
    return { action: "deny" };
  });
}

function showSetupWindow() {
  const setup = new BrowserWindow({
    width: 520,
    height: 320,
    resizable: false,
    backgroundColor: "#0d1117",
    titleBarStyle: "hidden",
    titleBarOverlay: { color: "#161b22", symbolColor: "#8b949e", height: 32 },
    webPreferences: {
      nodeIntegration: false,
      contextIsolation: true,
      preload: path.join(__dirname, "preload.js"),
    },
  });
  setup.loadFile(path.join(__dirname, "setup.html"));
  return setup;
}

app.whenReady().then(async () => {
  // Kaydedilmiş URL varsa direkt bağlan
  if (cfg.runpodUrl) {
    const ok = await checkUrl(cfg.runpodUrl);
    if (ok) {
      createWindow(cfg.runpodUrl);
      return;
    }
  }
  // URL yok veya erişilemiyor → kurulum ekranı
  showSetupWindow();
});

app.on("window-all-closed", () => {
  if (process.platform !== "darwin") app.quit();
});

// IPC: URL kaydet ve bağlan
ipcMain.handle("connect", async (_, url) => {
  const ok = await checkUrl(url);
  if (!ok) return { ok: false, error: "Sunucuya ulaşılamıyor. Pod açık mı?" };
  cfg.runpodUrl = url;
  cfg.lastConnected = new Date().toISOString();
  saveConfig(cfg);
  createWindow(url);
  // Kurulum penceresini kapat
  BrowserWindow.getAllWindows()
    .filter(w => w !== mainWindow)
    .forEach(w => w.close());
  return { ok: true };
});

ipcMain.handle("get-config", () => cfg);
ipcMain.on("open-external", (_, url) => shell.openExternal(url));
