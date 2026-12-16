/**
 * MertSwarm.exe — İnce istemci kabuğu + Auto-Wake / Auto-Sleep
 *
 * Açılış  → Pod'u başlat → /health 200 olana kadar bekle → Ana UI aç
 * Kapanış → podStop gönder (çift güvenlik: backend'de 30dk idle timer da var)
 */
const { app, BrowserWindow, ipcMain, shell, dialog, net } = require("electron");
const path   = require("path");
const fs     = require("fs");
const crypto = require("crypto");
const { autoUpdater } = require("electron-updater");
const { ensurePodRunning, stopPod } = require("./runpod_manager");
const { resolveSafe } = require("./sync_guard");
const { executeLocal } = require("./local_exec");
const { apiKeyFromUrl, backendUrl: urlWithPath, withApiKey, healthUrl } = require("./backend_url");

// ── Auto-Update: GitHub Releases'ten otomatik, sessiz güncelleme ───────
// Kullanıcı hiçbir şey yapmaz: açılışta ve her UPDATE_CHECK_INTERVAL_MS'de
// bir kontrol edilir, yeni sürüm varsa indirilir ve uygulama kendini yeniden
// başlatıp günceller. Mert'in talebiyle (daha hızlı algıla/güncelle) eski
// 10 dakikalık aralık 90 saniyeye indirildi — otonom release pipeline bir
// sürümü yayınladıktan birkaç dakika içinde açık istemciler de güncellenir.
const UPDATE_CHECK_INTERVAL_MS = 45 * 1000;
autoUpdater.autoDownload = true;
autoUpdater.autoInstallOnAppQuit = true;
autoUpdater.logger = console;

let _updateCheckInFlight = false;
function checkForUpdatesQuietly() {
  if (_updateCheckInFlight) return;
  _updateCheckInFlight = true;
  autoUpdater.checkForUpdates()
    .catch((e) => console.error("[auto-update] kontrol hatası:", e.message))
    .finally(() => { _updateCheckInFlight = false; });
}

// Repo PRIVATE olduğu için electron-updater'ın varsayılan "github" sağlayıcısı
// (package.json'daki publish bloğu) runtime'da auth'suz 404 alır ve sessizce
// başarısız olur. Bunun yerine bağlandığımız backend'in (RunPod pod'u) sunduğu
// /api/desktop/latest proxy'sine yönlendiriyoruz — token hiçbir zaman .exe'ye
// gömülmez, sadece pod tarafında sunucu ortam değişkeninde durur. Backend'e
// bağlanmadan önce (ilk açılış) feed henüz ayarlanmamış olabilir; bu durumda
// checkForUpdates varsayılan sağlayıcıyı dener ve aynı şekilde sessizce
// başarısız olur (öncekiyle aynı davranış, regresyon yok).
let updateFeedConfigured = false;

function configureUpdateFeed(backendUrl) {
  if (updateFeedConfigured) return;
  try {
    autoUpdater.setFeedURL({ provider: "generic", url: `${backendUrl.replace(/\/$/, "")}/api/desktop/latest` });
    updateFeedConfigured = true;
    console.log("[auto-update] Feed URL backend proxy'sine ayarlandı.");
  } catch (e) {
    console.error("[auto-update] Feed URL ayarlanamadı:", e.message);
  }
}

autoUpdater.on("download-progress", (p) => {
  const pct = Math.round(p?.percent || 0);
  sendLoadingStatus(`Güncelleme indiriliyor… %${pct}`);
});
autoUpdater.on("update-downloaded", () => {
  console.log("[auto-update] Yeni sürüm indirildi, uygulama yeniden başlatılıp güncellenecek.");
  autoUpdater.quitAndInstall(true, true);
});
autoUpdater.on("error", (e) => console.error("[auto-update] Hata:", e.message));

// ── Config ──────────────────────────────────────────────────────────────
const CONFIG_PATH = path.join(app.getPath("userData"), "config.json");

