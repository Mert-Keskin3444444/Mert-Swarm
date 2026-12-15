"""Dosya sistemi araçları — tüm işlemler worktree_root sandbox'ına hapsedilir.

Her fonksiyon, aldığı göreli yolu worktree_root'a göre çözer ve
Path.relative_to() ile gerçek bir alt yol olduğunu doğrular (prefix-bypass
ve ".." ile dışarı çıkma denemeleri dahil). Sandbox dışına çıkan her istek
reddedilir.
"""
from __future__ import annotations

import re
import shutil
from pathlib import Path

from backend.tools.sandbox import ToolResult, _is_within

_DENIED = "Erişim reddedildi: worktree dışı yol."


def _resolve(path: str, worktree_root: str) -> tuple[Path, Path] | None:
    """(root, target) döner; yol worktree dışındaysa None döner."""
    root = Path(worktree_root).resolve()
    target = (root / path).resolve()
    if not _is_within(target, root):
        return None
    return root, target


async def create_project_dir(path: str, worktree_root: str) -> ToolResult:
    """Worktree içinde (gerekirse ara dizinlerle birlikte) dizin oluşturur."""
    resolved = _resolve(path, worktree_root)
    if resolved is None:
        return ToolResult(False, _DENIED, 1)
    _, target = resolved
    try:
        target.mkdir(parents=True, exist_ok=True)
        return ToolResult(True, f"Dizin oluşturuldu: {path}")
    except Exception as e:  # noqa: BLE001
        return ToolResult(False, str(e), 1)


async def list_files(path: str, worktree_root: str, recursive: bool = False) -> ToolResult:
    """Dizin içeriğini listeler. recursive=True ise alt dizinleri de tarar."""
    resolved = _resolve(path, worktree_root)
    if resolved is None:
        return ToolResult(False, _DENIED, 1)
    root, target = resolved
    if not target.exists():
        return ToolResult(False, f"Yol bulunamadı: {path}", 1)
    if not target.is_dir():
        return ToolResult(False, f"Dizin değil: {path}", 1)
    if recursive:
        entries = sorted(target.rglob("*"), key=lambda p: (p.is_file(), str(p)))
        lines = [
            f"{'d' if e.is_dir() else 'f'} {e.relative_to(root)}" for e in entries
        ]
    else:
        entries = sorted(target.iterdir(), key=lambda p: (p.is_file(), p.name))
        lines = [f"{'d' if e.is_dir() else 'f'} {e.name}" for e in entries]
    return ToolResult(True, "\n".join(lines))


async def glob_search(pattern: str, worktree_root: str) -> ToolResult:
    """Glob desenine uyan yolları worktree köküne göre listeler."""
    root = Path(worktree_root).resolve()
    if not root.exists():
        return ToolResult(False, f"Kök dizin bulunamadı: {worktree_root}", 1)
    try:
        matches = sorted(root.glob(pattern))
    except (ValueError, NotImplementedError) as e:
        return ToolResult(False, f"Geçersiz desen: {e}", 1)
    rel_paths = []
    for m in matches:
        resolved_m = m.resolve()
        if not _is_within(resolved_m, root):
            continue  # desen "../" içerse bile sandbox dışına sızma yok
        rel_paths.append(str(resolved_m.relative_to(root)))
    return ToolResult(True, "\n".join(rel_paths))


_MAX_GREP_RESULTS = 200


async def grep_search(
    pattern: str,
    worktree_root: str,
    path: str = ".",
    max_results: int = _MAX_GREP_RESULTS,
) -> ToolResult:
    """path altındaki metin dosyalarında regex araması yapar (worktree_root sandbox'lı)."""
    resolved = _resolve(path, worktree_root)
    if resolved is None:
        return ToolResult(False, _DENIED, 1)
    root, target = resolved
    if not target.exists():
        return ToolResult(False, f"Yol bulunamadı: {path}", 1)
    try:
        regex = re.compile(pattern)
    except re.error as e:
        return ToolResult(False, f"Geçersiz regex: {e}", 1)

    files = [target] if target.is_file() else sorted(target.rglob("*"))
    results: list[str] = []
    for f in files:
        if not f.is_file():
            continue
        try:
            text = f.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue  # ikili / okunamayan dosyaları atla
        for lineno, line in enumerate(text.splitlines(), start=1):
            if regex.search(line):
                rel = f.relative_to(root)
                results.append(f"{rel}:{lineno}:{line}")
                if len(results) >= max_results:
                    return ToolResult(True, "\n".join(results))
    return ToolResult(True, "\n".join(results))


