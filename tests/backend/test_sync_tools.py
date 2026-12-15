"""sync_tools.py unit testleri — yerel klasör köprüsünün RunPod tarafı."""
import base64
from pathlib import Path

import pytest

from backend.tools.sync_tools import (
    MAX_FILE_BYTES,
    list_project_files,
    read_project_file_b64,
)


@pytest.fixture
def tmp_project(tmp_path: Path) -> str:
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "main.py").write_text("print('merhaba')\n")
    (tmp_path / "README.md").write_text("# Proje\n")
    (tmp_path / ".git").mkdir()
    (tmp_path / ".git" / "HEAD").write_text("ref: refs/heads/main\n")
    (tmp_path / "node_modules").mkdir()
    (tmp_path / "node_modules" / "pkg.js").write_text("module.exports = {};\n")
    (tmp_path / "frontend").mkdir()
    (tmp_path / "frontend" / "icon.bin").write_bytes(b"\x00\x01\x02\xff")
    return str(tmp_path)


@pytest.mark.asyncio
async def test_list_project_files_excludes_git_and_node_modules(tmp_project):
    result = await list_project_files(tmp_project)
    assert result.ok
    files = result.output.split("\n")
    assert "README.md" in files
    assert str(Path("src", "main.py")) in files
    assert not any(".git" in f for f in files)
    assert not any("node_modules" in f for f in files)


@pytest.mark.asyncio
async def test_list_project_files_missing_root(tmp_path):
    result = await list_project_files(str(tmp_path / "does-not-exist"))
    assert not result.ok


@pytest.mark.asyncio
async def test_read_project_file_b64_roundtrip_text(tmp_project):
    result = await read_project_file_b64("README.md", tmp_project)
    assert result.ok
    assert base64.b64decode(result.output) == b"# Proje\n"


@pytest.mark.asyncio
async def test_read_project_file_b64_roundtrip_binary(tmp_project):
    result = await read_project_file_b64(str(Path("frontend", "icon.bin")), tmp_project)
    assert result.ok
    assert base64.b64decode(result.output) == b"\x00\x01\x02\xff"


@pytest.mark.asyncio
async def test_read_project_file_b64_path_traversal_rejected(tmp_project):
    result = await read_project_file_b64("../../etc/passwd", tmp_project)
    assert not result.ok
    assert result.exit_code == 403


@pytest.mark.asyncio
async def test_read_project_file_b64_sibling_dir_prefix_bypass(tmp_path):
    root = tmp_path / "work"
    root.mkdir()
    sibling = tmp_path / "work-evil"
    sibling.mkdir()
    (sibling / "secret.txt").write_text("gizli")
    result = await read_project_file_b64(f"../{sibling.name}/secret.txt", str(root))
    assert not result.ok
    assert result.exit_code == 403


@pytest.mark.asyncio
async def test_read_project_file_b64_not_found(tmp_project):
    result = await read_project_file_b64("nope.txt", tmp_project)
    assert not result.ok
    assert result.exit_code == 404


@pytest.mark.asyncio
async def test_read_project_file_b64_too_large_rejected(tmp_project):
    big = Path(tmp_project, "big.bin")
    big.write_bytes(b"0" * (MAX_FILE_BYTES + 1))
    result = await read_project_file_b64("big.bin", tmp_project)
    assert not result.ok
    assert result.exit_code == 413


@pytest.mark.asyncio
async def test_list_project_files_excludes_secret_filenames(tmp_project):
    (Path(tmp_project) / ".env").write_text("MERT_SWARM_API_KEY=sirri\n")
    (Path(tmp_project) / "id_rsa").write_text("-----BEGIN OPENSSH PRIVATE KEY-----\n")
    (Path(tmp_project) / "cert.pem").write_text("-----BEGIN CERTIFICATE-----\n")
    (Path(tmp_project) / "secrets.json").write_text("{}\n")

    result = await list_project_files(tmp_project)
    assert result.ok
    files = result.output.split("\n")
    assert ".env" not in files
    assert "id_rsa" not in files
    assert "cert.pem" not in files
    assert "secrets.json" not in files
    assert "README.md" in files


@pytest.mark.asyncio
async def test_read_project_file_b64_rejects_secret_filename(tmp_project):
    (Path(tmp_project) / ".env").write_text("MERT_SWARM_API_KEY=sirri\n")
    result = await read_project_file_b64(".env", tmp_project)
    assert not result.ok
    assert result.exit_code == 403


@pytest.mark.asyncio
async def test_list_project_files_prunes_excluded_dirs_without_descending(tmp_project, monkeypatch):
    """Mert'in canlı bulgusu (2026-12-15): "Projeyi PC'ye Kaydet" RunPod'un
    kalıcı network volume'ünde 20 saniyede "timeout" ile patlıyordu. Kök
    neden: eski `root.rglob("*")` node_modules/.venv/dist gibi hariç
    tutulan (ama gerçekte binlerce dosyalı) dizinlerin TÜM içeriğini ağ
    üzerinden gezip filtreyi ancak sonra uyguluyordu. Bu test, gerçek
    os.walk'ı sarmalayıp hiçbir ziyaret edilen dizinin node_modules
    ALTINDA olmadığını doğrudan doğrular — yani o dizine hiç İNİLMEDİĞİNİN
    kanıtı (sadece "sonuçta görünmüyor" değil).
    """
    import os as os_module

    real_walk = os_module.walk
    visited_dirs = []

    def spy_walk(top, *args, **kwargs):
        for dirpath, dirnames, filenames in real_walk(top, *args, **kwargs):
            visited_dirs.append(dirpath)
            yield dirpath, dirnames, filenames

    monkeypatch.setattr("backend.tools.sync_tools.os.walk", spy_walk)

    (Path(tmp_project) / "node_modules" / "pkg" / "deep").mkdir(parents=True)

    result = await list_project_files(tmp_project)
    assert result.ok
    assert not any("node_modules" in d for d in visited_dirs), (
        f"os.walk node_modules altına inmemeliydi, ziyaret edilenler: {visited_dirs}"
    )
