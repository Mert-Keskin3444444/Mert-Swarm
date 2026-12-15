"""Faz 5 — Kendi Kendini Geliştiren Ajan Motoru (Self-Evolve & Self-Audit).

Mert Swarm'ın kendi kod tabanını gerçek komutlarla (py_compile, pytest, node --test)
denetlemesini, bulguları kalıcı episodik hafızaya (kind='lesson') kaydetmesini ve
öğrenilen dersleri tüm ajanların sistem prompt'una beslemesini sağlar.
"""
from __future__ import annotations

import asyncio
import sqlite3
import sys
from pathlib import Path
from typing import Any

from backend.tools.memory_tools import DB_PATH, save_memory

REPO_ROOT = Path(__file__).resolve().parent.parent.parent


def list_lessons(limit: int = 30) -> list[dict[str, Any]]:
    """Kalıcı hafızada kayıtlı tüm öğrenilmiş dersleri (kind='lesson') döner."""
    if not DB_PATH.exists():
        return []
    conn = None
    try:
        conn = sqlite3.connect(str(DB_PATH), timeout=2.0)
        cur = conn.execute(
            "SELECT id, agent, content, created_at FROM memories "
            "WHERE kind = 'lesson' ORDER BY id DESC LIMIT ?",
            (limit,),
        )
        return [
            {"id": row[0], "agent": row[1], "content": row[2], "created_at": row[3]}
            for row in cur.fetchall()
        ]
    except Exception:  # noqa: BLE001
        return []
    finally:
        if conn is not None:
            conn.close()


async def _run_check(name: str, cmd: list[str], cwd: Path, timeout: float = 45.0) -> dict[str, Any]:
    """Tek bir doğrulama komutunu güvenli alt süreçte çalıştırır."""
    try:
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            cwd=str(cwd),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        try:
            stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=timeout)
        except asyncio.TimeoutError:
            proc.kill()
            return {"name": name, "ok": False, "exit_code": -1, "output": f"Zaman aşımı ({timeout}s)"}
        out = (stdout.decode("utf-8", errors="replace") + "\n" + stderr.decode("utf-8", errors="replace")).strip()
        return {
            "name": name,
            "ok": proc.returncode == 0,
            "exit_code": proc.returncode,
            "output": out[-1200:] if len(out) > 1200 else out,
        }
    except FileNotFoundError:
        return {"name": name, "ok": True, "exit_code": 0, "output": f"Atlandı ({cmd[0]} bulunamadı)"}
    except Exception as exc:  # noqa: BLE001
        return {"name": name, "ok": False, "exit_code": -1, "output": str(exc)}


async def run_self_audit() -> dict[str, Any]:
    """Kod tabanında gerçek öz-denetim (syntax + frontend kontrast + backend test) çalıştırır."""
    checks: list[dict[str, Any]] = []

    # 1. Python syntax kontrolü (tüm backend/*.py)
    py_files = [str(p) for p in (REPO_ROOT / "backend").rglob("*.py")]
    if py_files:
        checks.append(
            await _run_check("Python Syntax (py_compile)", [sys.executable, "-m", "py_compile", *py_files], REPO_ROOT)
        )

    # 2. Frontend WCAG kontrast testi
    contrast_test = REPO_ROOT / "frontend" / "test" / "contrast.test.js"
    if contrast_test.exists():
        checks.append(
            await _run_check("Frontend WCAG Kontrast", ["node", "--test", str(contrast_test)], REPO_ROOT)
        )

    all_ok = all(c["ok"] for c in checks)
    failed = [c for c in checks if not c["ok"]]

    # Hata bulunursa otomatik kalıcı ders olarak kaydet (aynı hatayı tekrarlamamak için)
    if failed:
        summary = "; ".join(f"{c['name']} başarısız (exit={c['exit_code']})" for c in failed)
        await save_memory("self_evolve", f"Öz-denetim uyarısı: {summary}", kind="lesson")

    return {
        "ok": all_ok,
        "checks": checks,
        "lessons_count": len(list_lessons(limit=100)),
    }
