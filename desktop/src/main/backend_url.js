"use strict";

// Backend fail-closed (bkz. backend/api/auth.py): /api/* korumalı uçlara
// x-api-key olmadan 401/503 döner. Anahtar, kullanıcının MertSwarm.exe'ye
// girdiği URL'in ?api_key=... parçasından okunur — frontend/src/hooks'taki
// useSwarm.js/useModels.js ile aynı sırrı (RunPod proxy URL'i) kullanır.
// Electron bağımlılığı yok, doğrudan node:test ile test edilebilir.

function apiKeyFromUrl(urlStr) {
  try { return new URL(urlStr).searchParams.get("api_key") || ""; }
  catch { return ""; }
}

// cfg.runpodUrl ?api_key=... içerebilir — doğrudan string birleştirme
// (`${cfg.runpodUrl}/api/...`) sorgu dizisini bozar (".../port?api_key=x/api/...").
// Bu yardımcı path'i doğru yere (sorgu dizisinden önce) ekler, api_key'i korur.
function backendUrl(baseUrl, pathAndQuery) {
  const base = new URL(baseUrl);
  const extra = new URL(pathAndQuery, "http://_placeholder_");
  const out = new URL(base.origin + extra.pathname + extra.search);
  const apiKey = base.searchParams.get("api_key");
  if (apiKey && !out.searchParams.has("api_key")) out.searchParams.set("api_key", apiKey);
  return out.toString();
}

// Kullanıcının Ayarlar'da girdiği Backend API Key'i bir backend URL'ine
// ?api_key=... olarak gömer — autoWakeAndConnect()'in ürettiği (podId+port'tan,
// hiç api_key taşımayan) URL'e anahtarı eklemek, ya da Ayarlar'dan girilen
// yeni bir anahtarla eskisinin üzerine yazmak için. apiKey boşsa URL'e
// dokunulmaz (zaten taşıdığı api_key varsa — varsa — o korunur).
function withApiKey(urlStr, apiKey) {
  if (!apiKey) return urlStr;
  const u = new URL(urlStr);
  u.searchParams.set("api_key", apiKey);
  return u.toString();
}

// Mert'in canlı bulgusu: main.js'de `${url}/health` düz string birleştirmesi
// kullanılıyordu — url (withApiKey ile üretilen connectUrl) bir ?api_key=...
// sorgu dizisi taşıyorsa, bu ".../?api_key=xxx/health" gibi YANLIŞ bir path
// üretip sürekli HTTP 404 döndürüyordu. healthUrl() aynı backendUrl()
// mantığını kullanarak her zaman doğru host + "/health" path'ini üretir —
// query string varsa (zararsızca) korunur, bozulmaz.
function healthUrl(urlStr) {
  return backendUrl(urlStr, "/health");
}

module.exports = { apiKeyFromUrl, backendUrl, withApiKey, healthUrl };
