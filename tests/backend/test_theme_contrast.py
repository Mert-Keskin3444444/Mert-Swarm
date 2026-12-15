"""frontend/src/styles/global.css'teki tema renklerinin WCAG AA (4.5:1)
kontrast oranını koruduğunu doğrular — bir kontrast regresyonu (ör. v1.1.14
koyu tema düzeltmesi öncesi yaşanan sorun) CI'da sessizce geçmesin diye.
"""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))

from check_contrast import (
    REQUIRED_PAIRS,
    WCAG_AA_NORMAL_TEXT,
    check_theme,
    contrast_ratio,
    parse_css_vars,
)

CSS_PATH = Path(__file__).resolve().parents[2] / "frontend" / "src" / "styles" / "global.css"


def test_global_css_exists():
    assert CSS_PATH.is_file(), f"Tema CSS dosyası bulunamadı: {CSS_PATH}"


def test_required_color_vars_are_defined():
    css_vars = parse_css_vars(CSS_PATH)
    used_vars = {name for pair in REQUIRED_PAIRS for name in pair}
    missing = used_vars - css_vars.keys()
    assert not missing, f"CSS'te tanımlı olmayan değişkenler: {missing}"


@pytest.mark.parametrize("text_var,bg_var", REQUIRED_PAIRS)
def test_theme_pair_meets_wcag_aa(text_var, bg_var):
    css_vars = parse_css_vars(CSS_PATH)
    ratio = contrast_ratio(css_vars[text_var], css_vars[bg_var])
    assert ratio >= WCAG_AA_NORMAL_TEXT, (
        f"--{text_var} / --{bg_var} kontrast oranı {ratio:.2f}:1, "
        f"WCAG AA eşiği olan {WCAG_AA_NORMAL_TEXT}:1'in altında."
    )


def test_check_theme_reports_no_failures_on_current_css():
    assert check_theme(CSS_PATH) == []


def test_contrast_ratio_is_symmetric_and_bounded():
    assert contrast_ratio("#ffffff", "#000000") == pytest.approx(21.0, abs=0.01)
    assert contrast_ratio("#ffffff", "#000000") == contrast_ratio("#000000", "#ffffff")
    assert contrast_ratio("#123456", "#123456") == pytest.approx(1.0, abs=0.001)
