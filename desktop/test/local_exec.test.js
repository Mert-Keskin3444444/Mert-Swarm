const test = require("node:test");
const assert = require("node:assert");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");

const tmpAuditDir = fs.mkdtempSync(path.join(os.tmpdir(), "local-exec-audit-"));
process.env.MERT_SWARM_AUDIT_DIR = tmpAuditDir;
// local_exec_guard'ın gerçek process.env.WINDIR/SystemRoot'u kullanmaması
// için bu testler forbiddenRoot'u hiç kullanmayan, kullanıcı klasörü
// benzeri bir alanda çalışır (bu sandbox Linux olduğundan zaten gerçek
// bir "C:\Windows" yok — symlink/sistem-dizini senaryoları
// local_exec_guard.test.js'te ayrıca, parametrik forbiddenRoot ile test edilir).
const { executeLocal, auditLogPath } = require("../src/main/local_exec");

function readAuditEntries() {
  const raw = fs.readFileSync(auditLogPath(), "utf8");
  return raw.trim().split("\n").filter(Boolean).map((l) => JSON.parse(l));
}

test("fs_write + fs_read roundtrip", async () => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), "local-exec-data-"));
  const target = path.join(dir, "notlar.txt");
  const contentB64 = Buffer.from("merhaba dünya", "utf8").toString("base64");

  const writeRes = await executeLocal({ op: "fs_write", path: target, content_b64: contentB64 });
  assert.ok(writeRes.ok, JSON.stringify(writeRes));

  const readRes = await executeLocal({ op: "fs_read", path: target });
  assert.ok(readRes.ok);
  assert.strictEqual(Buffer.from(readRes.data.content_b64, "base64").toString("utf8"), "merhaba dünya");
});

test("fs_write: var olmayan alt dizinleri otomatik oluşturur", async () => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), "local-exec-data-"));
  const target = path.join(dir, "alt", "dizin", "dosya.txt");
  const res = await executeLocal({ op: "fs_write", path: target, content_b64: Buffer.from("x").toString("base64") });
  assert.ok(res.ok);
  assert.ok(fs.existsSync(target));
});

test("fs_delete: dosyayı siler", async () => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), "local-exec-data-"));
  const target = path.join(dir, "silinecek.txt");
  fs.writeFileSync(target, "x");
  const res = await executeLocal({ op: "fs_delete", path: target });
  assert.ok(res.ok);
  assert.ok(!fs.existsSync(target));
});

test("fs_read: var olmayan dosya için ok:false döner (throw etmez)", async () => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), "local-exec-data-"));
  const res = await executeLocal({ op: "fs_read", path: path.join(dir, "yok.txt") });
  assert.strictEqual(res.ok, false);
  assert.ok(res.error);
});

test("run_command: stdout/exit_code doğru dönüyor", async () => {
  const res = await executeLocal({ op: "run_command", command: "echo merhaba" });
  assert.ok(res.ok, JSON.stringify(res));
  assert.strictEqual(res.data.exit_code, 0);
  assert.ok(res.data.stdout.includes("merhaba"));
});

test("run_command: başarısız komut exit_code'u ile birlikte ok:true döner (komut çalıştı, sıfırdan farklı döndü)", async () => {
  const res = await executeLocal({ op: "run_command", command: "exit 7" });
  assert.ok(res.ok);
  assert.strictEqual(res.data.exit_code, 7);
});

test("bilinmeyen işlem reddedilir", async () => {
  const res = await executeLocal({ op: "fs_teleport", path: "/tmp/x" });
  assert.strictEqual(res.ok, false);
  assert.match(res.error, /Bilinmeyen işlem/);
});

test("her çağrı (başarılı ve başarısız) audit log'a yazılır", async () => {
  const before = fs.existsSync(auditLogPath()) ? readAuditEntries().length : 0;
  await executeLocal({ op: "run_command", command: "echo audit-testi" });
  await executeLocal({ op: "fs_read", path: "/kesinlikle/yok/olmayan/dosya.txt" });
  const entries = readAuditEntries();
  assert.strictEqual(entries.length, before + 2);
  assert.ok(entries[entries.length - 2].ok === true);
  assert.ok(entries[entries.length - 1].ok === false);
  assert.ok(entries[entries.length - 1].ts);
});