function loadConfig() {
  const defaults = { runpodApiKey: "", backendApiKey: "", volumeId: "esp5gmxb9r", podId: "", runpodUrl: "", stopOnClose: true, fullAutonomy: true };
  try {
    const raw = fs.readFileSync(CONFIG_PATH, "utf8");
    // Bazı editörler/araçlar config.json'u UTF-8 BOM ile yazabilir — BOM'lu
    // JSON.parse SyntaxError atar ve kullanıcı sessizce sıfır config'e düşer.
    const parsed = JSON.parse(raw.replace(/^﻿/, ""));
    // Eski config.json'larda fullAutonomy alanı yok — mert'in talebiyle
    // varsayılan AÇIK olmalı, bu yüzden sadece açıkça false ise kapalı sayılır.
    return { ...defaults, ...parsed, fullAutonomy: parsed.fullAutonomy !== false };
  }
  catch { return defaults; }
}
function saveConfig(c) {
  fs.mkdirSync(path.dirname(CONFIG_PATH), { recursive: true });
  fs.writeFileSync(CONFIG_PATH, JSON.stringify(c, null, 2));
}

const START_CMD = "/workspace/mert-swarm/runpod/baslat.sh";
const BACKEND_PORT = 7779;
const HEALTH_TIMEOUT_MS = 5 * 60 * 1000; // 5 dakika bekle

let cfg         = loadConfig();
let mainWindow  = null;
let loadWin     = null;
let podId       = cfg.podId || null;
let isQuitting  = false;

// ── Yardımcı: HTTP GET ──────────────────────────────────────────────────
// Mert'in canlı bulgusu: eski httpGet() Node'un http/https.get'ini kullanıyordu,
// res.resume() hiç çağırmıyordu (soket sızıntısına açık) ve her hatayı
// (zaman aşımı, bağlantı reddi, DNS hatası — hepsi) sessizce yutup sadece
// `false` dönüyordu — loading ekranında kullanıcı NEDEN takıldığını hiç
// göremiyordu. net.fetch (Electron'un Chromium ağ yığınını ve Windows
// sistem proxy ayarlarını kullanır) + her denemenin gerçek sonucunu
// (HTTP durum kodu veya hata metni) döndüren bir sonuç nesnesiyle değiştirildi.
//
// İkinci canlı bulgu: `${url}/health` düz string birleştirmesi, url bir
// ?api_key=... sorgu dizisi taşıyorsa (withApiKey ile üretilen connectUrl
// tam olarak böyle) ".../?api_key=xxx/health" gibi YANLIŞ bir path üretip
// sürekli HTTP 404 döndürüyordu. backend_url.js'deki (zaten var olan,
// query string'i koruyarak path'i doğru yere ekleyen) `backendUrl()`
// yardımcısı kullanılarak düzeltildi — /health hiçbir x-api-key kontrolü
// yapmadığından (bkz. backend/api/app.py) sorgu dizisi zaten gereksiz,
// ama yine de doğru host+path'e gitmesi garanti ediliyor.
async function checkHealth(url, timeoutMs = 5000) {
  try {
    const res = await net.fetch(healthUrl(url), { signal: AbortSignal.timeout(timeoutMs) });
    let body = null;
    try { body = await res.json(); } catch { /* JSON olmayan/boş gövde — statusCode yeterli */ }
    return { ok: res.status === 200, statusCode: res.status, body };
  } catch (e) {
    return { ok: false, statusCode: null, detail: e.message || String(e) };
  }
}

function httpGet(url, timeoutMs = 5000) {
  return net.fetch(url, { signal: AbortSignal.timeout(timeoutMs) })
    .then((res) => { res.body?.cancel?.().catch(() => {}); return res.status === 200; })
    .catch(() => false);
}

