const test = require("node:test");
const assert = require("node:assert/strict");
const { apiKeyFromUrl, backendUrl } = require("../src/main/backend_url");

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
