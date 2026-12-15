/**
 * Yerel Yürütme Köprüsü — tek güvenlik sınırı (bkz. CLAUDE.md §1b).
 *
 * Mert'in açık isteği: kendi Windows PC'sinde dosya oku/yaz/düzenle/sil +
 * terminal komutu TAM serbest, tek sınır Windows sistem çekirdeği
 * (C:\Windows, System32 dahil). Per-call onay YOK.
 *
 * Y2'nin uyarısı: düz string prefix kontrolü ("startsWith('C:\\Windows')")
 * YETERSİZ — symlink/junction/8.3 kısa ad (ör. "C:\PROGRA~1") ile bypass
 * edilebilir. Bu yüzden: ÖNCE canonicalize (fs.realpathSync.native — tüm
 * symlink/junction/kısa ad zincirini gerçek yola çözer), SONRA canonical
 * path'in yasak kök altında olup olmadığı kontrol edilir.
 *
 * Hedef henüz yoksa (ör. yeni dosya yazımı) realpathSync doğrudan ENOENT
 * atar — bu durumda var olan en yakın ÜST dizin canonicalize edilir (o da
 * bir symlink/junction olabilir) ve eksik parçalar (henüz yok, dolayısıyla
 * symlink de olamaz) üzerine eklenir.
 */
const fs = require("fs");
const path = require("path");

function defaultForbiddenRoot() {
  return process.env.WINDIR || process.env.SystemRoot || "C:\\Windows";
}

/** target (mutlak), root'un (mutlak) kendisi ya da gerçek bir alt yolu mu? */
function isWithin(targetAbs, rootAbs) {
  const rel = path.relative(rootAbs, targetAbs);
  return rel === "" || (!rel.startsWith("..") && !path.isAbsolute(rel));
}

/**
 * `targetPath`'i gerçek (symlink/junction/kısa ad çözülmüş) mutlak yoluna
 * çevirir. Yol (ya da onun bir üst parçası) henüz yoksa, var olan en yakın
 * atayı çözüp eksik parçaları üzerine ekler — hiçbir zaman normal
 * path.resolve()'a sessizce düşmez.
 */
function realpathAllowMissing(targetPath) {
  const abs = path.resolve(targetPath);
  const missingParts = [];
  let current = abs;
  // eslint-disable-next-line no-constant-condition
  while (true) {
    try {
      const real = fs.realpathSync.native(current);
      return missingParts.length ? path.join(real, ...missingParts.reverse()) : real;
    } catch (e) {
      if (e.code !== "ENOENT") throw e;
      const parent = path.dirname(current);
      if (parent === current) throw e; // kökten de öteye gidilemez
      missingParts.push(path.basename(current));
      current = parent;
    }
  }
}

/**
 * `targetPath`'in canonical halinin Windows sistem kökü altına düşüp
 * düşmediğini kontrol eder. Düşüyorsa throw eder; aksi halde canonical
 * (gerçek) yolu döner — çağıran bundan sonra BU yol üzerinde çalışmalı
 * (orijinal, henüz doğrulanmamış girdi üzerinde değil).
 */
function assertAllowedPath(targetPath, { forbiddenRoot = defaultForbiddenRoot() } = {}) {
  const real = realpathAllowMissing(targetPath);
  const rootAbs = path.resolve(forbiddenRoot);
  if (isWithin(real, rootAbs)) {
    throw new Error(`Erişim reddedildi: Windows sistem dizini (${forbiddenRoot}).`);
  }
  return real;
}

module.exports = { isWithin, realpathAllowMissing, assertAllowedPath, defaultForbiddenRoot };
