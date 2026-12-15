const test = require("node:test");
const assert = require("node:assert");
const fs = require("node:fs");
const path = require("node:path");

const css = fs.readFileSync(
  path.join(__dirname, "..", "src", "styles", "global.css"),
  "utf8"
);

function readVar(name) {
  const m = css.match(new RegExp(`--${name}:\\s*(#[0-9a-fA-F]{6})`));
  if (!m) throw new Error(`global.css'de --${name} bulunamadı`);
  return m[1];
}

function relLuminance(hex) {
  const n = parseInt(hex.slice(1), 16);
  const [r, g, b] = [(n >> 16) & 255, (n >> 8) & 255, n & 255].map((c) => {
    const s = c / 255;
    return s <= 0.03928 ? s / 12.92 : ((s + 0.055) / 1.055) ** 2.4;
  });
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
}

function contrastRatio(hexA, hexB) {
  const la = relLuminance(hexA);
  const lb = relLuminance(hexB);
  const [lighter, darker] = la > lb ? [la, lb] : [lb, la];
  return (lighter + 0.05) / (darker + 0.05);
}

// Mert'in canlı bulgusu (2026-12-15): koyu temada metinlerin büyük
// çoğunluğu okunamıyordu. Kök neden: --text-dim (#484f58) WCAG AA eşiğinin
// (normal metin ≥4.5:1) çok altındaydı (en koyu panel arkaplanına karşı
// ~1.8-2.3:1) ama sidebar/agent-list/model-kartı/chat gibi UYGULAMANIN HER
// YERİNDE metin rengi olarak kullanılıyordu. Bu test, üç ana metin
// renginin (--text-main/--text-muted/--text-dim) uygulamada gerçekten
// kullanıldığı üç arkaplanın (--bg-deep/--bg-panel/--bg-hover) HİÇBİRİNDE
// AA eşiğinin altına düşmediğini kalıcı olarak doğrular — bu bug'ın
// tekrarını imkansız kılar.
const backgrounds = ["bg-deep", "bg-panel", "bg-hover"];
const textColors = ["text-main", "text-muted", "text-dim"];
const AA_NORMAL_TEXT = 4.5;

for (const textName of textColors) {
  for (const bgName of backgrounds) {
    test(`${textName} / ${bgName} WCAG AA kontrastı karşılıyor (>=4.5:1)`, () => {
      const ratio = contrastRatio(readVar(textName), readVar(bgName));
      assert.ok(
        ratio >= AA_NORMAL_TEXT,
        `--${textName} (${readVar(textName)}) / --${bgName} (${readVar(bgName)}) = ${ratio.toFixed(2)}:1, AA eşiği 4.5:1`
      );
    });
  }
}

// Y2'nin incelemesi (PR #104, tasarım modernizasyonu): kullanıcı sohbet
// balonu artık --accent-soft arka plan üzerinde beyaz metin kullanıyor
// (ChatPanel.jsx) — bu çift önceki döngüde (sadece text-main/muted/dim x
// bg-deep/panel/hover) kapsanmıyordu. Buraya ayrı test olarak eklendi.
test("beyaz metin (#fff) / --accent-soft WCAG AA kontrastı karşılıyor (>=4.5:1) — kullanıcı sohbet balonu", () => {
  const ratio = contrastRatio("#ffffff", readVar("accent-soft"));
  assert.ok(
    ratio >= AA_NORMAL_TEXT,
    `#fff / --accent-soft (${readVar("accent-soft")}) = ${ratio.toFixed(2)}:1, AA eşiği 4.5:1`
  );
});