/**
 * Backend ayakta olana kadar bekle (max HEALTH_TIMEOUT_MS).
 * Mert'in canlı bulgusu: backend /health'i HTTP 200 ile çok daha erken
 * (baslat.sh ~30sn'de) cevaplıyor — vLLM modeli arka planda ayrı bir
 * "vllm_ready" bayrağıyla hazırlanıyor (bkz. backend/api/app.py). Kullanıcıyı
 * loading ekranında vLLM'in GPU'ya tam yüklenmesini (dakikalar sürebilir)
 * beklemeye zorlamak yerine, /health HTTP 200 ("status":"ok") döner dönmez
 * ana arayüzü aç — vLLM'in kendi hazır/hazırlanıyor rozeti zaten arayüz
 * içinde var (bkz. frontend/src/components/ModelSelector.jsx, useModels.js).
 */
async function waitForHealth(url) {
  const started = Date.now();
  const deadline = started + HEALTH_TIMEOUT_MS;
  while (Date.now() < deadline) {
    const result = await checkHealth(url);
    if (result.ok && result.body && result.body.vllm_ready === true) {
      sendLoadingStatus("✨ vLLM + 12 Ajan %100 hazır, arayüz açılıyor…");
      return true;
    }
    const elapsedSec = Math.floor((Date.now() - started) / 1000);
    let msg;
    if (result.ok) {
      msg = `🔥 Sunucu hazır — Qwen3-Coder A40 GPU'ya yükleniyor… (${elapsedSec} sn)`;
    } else if (elapsedSec < 12) {
      msg = "⚡ Sunucu konteyneri ayağa kalkıyor…";
    } else if (elapsedSec < 25) {
      msg = "🧠 12 Ajan ve çalışma alanı hazırlanıyor…";
    } else {
      msg = `🚀 Sunucu başlatılıyor, az kaldı… (${elapsedSec} sn)`;
    }
    sendLoadingStatus(msg);
    await new Promise(r => setTimeout(r, 1000));
  }
  return false;
}

// ── Yardımcı: HTTP GET + JSON parse (yerel klasör köprüsü için) ─────────
async function httpGetJson(url, timeoutMs = 20000) {
  const apiKey = apiKeyFromUrl(url);
  const headers = apiKey ? { "x-api-key": apiKey } : {};
  let res;
  try {
    res = await net.fetch(url, { headers, signal: AbortSignal.timeout(timeoutMs) });
  } catch (e) {
    throw new Error(e.message || `Bağlantı hatası: ${url}`);
  }
  if (res.status !== 200) {
    res.body?.cancel?.().catch(() => {});
    throw new Error(`HTTP ${res.status}: ${url}`);
  }
  return res.json();
}

// ── Yükleme penceresi ───────────────────────────────────────────────────
function createLoadingWindow() {
  loadWin = new BrowserWindow({
    width: 460, height: 440, resizable: false,
    backgroundColor: "#0d1117",
    titleBarStyle: "hidden",
    titleBarOverlay: { color: "#0d1117", symbolColor: "#484f58", height: 32 },
    webPreferences: { nodeIntegration: false, contextIsolation: true,
      preload: path.join(__dirname, "preload.js") },
  });
  loadWin.loadFile(path.join(__dirname, "loading.html"));
}

function sendLoadingStep(step, done = false) {
  if (!loadWin || loadWin.isDestroyed()) return;
  loadWin.webContents.executeJavaScript(
    `window.dispatchEvent(new CustomEvent("swarm-step", { detail: ${JSON.stringify({ step, done })} }))`
  ).catch(() => {});
}

function sendLoadingStatus(message) {
  if (!loadWin || loadWin.isDestroyed()) return;
  loadWin.webContents.executeJavaScript(
    `window.dispatchEvent(new CustomEvent("swarm-status", { detail: ${JSON.stringify({ message })} }))`
  ).catch(() => {});
}

function sendLoadingError(message) {
  if (!loadWin || loadWin.isDestroyed()) return;
  loadWin.webContents.executeJavaScript(
    `window.dispatchEvent(new CustomEvent("swarm-error", { detail: ${JSON.stringify({ message })} }))`
  ).catch(() => {});
}

