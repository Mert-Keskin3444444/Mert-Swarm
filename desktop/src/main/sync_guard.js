/**
 * Yerel klasör köprüsü — path-traversal koruması (Electron/Node.js tarafı).
 *
 * backend/tools/sandbox.py'deki `_is_within` (resolve() + relative_to() deseni)
 * ile BİREBİR AYNI MANTIK — iki dil arasında kod paylaşılamadığı için burada
 * JS olarak mirror'lanır, farklı/daha zayıf bir kontrol yazılmaz.
 */
const path = require("path");

/** target (mutlak), root'un (mutlak) kendisi ya da gerçek bir alt yolu mu? */
function isWithin(targetAbs, rootAbs) {
  const rel = path.relative(rootAbs, targetAbs);
  return rel === "" || (!rel.startsWith("..") && !path.isAbsolute(rel));
}

/**
 * `relPath`'i `rootAbs` altına güvenli şekilde çözer.
 * Sonuç root dışına çıkıyorsa (ör. "../../etc/passwd") null döner.
 */
function resolveSafe(rootAbs, relPath) {
  const root = path.resolve(rootAbs);
  const target = path.resolve(root, relPath);
  return isWithin(target, root) ? target : null;
}

module.exports = { isWithin, resolveSafe };
