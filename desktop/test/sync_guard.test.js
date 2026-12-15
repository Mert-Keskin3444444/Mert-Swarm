const test = require("node:test");
const assert = require("node:assert/strict");
const path = require("node:path");
const { isWithin, resolveSafe } = require("../src/main/sync_guard");

test("isWithin: root'un kendisi true döner", () => {
  const root = path.resolve("/tmp/work");
  assert.equal(isWithin(root, root), true);
});

test("isWithin: root altındaki bir alt yol true döner", () => {
  const root = path.resolve("/tmp/work");
  assert.equal(isWithin(path.join(root, "src", "main.js"), root), true);
});

test("isWithin: root dışına çıkan bir yol false döner", () => {
  const root = path.resolve("/tmp/work");
  assert.equal(isWithin(path.resolve("/tmp/other"), root), false);
});

test("isWithin: root adını önek olarak paylaşan kardeş dizin false döner (prefix-bypass yok)", () => {
  const root = path.resolve("/tmp/work");
  const sibling = path.resolve("/tmp/work-evil/secret.txt");
  assert.equal(isWithin(sibling, root), false);
});

test("resolveSafe: normal göreli yol doğru şekilde çözülür", () => {
  const root = path.resolve("/tmp/work");
  const result = resolveSafe(root, path.join("src", "main.py"));
  assert.equal(result, path.join(root, "src", "main.py"));
});

test("resolveSafe: path-traversal (../../) null döner", () => {
  const root = path.resolve("/tmp/work");
  assert.equal(resolveSafe(root, "../../etc/passwd"), null);
});

test("resolveSafe: mutlak yol verilse bile root dışındaysa null döner", () => {
  const root = path.resolve("/tmp/work");
  assert.equal(resolveSafe(root, "/etc/passwd"), null);
});

test("resolveSafe: iç içe .. ile root'tan çıkıp tekrar giren yol yine root altında kabul edilir", () => {
  const root = path.resolve("/tmp/work");
  const result = resolveSafe(root, path.join("a", "..", "b.txt"));
  assert.equal(result, path.join(root, "b.txt"));
});