// ── Ana UI penceresi ────────────────────────────────────────────────────
function createMainWindow(url) {
  configureUpdateFeed(url);
  checkForUpdatesQuietly();
  mainWindow = new BrowserWindow({
    width: 1400, height: 900, minWidth: 1024, minHeight: 600,
    backgroundColor: "#090b10",
    titleBarStyle: "hidden",
    titleBarOverlay: { color: "#0f1219", symbolColor: "#94a3b8", height: 32 },
    webPreferences: { nodeIntegration: false, contextIsolation: true,
      preload: path.join(__dirname, "preload.js") },
    show: false,
  });
  let shown = false;
  const revealMainWindow = () => {
    if (shown || !mainWindow || mainWindow.isDestroyed()) return;
    shown = true;
    mainWindow.show();
    if (loadWin && !loadWin.isDestroyed()) loadWin.close();
  };

  let loadRetries = 0;
  let blankRetries = 0;
  mainWindow.webContents.on("did-fail-load", (_e, code) => {
    if (code === -3 || loadRetries >= 3) return;
    loadRetries += 1;
    setTimeout(() => {
      if (mainWindow && !mainWindow.isDestroyed()) mainWindow.loadURL(url);
    }, 1500);
  });
  mainWindow.webContents.on("did-finish-load", () => {
    // React #root gerçekten dolana kadar pencereyi gösterme — sıfır siyah ekran!
    const started = Date.now();
    const pollRendered = async () => {
      if (shown || !mainWindow || mainWindow.isDestroyed()) return;
      try {
        const rendered = await mainWindow.webContents.executeJavaScript(
          "Boolean(document.getElementById('root') && document.getElementById('root').childElementCount > 0)"
        );
        if (rendered) {
          revealMainWindow();
          return;
        }
      } catch { /* ignore */ }
      if (Date.now() - started < 4500) {
        setTimeout(pollRendered, 150);
      } else if (blankRetries < 2) {
        blankRetries += 1;
        mainWindow.webContents.reloadIgnoringCache();
      } else {
        revealMainWindow();
      }
    };
    setTimeout(pollRendered, 120);
  });
  mainWindow.loadURL(url);
  // Güvenlik fallback'i: 12 sn içinde hiçbir şey olmazsa pencereyi yine de göster.
  setTimeout(revealMainWindow, 12000);
  mainWindow.webContents.setWindowOpenHandler(({ url: u }) => {
    shell.openExternal(u); return { action: "deny" };
  });
}

// ── Kurulum penceresi (ilk çalıştırma) ─────────────────────────────────
function createSetupWindow() {
  const win = new BrowserWindow({
    width: 520, height: 380, resizable: false,
    backgroundColor: "#0d1117",
    titleBarStyle: "hidden",
    titleBarOverlay: { color: "#161b22", symbolColor: "#8b949e", height: 32 },
    webPreferences: { nodeIntegration: false, contextIsolation: true,
      preload: path.join(__dirname, "preload.js") },
  });
  win.loadFile(path.join(__dirname, "setup.html"));
}

// ── Direkt URL bağlantısı (API key yok, pod zaten elle/harici yönetiliyor) ──
async function connectDirectByUrl(url, setupWin) {
  const healthy = await httpGet(healthUrl(url)) || await httpGet(url);
  if (!healthy) {
    return { ok: false, error: "Sunucuya ulaşılamadı. Pod açık mı ve adres doğru mu kontrol et." };
  }
  const connectUrl = withApiKey(url, cfg.backendApiKey);
  cfg.runpodUrl = connectUrl;
  saveConfig(cfg);
  createMainWindow(connectUrl);
  if (setupWin && !setupWin.isDestroyed()) setupWin.close();
  return { ok: true };
}

// ── Auto-Wake ana akışı ─────────────────────────────────────────────────
// Aynı anda sadece tek bir Auto-Wake denemesi çalışabilir — kullanıcı hata
// ekranında "Yeniden Dene"ye art arda ne kadar basarsa bassın (buton hiç
// kilitlenmez/disable olmaz), ikinci bir deneme zaten devam eden deneme
// bitene kadar yok sayılır. Bu, RunPod Maliyet Anayasası'nın "tek pod/tek
// GPU" kuralını korur — spam-click asla paralel createPod çağrısı başlatmaz.
let autoWakeInFlight = false;

