#!/usr/bin/env python3
"""WCAG AA contrast kontrolü: frontend/src/styles/global.css'teki CSS
değişkenlerinden metin/arka plan renk çiftlerinin kontrast oranını hesaplar.

Kullanım: python scripts/check_contrast.py
CI'da `pytest tests/backend/test_theme_contrast.py` ile de çalışır.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CSS_PATH = REPO_ROOT / "frontend" / "src" / "styles" / "global.css"

WCAG_AA_NORMAL_TEXT = 4.5

# (metin değişkeni, arka plan değişkeni) çiftleri — tema üzerinde okunabilirliği
# garanti edilmesi gereken gerçek metin/arka-plan kombinasyonları.
# --text-dim DAHİL: KK incelemesinde (PR #96) bulunduğu üzere --text-dim
# dekoratif değil, sidebar/agent-list/model-kartı/zaman damgaları gibi
# GERÇEK metin olarak kullanılıyor (bkz. H3'ün PR #99'daki v1.1.14 bulgusu:
# mert'in canlı raporladığı "koyu temada metinlerin çoğu okunamıyor" bug'ının
# kök nedeni buydu) — yalnızca --border gibi gerçekten dekoratif olanlar
# (çizgi/ayraç, metin değil) bu listenin dışında.
_TEXT_COLORS = ("text-main", "text-muted", "text-dim")
_BACKGROUNDS = ("bg-deep", "bg-panel", "bg-hover")
REQUIRED_PAIRS: list[tuple[str, str]] = [
    (text, bg) for text in _TEXT_COLORS for bg in _BACKGROUNDS
] + [
    ("accent", "bg-deep"),
    ("green", "bg-deep"),
    ("yellow", "bg-deep"),
    ("red", "bg-deep"),
]

_VAR_RE = re.compile(r"--([a-zA-Z0-9-]+)\s*:\s*(#[0-9a-fA-F]{3,8})\s*;")


def parse_css_vars(css_path: Path) -> dict[str, str]:
    """`:root { --name: #hex; ... }` değişkenlerini `{name: "#hex"}` olarak döndürür."""
    text = css_path.read_text(encoding="utf-8")
    return {name: value for name, value in _VAR_RE.findall(text)}


def _hex_to_rgb(hex_color: str) -> tuple[int, int, int]:
    h = hex_color.lstrip("#")
    if len(h) == 3:
        h = "".join(c * 2 for c in h)
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)


def _relative_luminance(hex_color: str) -> float:
    r, g, b = _hex_to_rgb(hex_color)

    def channel(c: int) -> float:
        c_srgb = c / 255.0
        if c_srgb <= 0.03928:
            return c_srgb / 12.92
        return ((c_srgb + 0.055) / 1.055) ** 2.4

    r_lin, g_lin, b_lin = channel(r), channel(g), channel(b)
    return 0.2126 * r_lin + 0.7152 * g_lin + 0.0722 * b_lin


def contrast_ratio(hex_a: str, hex_b: str) -> float:
    """WCAG kontrast oranı (>=1.0), parlak/koyu sırası önemsiz."""
    lum_a = _relative_luminance(hex_a)
    lum_b = _relative_luminance(hex_b)
    lighter, darker = max(lum_a, lum_b), min(lum_a, lum_b)
    return (lighter + 0.05) / (darker + 0.05)


def check_theme(
    css_path: Path = DEFAULT_CSS_PATH,
    pairs: list[tuple[str, str]] = REQUIRED_PAIRS,
    minimum_ratio: float = WCAG_AA_NORMAL_TEXT,
) -> list[tuple[str, str, float]]:
    """Eşiğin altında kalan (metin_var, arka_plan_var, oran) çiftlerini döndürür."""
    css_vars = parse_css_vars(css_path)
    failures: list[tuple[str, str, float]] = []
    for text_var, bg_var in pairs:
        if text_var not in css_vars or bg_var not in css_vars:
            raise KeyError(
                f"CSS değişkeni bulunamadı: --{text_var} veya --{bg_var} "
                f"({css_path} içinde tanımlı değil)"
            )
        ratio = contrast_ratio(css_vars[text_var], css_vars[bg_var])
        if ratio < minimum_ratio:
            failures.append((text_var, bg_var, ratio))
    return failures


def main() -> int:
    failures = check_theme()
    if not failures:
        print(f"OK: {len(REQUIRED_PAIRS)} renk çifti WCAG AA ({WCAG_AA_NORMAL_TEXT}:1) eşiğini geçti.")
        return 0

    print("WCAG AA kontrast ihlali bulundu:")
    for text_var, bg_var, ratio in failures:
        print(f"  --{text_var} / --{bg_var}: {ratio:.2f}:1 (gerekli: {WCAG_AA_NORMAL_TEXT}:1)")
    return 1


if __name__ == "__main__":
    sys.exit(main())