async def read_file(
    path: str,
    worktree_root: str,
    start_line: int | None = None,
    end_line: int | None = None,
) -> ToolResult:
    """Dosyayı okur; start_line/end_line verilirse 1-indeksli kapsayıcı aralığı döner."""
    resolved = _resolve(path, worktree_root)
    if resolved is None:
        return ToolResult(False, _DENIED, 1)
    _, target = resolved
    if not target.is_file():
        return ToolResult(False, f"Dosya bulunamadı: {path}", 1)
    try:
        content = target.read_text(encoding="utf-8")
    except Exception as e:  # noqa: BLE001
        return ToolResult(False, str(e), 1)
    if start_line is None and end_line is None:
        return ToolResult(True, content)
    lines = content.splitlines(keepends=True)
    start = max((start_line or 1) - 1, 0)
    end = end_line if end_line is not None else len(lines)
    if start >= len(lines) or start < 0 or end < start:
        return ToolResult(False, f"Geçersiz satır aralığı: {start_line}-{end_line}", 1)
    return ToolResult(True, "".join(lines[start:end]))


async def write_file(path: str, content: str, worktree_root: str) -> ToolResult:
    """Atomik yazım: önce .tmp'ye yaz, sonra rename."""
    resolved = _resolve(path, worktree_root)
    if resolved is None:
        return ToolResult(False, _DENIED, 1)
    _, target = resolved
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(target.suffix + ".tmp")
    try:
        tmp.write_text(content, encoding="utf-8")
        tmp.replace(target)
        return ToolResult(True, f"Yazıldı: {path}")
    except Exception as e:  # noqa: BLE001
        if tmp.exists():
            tmp.unlink(missing_ok=True)
        return ToolResult(False, str(e), 1)


async def edit_file(
    path: str,
    old_text: str,
    new_text: str,
    worktree_root: str,
    replace_all: bool = False,
) -> ToolResult:
    """Hedefli yama: old_text'i new_text ile değiştirir, atomik yazar.

    replace_all=False iken old_text dosyada tam olarak bir kez geçmelidir;
    aksi halde (0 veya >1 eşleşme) işlem reddedilir.
    """
    resolved = _resolve(path, worktree_root)
    if resolved is None:
        return ToolResult(False, _DENIED, 1)
    _, target = resolved
    if not target.is_file():
        return ToolResult(False, f"Dosya bulunamadı: {path}", 1)
    try:
        content = target.read_text(encoding="utf-8")
    except Exception as e:  # noqa: BLE001
        return ToolResult(False, str(e), 1)

    count = content.count(old_text)
    if count == 0:
        return ToolResult(False, "Eşleşme bulunamadı.", 1)
    if not replace_all and count > 1:
        return ToolResult(
            False, f"Birden fazla eşleşme ({count}); replace_all=True kullanın.", 1
        )

    new_content = content.replace(old_text, new_text) if replace_all else content.replace(
        old_text, new_text, 1
    )
    tmp = target.with_suffix(target.suffix + ".tmp")
    try:
        tmp.write_text(new_content, encoding="utf-8")
        tmp.replace(target)
        return ToolResult(True, f"Düzenlendi: {path} ({count} eşleşme)")
    except Exception as e:  # noqa: BLE001
        if tmp.exists():
            tmp.unlink(missing_ok=True)
        return ToolResult(False, str(e), 1)


async def move_or_copy(
    src: str, dst: str, worktree_root: str, mode: str = "move"
) -> ToolResult:
    """src'yi dst'ye taşır veya kopyalar. mode: 'move' | 'copy'."""
    if mode not in ("move", "copy"):
        return ToolResult(False, f"Geçersiz mod: {mode}", 1)
    src_resolved = _resolve(src, worktree_root)
    dst_resolved = _resolve(dst, worktree_root)
    if src_resolved is None or dst_resolved is None:
        return ToolResult(False, _DENIED, 1)
    _, src_target = src_resolved
    _, dst_target = dst_resolved
    if not src_target.exists():
        return ToolResult(False, f"Kaynak bulunamadı: {src}", 1)
    try:
        dst_target.parent.mkdir(parents=True, exist_ok=True)
        if mode == "move":
            shutil.move(str(src_target), str(dst_target))
        else:
            if src_target.is_dir():
                shutil.copytree(src_target, dst_target, dirs_exist_ok=True)
            else:
                shutil.copy2(src_target, dst_target)
        return ToolResult(True, f"{'Taşındı' if mode == 'move' else 'Kopyalandı'}: {src} -> {dst}")
    except Exception as e:  # noqa: BLE001
        return ToolResult(False, str(e), 1)


async def delete_file(path: str, worktree_root: str) -> ToolResult:
    """Dosyayı veya dizini (recursive) siler. Worktree kökünün kendisi silinemez."""
    resolved = _resolve(path, worktree_root)
    if resolved is None:
        return ToolResult(False, _DENIED, 1)
    root, target = resolved
    if target == root:
        return ToolResult(False, "Worktree kökü silinemez.", 1)
    if not target.exists():
        return ToolResult(False, f"Yol bulunamadı: {path}", 1)
    try:
        if target.is_dir():
            shutil.rmtree(target)
        else:
            target.unlink()
        return ToolResult(True, f"Silindi: {path}")
    except Exception as e:  # noqa: BLE001
        return ToolResult(False, str(e), 1)