async function autoWakeAndConnect(onRetry = false) {
  if (autoWakeInFlight) return;
  autoWakeInFlight = true;
  if (!onRetry) createLoadingWindow();

  try {
    const { runpodApiKey, volumeId, runpodUrl } = cfg;

    // API key yoksa ama kayıtlı URL varsa → direkt o URL'e bağlanmayı dene (loading ekranı üzerinden)
    if (!runpodApiKey) {
      if (runpodUrl) {
        try {
          sendLoadingStep("connect");
          const healthy = await waitForHealth(runpodUrl, "Sunucuya bağlanılıyor");
          if (healthy) {
            sendLoadingStep("connect", true);
            createMainWindow(withApiKey(runpodUrl, cfg.backendApiKey));
            return;
          }
        } catch { /* aşağıda kurulum ekranına düşülecek */ }
      }
      if (loadWin && !loadWin.isDestroyed()) loadWin.close();
      createSetupWindow();
      return;
    }

    // Backend API Key hiç girilmediyse (sıfır-ayar), uygulama kendisi üretir
    // ve kalıcı olarak config.json'a yazar — kullanıcı tek karakter key
    // girmeden pod ile masaüstü istemci her zaman aynı anahtarı kullanır.
    if (!cfg.backendApiKey) {
      cfg.backendApiKey = crypto.randomBytes(32).toString("hex");
      saveConfig(cfg);
    }

    try {
      // Adım 1: Pod başlat
      sendLoadingStep("pod");
      podId = await ensurePodRunning(
        runpodApiKey,
        volumeId,
        START_CMD,
        (msg) => sendLoadingStatus(msg),
        cfg.backendApiKey
      );
      // Mert'in canlı bulgusu: `cfg.runpodUrl || ...üret` burada yanlıştı —
      // ensurePodRunning() GPU kapasitesi/EXITED pod gibi nedenlerle YENİ bir
      // podId döndürebilir (eski pod artık yok), ama kayıtlı eski cfg.runpodUrl
      // hâlâ ESKİ (artık ölü) podId'nin adresini taşıyordu ve öncelik ona
      // veriliyordu — bu yüzden backend'e hiç ulaşılamıyor/404 alınıyordu.
      // Bu akış (ensurePodRunning çağrıldı) zaten pod yönetimini App'e
      // bırakmış demektir — dönen podId her zaman otoriter kabul edilir,
      // eski cfg.runpodUrl burada asla kullanılmaz, üzerine hemen yazılır.
      cfg.podId = podId;
      cfg.runpodUrl = `https://${podId}-${BACKEND_PORT}.proxy.runpod.net`;
      saveConfig(cfg);
      sendLoadingStep("pod", true);

      const backendUrl = cfg.runpodUrl;

      // Adım 2: vLLM + backend hazır olana kadar bekle
      sendLoadingStep("vllm");
      sendLoadingStatus("vLLM + 12 ajan başlatılıyor (1-3 dakika)…");
      const healthy = await waitForHealth(backendUrl, "Sunucu /health kontrol ediliyor");
      if (!healthy) throw new Error("Sunucu 5 dakika içinde yanıt vermedi. Pod loglarını kontrol edin.");
      sendLoadingStep("vllm", true);

      // Adım 3: Bağlan
      sendLoadingStep("connect");
      sendLoadingStatus("Bağlanıyor…");
      const connectUrl = withApiKey(backendUrl, cfg.backendApiKey);
      cfg.runpodUrl = connectUrl;
      saveConfig(cfg);

      await new Promise(r => setTimeout(r, 800));
      sendLoadingStep("connect", true);
      createMainWindow(connectUrl);

    } catch (err) {
      sendLoadingError(err.message || String(err));
    }
  } finally {
    autoWakeInFlight = false;
  }
}

