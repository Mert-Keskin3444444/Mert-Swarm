"""Otomatik Proje Haritası (Repo-Map) — Aider/Cursor tarzı hafif bağlam enjeksiyonu.

Ajanların her görev başında kör gibi `list_files` çağırıp tur yakmasını önler;
projenin temiz dosya ağacını 30 sn TTL önbellekle üretir.
"""
from __future__ import annotations

import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
_IGNORE_DIRS = frozenset({
    ".git", "node_modules", ".venv", "__pycache__", "dist", "build",
    ".pytest_cache", ".ruff_cache", ".swarm_runtime", "worktrees",
})
_CACHE_TTL_SEC = 30.0
_cached_at: float = 0.0
_cached_map: str = ""


def build_repo_map_sync(max_files: int = 65) -> str:
    """Projenin temel dosya haritasını döner (30sn önbellekli, hata vermez)."""
    global _cached_at, _cached_map
    now = time.monotonic()
    if _cached_map and (now - _cached_at) < _CACHE_TTL_SEC:
        return _cached_map

    if not REPO_ROOT.exists():
        return ""

    paths: list[str] = []
    try:
        for p in sorted(REPO_ROOT.rglob("*")):
            if any(part in _IGNORE_DIRS for part in p.parts):
                continue
            if p.is_file():
                rel = p.relative_to(REPO_ROOT).as_posix()
                paths.append(rel)
                if len(paths) >= max_files:
                    break
    except Exception:  # noqa: BLE001
        return ""

    result = "\n".join(paths)
    _cached_map = result
    _cached_at = now
    return result
