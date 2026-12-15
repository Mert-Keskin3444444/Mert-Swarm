"""Dosya sistemi araçları — tüm işlemler worktree_root sandbox'ına hapsedilir.

Her fonksiyon, aldığı göreli yolu worktree_root'a göre çözer ve
Path.relative_to() ile gerçek bir alt yol olduğunu doğrular (prefix-bypass
ve ".." ile dışarı çıkma denemeleri dahil). Sandbox dışına çıkan her istek
reddedilir.

worktree_root=None: kendi worktree'si olmayan roller (GM, Y1, Y2, KK,
Araştırmacı) salt-okunur fonksiyonları (list_files/glob_search/grep_search/
read_file) worktree_root enjekte edilmeden çağırabilir — bu durumda
_DEFAULT_READONLY_ROOT (tüm ajan worktree'lerinin bulunduğu ortak kök)
kullanılır, böylece denetim amaçlı okuma mümkün olur. Mutasyon içeren
fonksiyonlar (create_project_dir/write_file/edit_file/move_or_copy/
delete_file) worktree_root=None ile çağrılırsa, Path(None) ile çökmek veya
registry'nin genel TypeError yakalayıcısından yanıltıcı bir "Geçersiz
argümanlar" hatası döndürmek yerine, net bir ToolResult hatası döner.
"""
from __future__ import annotations

import os
import re
import shutil
from pathlib import Path

from backend.tools.sandbox import ToolResult, _is_within

_DENIED = "Erişim reddedildi: worktree dışı yol."
_NO_WORKTREE = (
    "Bu araç bir worktree'ye yazar; bu rolün worktree'si yok, bu yüzden "
    "çalıştırılamaz."
)

# Kendi worktree'si olmayan rollerin (GM/Y1/Y2/KK/Araştırmacı) salt-okunur
# fs_tools fonksiyonlarıyla tüm ajan worktree'lerini denetim amaçlı
# tarayabilmesi için ortak varsayılan kök. engine.py'deki WORKTREES_BASE ile
# aynı ortam değişkenini okur (import döngüsünden kaçınmak için burada ayrıca
# tanımlanır, tek kaynak ortam değişkenidir).
_DEFAULT_READONLY_ROOT = os.getenv("MERT_SWARM_WORKTREES_BASE", "/workspace/worktrees")


def _resolve(path: str, worktree_root: str) -> tuple[Path, Path] | None:
    """(root, target) döner; yol worktree dışındaysa None döner."""
    root = Path(worktree_root).resolve()
    target = (root / path).resolve()
    if not _is_within(target, root):
        return None
    return root, target


def _effective_readonly_root(worktree_root: str | None) -> str:
    """Salt-okunur fonksiyonlar için: worktree_root verilmemişse ortak denetim kökü."""
    return worktree_root if worktree_root is not None else _DEFAULT_READONLY_ROOT


async def create_project_dir(path: str, worktree_root: str | None) -> ToolResult:
    """Worktree içinde (gerekirse ara dizinlerle birlikte) dizin oluşturur."""
    if worktree_root is None:
        return ToolResult(False, _NO_WORKTREE, 400)
    resolved = _resolve(path, worktree_root)
    if resolved is None:
        return ToolResult(False, _DENIED, 1)
    _, target = resolved
    try:
        target.mkdir(parents=True, exist_ok=True)
        return ToolResult(True, f"Dizin oluşturuldu: {path}")
    except Exception as e:  # noqa: BLE001
        return ToolResult(False, str(e), 1)


async def list_files(
    path: str, worktree_root: str | None, recursive: bool = False
) -> ToolResult:
    """Dizin içeriğini listeler. recursive=True ise alt dizinleri de tarar.

    worktree_root=None ise (worktree'si olmayan denetim rolleri) ortak
    _DEFAULT_READONLY_ROOT kullanılır.
    """
    resolved = _resolve(path, _effective_readonly_root(worktree_root))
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