// ── Auto-Sleep: kapanışta pod durdur ───────────────────────────────────
async function handleQuit(stopPodOnClose) {
  if (!stopPodOnClose || !podId || !cfg.runpodApiKey) return;
  try {
    await stopPod(cfg.runpodApiKey, podId);
    console.log(`[auto-sleep] Pod ${podId} durduruldu.`);
  } catch (e) {
    console.error("[auto-sleep] Pod durdurulamadı:", e.message);
  }
}

// ── App olayları ────────────────────────────────────────────────────────
app.whenReady().then(() => {
  checkForUpdatesQuietly();
  setInterval(checkForUpdatesQuietly, UPDATE_CHECK_INTERVAL_MS);
  autoWakeAndConnect();
});

app.on("before-quit", async (e) => {
  if (isQuitting) return;
  isQuitting = true;
  e.preventDefault();
  await handleQuit(cfg.stopOnClose !== false);
  app.exit(0);
});

app.on("window-all-closed", () => {
  if (process.platform !== "darwin") app.quit();
});

// ── IPC ─────────────────────────────────────────────────────────────────
ipcMain.handle("get-config", () => ({
  ...cfg,
  runpodApiKey:  cfg.runpodApiKey  ? "***" : "",  // token'ları renderer'a verme
  backendApiKey: cfg.backendApiKey ? "***" : "",
}));

ipcMain.handle("save-settings", (_, data) => {
  if (data.runpodApiKey && data.runpodApiKey !== "***") cfg.runpodApiKey = data.runpodApiKey;
  let reconnectNeeded = false;
  if (data.backendApiKey && data.backendApiKey !== "***") {
    cfg.backendApiKey = data.backendApiKey;
    if (cfg.runpodUrl) {
      cfg.runpodUrl = withApiKey(cfg.runpodUrl, cfg.backendApiKey);
      reconnectNeeded = true;
    }
  }
  if (data.volumeId)   cfg.volumeId   = data.volumeId;
  if (data.runpodUrl)  cfg.runpodUrl  = data.runpodUrl;
  if (typeof data.stopOnClose === "boolean") cfg.stopOnClose = data.stopOnClose;
  if (typeof data.fullAutonomy === "boolean") cfg.fullAutonomy = data.fullAutonomy;
  saveConfig(cfg);
  // Ana pencere zaten açıksa, yeni anahtarın hemen etkili olması için
  // sayfayı güncel URL'le yeniden yükle (kullanıcı uygulamayı yeniden
  // başlatmak zorunda kalmaz).
  if (reconnectNeeded && mainWindow && !mainWindow.isDestroyed()) {
    mainWindow.loadURL(cfg.runpodUrl);
  }
  return { ok: true };
});

ipcMain.handle("connect", async (event, payload) => {
  // setup.html bare bir URL string gönderiyor; eski API (obje) de desteklensin.
  const isPlainUrl = typeof payload === "string";
  const url = isPlainUrl ? payload : payload?.runpodUrl;
  const apiKey = isPlainUrl ? undefined : payload?.apiKey;
  const volumeId = isPlainUrl ? undefined : payload?.volumeId;
  const backendApiKey = isPlainUrl ? undefined : payload?.backendApiKey;

  if (apiKey)        cfg.runpodApiKey  = apiKey;
  if (volumeId)       cfg.volumeId     = volumeId;
  if (backendApiKey)  cfg.backendApiKey = backendApiKey;

  if (apiKey) {
    // API key verildi: tam Auto-Wake akışını kullan (pod yönetimi dahil).
    if (url) cfg.runpodUrl = url;
    saveConfig(cfg);
    await autoWakeAndConnect(true);
    return { ok: true };
  }

  // API key yok, sadece URL verildi: doğrudan bağlan, yeni pencere açma.
  if (!url) return { ok: false, error: "URL boş olamaz." };
  const setupWin = BrowserWindow.getFocusedWindow();
  return await connectDirectByUrl(url, setupWin);
});

