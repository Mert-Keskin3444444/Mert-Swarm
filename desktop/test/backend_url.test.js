const test = require("node:test");
const assert = require("node:assert/strict");
const { apiKeyFromUrl, backendUrl, withApiKey, healthUrl } = require("../src/main/backend_url");

test("apiKeyFromUrl: ?api_key= varsa döner", () => {
  assert.equal(apiKeyFromUrl("https://pod-7779.proxy.runpod.net/?api_key=sirli123"), "sirli123");
});

test("apiKeyFromUrl: api_key yoksa boş string döner", () => {
  assert.equal(apiKeyFromUrl("https://pod-7779.proxy.runpod.net/"), "");
});

test("apiKeyFromUrl: geçersiz URL'de boş string döner", () => {
  assert.equal(apiKeyFromUrl("not a url"), "");
});

test("backendUrl: api_key'siz base + path -> sadece path eklenir", () => {
  assert.equal(
    backendUrl("https://pod-7779.proxy.runpod.net", "/api/project/files"),
    "https://pod-7779.proxy.runpod.net/api/project/files"
  );
});

test("backendUrl: api_key'li base -> sorgu dizisi korunur, path doğru yere eklenir", () => {
  const result = backendUrl("https://pod-7779.proxy.runpod.net/?api_key=sirli123", "/api/project/files");
  assert.equal(result, "https://pod-7779.proxy.runpod.net/api/project/files?api_key=sirli123");
});

test("backendUrl: path kendi query string'i taşıyorsa (örn. ?path=...) ikisi birleşir", () => {
  const result = backendUrl(
    "https://pod-7779.proxy.runpod.net/?api_key=sirli123",
    "/api/project/file?path=src%2Fmain.py"
  );
  const parsed = new URL(result);
  assert.equal(parsed.pathname, "/api/project/file");
  assert.equal(parsed.searchParams.get("path"), "src/main.py");
  assert.equal(parsed.searchParams.get("api_key"), "sirli123");
});

test("backendUrl: eski davranıştaki bozuk birleşme artık oluşmaz", () => {
  // Eski kod `${cfg.runpodUrl}/api/project/files` yapıyordu: base ?api_key=...
  // içeriyorsa sonuç "...?api_key=x/api/project/files" gibi bozuk oluyordu.
  const result = backendUrl("https://pod-7779.proxy.runpod.net/?api_key=sirli123", "/api/project/files");
  assert.ok(!result.includes("api_key=sirli123/api"));
});

test("withApiKey: anahtar boşsa URL değişmeden döner", () => {
  assert.equal(withApiKey("https://pod-7779.proxy.runpod.net/", ""), "https://pod-7779.proxy.runpod.net/");
});

test("withApiKey: api_key taşımayan URL'e eklenir", () => {
  const result = withApiKey("https://pod-7779.proxy.runpod.net/", "sirli123");
  assert.equal(new URL(result).searchParams.get("api_key"), "sirli123");
});

test("withApiKey: eski api_key'in üzerine yeni değer yazılır (Ayarlar'dan güncelleme)", () => {
  const result = withApiKey("https://pod-7779.proxy.runpod.net/?api_key=eski", "yeni456");
  assert.equal(new URL(result).searchParams.get("api_key"), "yeni456");
});

// Mert'in canlı bulgusu: main.js'de waitForHealth/httpGet içinde `${url}/health`
// düz string birleştirmesi kullanılıyordu — url bir ?api_key=... sorgu dizisi
// taşıyorsa (withApiKey ile üretilen connectUrl tam olarak böyle), bu
// ".../?api_key=xxx/health" gibi YANLIŞ bir path üretip sürekli HTTP 404
// döndürüyordu. healthUrl() her zaman doğru host + "/health" path'ini üretir.
test("healthUrl: ?api_key= taşıyan URL'de doğru host + /health path'i üretilir (eski 404 bug'ı)", () => {
  const result = healthUrl("https://pod-7779.proxy.runpod.net/?api_key=abc");
  const parsed = new URL(result);
  assert.equal(parsed.origin, "https://pod-7779.proxy.runpod.net");
  assert.equal(parsed.pathname, "/health");
});

test("healthUrl: trailing slash'lı URL'de de /health path'i bozulmaz", () => {
  const result = healthUrl("https://pod-7779.proxy.runpod.net/");
  assert.equal(new URL(result).pathname, "/health");
});

test("healthUrl: eski bozuk birleşme (api_key'in ardına /health eklenmesi) artık oluşmaz", () => {
  // Eski kod `${url}/health` yapıyordu: url ?api_key=abc taşıyorsa sonuç
  // ".../?api_key=abc/health" gibi bozuk oluyor ve backend HTTP 404 dönüyordu.
  const result = healthUrl("https://pod-7779.proxy.runpod.net/?api_key=abc");
  assert.ok(!result.includes("api_key=abc/health"));
});
