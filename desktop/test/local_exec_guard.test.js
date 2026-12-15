const test = require("node:test");
const assert = require("node:assert");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const { isWithin, realpathAllowMissing, assertAllowedPath } = require("../src/main/local_exec_guard");

test("isWithin: kök kendisi ve gerçek alt yollar kabul edilir", () => {
  assert.ok(isWithin("/a/b", "/a/b"));
  assert.ok(isWithin("/a/b/c", "/a/b"));
  assert.ok(!isWithin("/a/other", "/a/b"));
  assert.ok(!isWithin("/a/bx", "/a/b")); // prefix-bypass yok ("/a/b" + "x" kökün dışı)
});

test("realpathAllowMissing: var olan dosya için gerçek fs.realpathSync.native ile aynı sonucu verir", () => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), "local-exec-"));
  const file = path.join(dir, "mevcut.txt");
  fs.writeFileSync(file, "merhaba");
  assert.strictEqual(realpathAllowMissing(file), fs.realpathSync.native(file));
});

test("realpathAllowMissing: henüz var olmayan derin bir yol, en yakın var olan atadan çözülür", () => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), "local-exec-"));
  const target = path.join(dir, "yeni", "alt", "dosya.txt");
  const result = realpathAllowMissing(target);
  assert.strictEqual(result, path.join(fs.realpathSync.native(dir), "yeni", "alt", "dosya.txt"));
});

test("assertAllowedPath: yasak kök altındaki bir yol reddedilir", () => {
  const fakeWindows = fs.mkdtempSync(path.join(os.tmpdir(), "fake-windows-"));
  const target = path.join(fakeWindows, "System32", "config.sys");
  assert.throws(
    () => assertAllowedPath(target, { forbiddenRoot: fakeWindows }),
    /Erişim reddedildi/
  );
});

test("assertAllowedPath: yasak kök dışındaki bir yol kabul edilir ve canonical yolu döner", () => {
  const fakeWindows = fs.mkdtempSync(path.join(os.tmpdir(), "fake-windows-"));
  const userDir = fs.mkdtempSync(path.join(os.tmpdir(), "fake-desktop-"));
  const target = path.join(userDir, "proje", "dosya.txt");
  const real = assertAllowedPath(target, { forbiddenRoot: fakeWindows });
  assert.strictEqual(real, path.join(fs.realpathSync.native(userDir), "proje", "dosya.txt"));
});

// Y2'nin uyarısı: düz string prefix kontrolü symlink/junction ile bypass
// edilebilir. Bu test TAM OLARAK o senaryoyu kurar: kullanıcının normalde
// serbest olan bir klasörünün İÇİNDE, yasak köke (fake "System32") işaret
// eden bir symlink oluşturulur. assertAllowedPath, symlink'in GÖRÜNÜŞTEKİ
// (yasak kök dışındaki) konumuna değil, çözülmüş GERÇEK hedefine bakmalı
// ve reddetmelidir.
test("assertAllowedPath: kullanıcı klasöründeki bir symlink ile yasak köke yönlendirme REDDEDİLİR (bypass denemesi)", () => {
  const fakeWindows = fs.mkdtempSync(path.join(os.tmpdir(), "fake-windows-"));
  const forbiddenFile = path.join(fakeWindows, "System32", "secret.dll");
  fs.mkdirSync(path.dirname(forbiddenFile), { recursive: true });
  fs.writeFileSync(forbiddenFile, "gizli-sistem-dosyasi");

  const userDir = fs.mkdtempSync(path.join(os.tmpdir(), "fake-desktop-"));
  const symlinkPath = path.join(userDir, "masum-gorunen-link.dll");
  fs.symlinkSync(forbiddenFile, symlinkPath);

  // Saf string prefix kontrolü burada YANLIŞLIKLA geçerdi (symlinkPath
  // userDir altında, yasak kökün dışında görünüyor) — assertAllowedPath
  // bunu canonicalize edip gerçek (yasak) hedefi görmeli ve reddetmeli.
  assert.throws(
    () => assertAllowedPath(symlinkPath, { forbiddenRoot: fakeWindows }),
    /Erişim reddedildi/
  );
});

test("assertAllowedPath: bir ÜST dizini yasak köke symlink'le yönlendirilmiş, henüz var olmayan bir dosya da REDDEDİLİR", () => {
  const fakeWindows = fs.mkdtempSync(path.join(os.tmpdir(), "fake-windows-"));
  const userDir = fs.mkdtempSync(path.join(os.tmpdir(), "fake-desktop-"));
  // userDir/sistem-gibi-gorunen -> fakeWindows (dizin symlink'i / junction benzeri)
  const dirSymlink = path.join(userDir, "sistem-gibi-gorunen");
  fs.symlinkSync(fakeWindows, dirSymlink, "dir");

  // Bu dosya HENÜZ YOK (ör. yeni bir yazma isteği) ama ebeveyni (dirSymlink)
  // gerçekte yasak köke işaret ediyor — realpathAllowMissing'in "en yakın
  // var olan ata" mantığı bunu yakalamalı.
  const newFileThroughSymlink = path.join(dirSymlink, "yeni-dosya.txt");
  assert.throws(
    () => assertAllowedPath(newFileThroughSymlink, { forbiddenRoot: fakeWindows }),
    /Erişim reddedildi/
  );
});