ipcMain.handle("retry", (event, payload) => {
  const newRunpodApiKey = payload?.runpodApiKey;
  if (newRunpodApiKey) cfg.runpodApiKey = newRunpodApiKey;
  saveConfig(cfg);
  return autoWakeAndConnect(true);
});
ipcMain.on("open-external", (_, url) => shell.openExternal(url));

// ── Yerel Klasör Köprüsü ("📥 Projeyi PC'ye Kaydet" / "📂 Klasörü Aç") ──
// Ağır GPU/derleme işleri burada YOK — sadece RunPod'daki proje dosyalarının
// kullanıcının seçtiği yerel klasöre kopyalanması. Her yazım `resolveSafe`
// (backend/tools/sandbox.py'deki resolve()+relative_to() deseninin JS
// mirror'u, bkz. sync_guard.js) ile hedef klasör dışına çıkamayacak şekilde
// doğrulanır.

ipcMain.handle("select-target-folder", async () => {
  const win = BrowserWindow.getFocusedWindow() || mainWindow;
  const result = await dialog.showOpenDialog(win, {
    title: "Hedef Yerel Klasör Seç",
    properties: ["openDirectory", "createDirectory"],
  });
  if (result.canceled || !result.filePaths[0]) return { ok: false, canceled: true };
  cfg.lastSyncFolder = result.filePaths[0];
  saveConfig(cfg);
  return { ok: true, folder: cfg.lastSyncFolder };
});

ipcMain.handle("save-project-to-folder", async (_event, folderArg) => {
  const targetFolder = folderArg || cfg.lastSyncFolder;
  if (!targetFolder) return { ok: false, error: "Önce bir hedef klasör seçin." };
  if (!cfg.runpodUrl) return { ok: false, error: "Backend'e bağlı değil." };

  const rootAbs = path.resolve(targetFolder);
  try {
    fs.mkdirSync(rootAbs, { recursive: true });
    const listing = await httpGetJson(urlWithPath(cfg.runpodUrl, "/api/project/files"));
    const files = Array.isArray(listing?.files) ? listing.files : [];
    let saved = 0;
    let skipped = 0;
    for (const relPath of files) {
      const dest = resolveSafe(rootAbs, relPath);
      if (!dest) { skipped++; continue; }
      let fileRes;
      try {
        fileRes = await httpGetJson(urlWithPath(cfg.runpodUrl, `/api/project/file?path=${encodeURIComponent(relPath)}`));
      } catch {
        skipped++;
        continue;
      }
      if (!fileRes?.content_b64) { skipped++; continue; }
      fs.mkdirSync(path.dirname(dest), { recursive: true });
      fs.writeFileSync(dest, Buffer.from(fileRes.content_b64, "base64"));
      saved++;
    }
    cfg.lastSyncFolder = targetFolder;
    saveConfig(cfg);
    return { ok: true, saved, skipped, total: files.length, folder: targetFolder };
  } catch (e) {
    return { ok: false, error: e.message || String(e) };
  }
});

ipcMain.handle("open-target-folder", async () => {
  if (!cfg.lastSyncFolder) return { ok: false, error: "Henüz kaydedilmiş bir klasör yok." };
  const errorMsg = await shell.openPath(cfg.lastSyncFolder);
  if (errorMsg) return { ok: false, error: errorMsg };
  return { ok: true };
});

// ── Yerel Yürütme Köprüsü (Tam Otonom Mod) — bkz. CLAUDE.md §1b ────────
// Backend'den local_exec_request alan renderer (useSwarm.js), gerçek
// işlemi KENDİSİ yapmaz — bu IPC ile ana sürece (Node entegrasyonu olan
// taraf) devreder. "Tam Otonom Mod" anahtarı KAPALIYSA (mert'in tercihi),
// köprü tamamen devre dışı — per-call onay EKLENMEZ, sadece açık/kapalı.
ipcMain.handle("local-exec", async (_event, request) => {
  if (!cfg.fullAutonomy) {
    return { ok: false, error: "Tam Otonom Mod kapalı — yerel yürütme köprüsü devre dışı." };
  }
  return executeLocal(request || {});
});