async def glob_search(pattern: str, worktree_root: str | None) -> ToolResult:
    """Glob desenine uyan yolları worktree köküne göre listeler.

    worktree_root=None ise (worktree'si olmayan denetim rolleri) ortak
    _DEFAULT_READONLY_ROOT kullanılır.
    """
    effective_root = _effective_readonly_root(worktree_root)
    root = Path(effective_root).resolve()
    if not root.exists():
        return ToolResult(False, f"Kök dizin bulunamadı: {effective_root}", 1)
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
    worktree_root: str | None,
    path: str = ".",
    max_results: int = _MAX_GREP_RESULTS,
) -> ToolResult:
    """path altındaki metin dosyalarında regex araması yapar (worktree_root sandbox'lı).

    worktree_root=None ise (worktree'si olmayan denetim rolleri) ortak
    _DEFAULT_READONLY_ROOT kullanılır.
    """
    resolved = _resolve(path, _effective_readonly_root(worktree_root))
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
    worktree_root: str | None,
    start_line: int | None = None,
    end_line: int | None = None,
) -> ToolResult:
    """Dosyayı okur; start_line/end_line verilirse 1-indeksli kapsayıcı aralığı döner.

    worktree_root=None ise (worktree'si olmayan denetim rolleri) ortak
    _DEFAULT_READONLY_ROOT kullanılır.
    """
    resolved = _resolve(path, _effective_readonly_root(worktree_root))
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


def _syntax_check_warning(target: Path, content: str) -> str:
    """Anında Syntax Kalkanı: .py (ast.parse) ve .json (json.loads) kontrolü (0.5ms)."""
    suffix = target.suffix.lower()
    if suffix == ".py":
        import ast

        try:
            ast.parse(content, filename=str(target))
        except SyntaxError as exc:
            return f"\n⚠️ SYNTAX HATASI (satır {exc.lineno}): {exc.msg} — Kullanıcıya dönmeden hemen düzelt!"
    elif suffix == ".json":
        import json

        try:
            json.loads(content)
        except ValueError as exc:
            return f"\n⚠️ JSON HATASI: {exc} — Kullanıcıya dönmeden hemen düzelt!"
    return ""


async def write_file(path: str, content: str, worktree_root: str | None) -> ToolResult:
    """Atomik yazım: önce .tmp'ye yaz, sonra rename."""
    if worktree_root is None:
        return ToolResult(False, _NO_WORKTREE, 400)
    resolved = _resolve(path, worktree_root)
    if resolved is None:
        return ToolResult(False, _DENIED, 1)
    _, target = resolved
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(target.suffix + ".tmp")
    try:
        tmp.write_text(content, encoding="utf-8")
        tmp.replace(target)
        warn = _syntax_check_warning(target, content)
        return ToolResult(True, f"Yazıldı: {path}{warn}")
    except Exception as e:  # noqa: BLE001
        if tmp.exists():
            tmp.unlink(missing_ok=True)
        return ToolResult(False, str(e), 1)


async def edit_file(
    path: str,
    old_text: str,
    new_text: str,
    worktree_root: str | None,
    replace_all: bool = False,
) -> ToolResult:
    """Hedefli yama: old_text'i new_text ile değiştirir, atomik yazar.

    replace_all=False iken old_text dosyada tam olarak bir kez geçmelidir;
    aksi halde (0 veya >1 eşleşme) işlem reddedilir.
    """
    if worktree_root is None:
        return ToolResult(False, _NO_WORKTREE, 400)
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
        warn = _syntax_check_warning(target, new_content)
        return ToolResult(True, f"Düzenlendi: {path} ({count} eşleşme){warn}")
    except Exception as e:  # noqa: BLE001
        if tmp.exists():
            tmp.unlink(missing_ok=True)
        return ToolResult(False, str(e), 1)


async def move_or_copy(
    src: str, dst: str, worktree_root: str | None, mode: str = "move"
) -> ToolResult:
    """src'yi dst'ye taşır veya kopyalar. mode: 'move' | 'copy'."""
    if worktree_root is None:
        return ToolResult(False, _NO_WORKTREE, 400)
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


async def delete_file(path: str, worktree_root: str | None) -> ToolResult:
    """Dosyayı veya dizini (recursive) siler. Worktree kökünün kendisi silinemez."""
    if worktree_root is None:
        return ToolResult(False, _NO_WORKTREE, 400)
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


