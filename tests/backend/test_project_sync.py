"""project_sync.py router testleri — endpoint fonksiyonları doğrudan çağrılır."""
import base64
from pathlib import Path

import pytest
from fastapi import HTTPException

from backend.api import auth as auth_module
from backend.api import project_sync

_TEST_KEY = "test-anahtari-123"


@pytest.fixture
def tmp_project(tmp_path: Path, monkeypatch) -> str:
    (tmp_path / "README.md").write_text("# Proje\n")
    monkeypatch.setattr(project_sync, "PROJECT_ROOT", str(tmp_path))
    # check_api_key fail-closed: testler kendi anahtarını yapılandırıp kullanır.
    monkeypatch.setattr(auth_module, "MERT_SWARM_API_KEY", _TEST_KEY)
    return str(tmp_path)


@pytest.mark.asyncio
async def test_get_project_files_lists_root(tmp_project):
    result = await project_sync.get_project_files(x_api_key=_TEST_KEY)
    assert result["root"] == tmp_project
    assert "README.md" in result["files"]


@pytest.mark.asyncio
async def test_get_project_files_missing_root_404(tmp_path, monkeypatch):
    monkeypatch.setattr(project_sync, "PROJECT_ROOT", str(tmp_path / "nope"))
    monkeypatch.setattr(auth_module, "MERT_SWARM_API_KEY", _TEST_KEY)
    with pytest.raises(HTTPException) as exc_info:
        await project_sync.get_project_files(x_api_key=_TEST_KEY)
    assert exc_info.value.status_code == 404


@pytest.mark.asyncio
async def test_get_project_file_returns_b64(tmp_project):
    result = await project_sync.get_project_file(path="README.md", x_api_key=_TEST_KEY)
    assert result["path"] == "README.md"
    assert base64.b64decode(result["content_b64"]) == b"# Proje\n"


@pytest.mark.asyncio
async def test_get_project_file_traversal_rejected(tmp_project):
    with pytest.raises(HTTPException) as exc_info:
        await project_sync.get_project_file(path="../../etc/passwd", x_api_key=_TEST_KEY)
    assert exc_info.value.status_code == 403


@pytest.mark.asyncio
async def test_get_project_file_not_found(tmp_project):
    with pytest.raises(HTTPException) as exc_info:
        await project_sync.get_project_file(path="nope.txt", x_api_key=_TEST_KEY)
    assert exc_info.value.status_code == 404


@pytest.mark.asyncio
async def test_api_key_enforced_when_configured(tmp_project):
    with pytest.raises(HTTPException) as exc_info:
        await project_sync.get_project_files(x_api_key="wrong")
    assert exc_info.value.status_code == 401
    # Doğru anahtarla sorunsuz çalışmalı.
    result = await project_sync.get_project_files(x_api_key=_TEST_KEY)
    assert "README.md" in result["files"]


@pytest.mark.asyncio
async def test_api_key_rejects_everything_when_unset(tmp_project, monkeypatch):
    """KK bulgusu: project_sync kendi fail-open kontrolünü kaldırdı, artık
    backend/api/auth.py'deki merkezi fail-closed check_api_key'i kullanıyor —
    bkz. tests/backend/test_app.py::test_check_api_key_rejects_everything_when_unset."""
    monkeypatch.setattr(auth_module, "MERT_SWARM_API_KEY", "")
    with pytest.raises(HTTPException) as exc_info:
        await project_sync.get_project_files(x_api_key=None)
    assert exc_info.value.status_code == 503
    with pytest.raises(HTTPException) as exc_info:
        await project_sync.get_project_file(path="README.md", x_api_key=None)
    assert exc_info.value.status_code == 503
