"""Yerel klasör köprüsü — masaüstü istemcinin ("📥 Projeyi PC'ye Kaydet")
projeyi kullanıcının seçtiği yerel klasöre indirebilmesi için RunPod tarafı.

Path-traversal koruması burada YENİDEN YAZILMAZ: backend/tools/sandbox.py'deki
`_is_within` (resolve() + relative_to() deseni) aynen kullanılır. Electron
tarafında (kullanıcının kendi PC'sine yazarken) aynı deseni JS'de ayrı bir
dosyada (desktop/src/main/sync_guard.js) uygular — iki dil arasında kod
paylaşılamayacağı için mantık birebir mirror'lanır, farklı yazılmaz.
"""
import base64
import fnmatch
import os
from pathlib import Path

from backend.tools.sandbox import ToolResult, _is_within

# Senkronizasyona dahil edilmeyen ağır/geçici/üretilmiş dizinler.
_EXCLUDED_DIR_NAMES = {
    ".git", "node_modules", "__pycache__", ".venv", "venv",
    "dist", "release", ".pytest_cache", ".ruff_cache",
}

# Secret içerebilecek dosya adı/uzantı kalıpları — KK bulgusu: .env gibi
# dosyalar MERT_SWARM_API_KEY/RUNPOD_API_KEY/GITHUB_RELEASE_TOKEN
# içerebileceğinden PC'ye senkronize edilmez/okunamaz.
_EXCLUDED_FILE_PATTERNS = (
    ".env", ".env.*", "*.pem", "*.key", "*.pfx", "*.p12",
    "*_rsa", "*_dsa", "*_ecdsa", "*_ed25519",
    "*.secret", "secrets.json", "credentials.json",
)

# İndirilen dosyalar için üst sınır (tek bir dosyanın base64 şişmesini de
# hesaba katarak RunPod<->PC arası aşırı büyük transferleri engeller).
MAX_FILE_BYTES = 10 * 1024 * 1024  # 10 MB


def _is_excluded(path: Path, root: Path) -> bool:
    rel_parts = path.relative_to(root).parts
    if _EXCLUDED_DIR_NAMES & set(rel_parts):
        return True
    name = path.name
    return any(fnmatch.fnmatch(name, pattern) for pattern in _EXCLUDED_FILE_PATTERNS)


async def list_project_files(worktree_root: str) -> ToolResult:
    """Proje kökündeki tüm dosyaların (hariç tutulanlar dışında) göreli yollarını listeler.

    Mert'in canlı bulgusu (2026-12-15): masaüstü istemcide "Projeyi PC'ye
    Kaydet" 20 saniyede "The operation was aborted due to timeout" ile
    patlıyordu. Kök neden burada: eski `root.rglob("*")` önce TÜM alt
    ağacı (node_modules/.venv/venv/dist gibi hariç tutulan, binlerce
    dosyalı dizinler dahil) kalıcı NETWORK VOLUME üzerinden gezip, filtreyi
    ANCAK SONRA uyguluyordu — bu dizinler zaten _EXCLUDED_DIR_NAMES'te
    tanımlı olsa da, rglob onlara hiç GİRMEMESİ gerekirken giriyordu.
    os.walk + dirs[:] budama ile artık bu dizinlere hiç inilmiyor; sonuç
    aynı (hariç tutulanlar listede yok) ama ağ üzerinden gereksiz binlerce
    dosya/dizin okuması tamamen ortadan kalkıyor.
    """
    root = Path(worktree_root).resolve()
    if not root.exists():
        return ToolResult(False, f"Proje kökü bulunamadı: {worktree_root}", 1)
    rel_files = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in _EXCLUDED_DIR_NAMES]
        for name in filenames:
            p = Path(dirpath) / name
            if not _is_excluded(p, root):
                rel_files.append(str(p.relative_to(root)))
    return ToolResult(True, "\n".join(sorted(rel_files)))


async def read_project_file_b64(path: str, worktree_root: str) -> ToolResult:
    """Tek bir dosyayı base64 olarak okur (ikili dosyalar dahil güvenli).

    Path güvenliği `backend.tools.sandbox._is_within` ile sağlanır — ayrı bir
    path-traversal kontrolü yazılmaz.
    """
    root = Path(worktree_root).resolve()
    target = (root / path).resolve()
    if not _is_within(target, root):
        return ToolResult(False, "Erişim reddedildi: proje kökü dışı yol.", 403)
    if _is_excluded(target, root):
        return ToolResult(False, f"Erişim reddedildi: hariç tutulan dosya: {path}", 403)
    if not target.is_file():
        return ToolResult(False, f"Dosya bulunamadı: {path}", 404)
    size = target.stat().st_size
    if size > MAX_FILE_BYTES:
        return ToolResult(False, f"Dosya çok büyük ({size} bayt > {MAX_FILE_BYTES}): {path}", 413)
    try:
        content_b64 = base64.b64encode(target.read_bytes()).decode("ascii")
        return ToolResult(True, content_b64)
    except OSError as e:
        return ToolResult(False, str(e), 1)