def register_tools() -> None:
    """fs_tools fonksiyonlarını merkezi registry'ye kaydeder.

    `worktree_root` hiçbir şemada model parametresi olarak YER ALMAZ:
    `requires_worktree=True` (varsayılan) ile `dispatch_tool_call` tarafından
    sunucu tarafında enjekte edilir.

    Mutasyon içeren fonksiyonlar (create_project_dir/write_file/edit_file/
    move_or_copy/delete_file) sadece kod yazan rollere (H1-H4) açılır;
    salt-okunur fonksiyonlar (list_files/glob_search/grep_search/read_file)
    fs_tools'a erişimi olan her role açıktır (ör. KK/Y2 denetim amaçlı okur).
    """
    from backend.agents.roles import AGENTS, AgentRole
    from backend.tools.registry import ToolSpec, register

    module_roles = frozenset(
        role for role, defn in AGENTS.items() if "fs_tools" in defn.allowed_tool_roles
    )
    write_roles = frozenset({AgentRole.H1, AgentRole.H2, AgentRole.H3, AgentRole.H4}) & module_roles

    register(ToolSpec(
        name="create_project_dir",
        openai_schema={
            "type": "function",
            "function": {
                "name": "create_project_dir",
                "description": "Worktree içinde (gerekirse ara dizinlerle birlikte) dizin oluşturur.",
                "parameters": {
                    "type": "object",
                    "properties": {"path": {"type": "string"}},
                    "required": ["path"],
                },
            },
        },
        handler=create_project_dir,
        allowed_roles=write_roles,
    ))
    register(ToolSpec(
        name="list_files",
        openai_schema={
            "type": "function",
            "function": {
                "name": "list_files",
                "description": "Bir dizinin içeriğini listeler.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "path": {"type": "string"},
                        "recursive": {"type": "boolean", "default": False},
                    },
                    "required": ["path"],
                },
            },
        },
        handler=list_files,
        allowed_roles=module_roles,
    ))
    register(ToolSpec(
        name="glob_search",
        openai_schema={
            "type": "function",
            "function": {
                "name": "glob_search",
                "description": "Glob desenine uyan yolları worktree köküne göre listeler (ör. '**/*.py').",
                "parameters": {
                    "type": "object",
                    "properties": {"pattern": {"type": "string"}},
                    "required": ["pattern"],
                },
            },
        },
        handler=glob_search,
        allowed_roles=module_roles,
    ))
    register(ToolSpec(
        name="grep_search",
        openai_schema={
            "type": "function",
            "function": {
                "name": "grep_search",
                "description": "path altındaki metin dosyalarında regex araması yapar.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "pattern": {"type": "string"},
                        "path": {"type": "string", "default": "."},
                        "max_results": {"type": "integer", "default": _MAX_GREP_RESULTS},
                    },
                    "required": ["pattern"],
                },
            },
        },
        handler=grep_search,
        allowed_roles=module_roles,
    ))
    register(ToolSpec(
        name="read_file",
        openai_schema={
            "type": "function",
            "function": {
                "name": "read_file",
                "description": "Dosyayı okur; start_line/end_line verilirse 1-indeksli kapsayıcı aralığı döner.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "path": {"type": "string"},
                        "start_line": {"type": "integer"},
                        "end_line": {"type": "integer"},
                    },
                    "required": ["path"],
                },
            },
        },
        handler=read_file,
        allowed_roles=module_roles,
    ))
    register(ToolSpec(
        name="write_file",
        openai_schema={
            "type": "function",
            "function": {
                "name": "write_file",
                "description": "Dosyaya içerik yazar (atomik: önce .tmp'ye yazıp rename eder).",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "path": {"type": "string"},
                        "content": {"type": "string"},
                    },
                    "required": ["path", "content"],
                },
            },
        },
        handler=write_file,
        allowed_roles=write_roles,
        mutates_fs=True,
    ))
    register(ToolSpec(
        name="edit_file",
        openai_schema={
            "type": "function",
            "function": {
                "name": "edit_file",
                "description": "old_text'i new_text ile değiştirir (replace_all=False iken tam olarak bir eşleşme şart).",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "path": {"type": "string"},
                        "old_text": {"type": "string"},
                        "new_text": {"type": "string"},
                        "replace_all": {"type": "boolean", "default": False},
                    },
                    "required": ["path", "old_text", "new_text"],
                },
            },
        },
        handler=edit_file,
        allowed_roles=write_roles,
        mutates_fs=True,
    ))
    register(ToolSpec(
        name="move_or_copy",
        openai_schema={
            "type": "function",
            "function": {
                "name": "move_or_copy",
                "description": "src'yi dst'ye taşır veya kopyalar (mode: 'move' | 'copy').",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "src": {"type": "string"},
                        "dst": {"type": "string"},
                        "mode": {"type": "string", "enum": ["move", "copy"], "default": "move"},
                    },
                    "required": ["src", "dst"],
                },
            },
        },
        handler=move_or_copy,
        allowed_roles=write_roles,
        mutates_fs=True,
    ))
    register(ToolSpec(
        name="delete_file",
        openai_schema={
            "type": "function",
            "function": {
                "name": "delete_file",
                "description": "Dosyayı veya dizini (recursive) siler. Worktree kökünün kendisi silinemez.",
                "parameters": {
                    "type": "object",
                    "properties": {"path": {"type": "string"}},
                    "required": ["path"],
                },
            },
        },
        handler=delete_file,
        allowed_roles=write_roles,
        mutates_fs=True,
    ))
