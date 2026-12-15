"""Yerel klasör köprüsü REST API'si — masaüstü istemcinin projeyi kullanıcının
seçtiği PC klasörüne indirebilmesi için (bkz. backend/tools/sync_tools.py).

Ağır GPU/derleme işleri burada YOKTUR: sadece RunPod kalıcı diskindeki proje
dosyalarının salt-okunur listelenmesi/okunması. Yazma/derleme hep RunPod'da kalır.
"""
import os

from fastapi import APIRouter, Header, HTTPException, Query, status

from backend.tools.sync_tools import list_project_files, read_project_file_b64

# UI_DIST ile aynı konvansiyon (backend/api/app.py) — "proje" RunPod'daki
# kalıcı repo kökü.
PROJECT_ROOT = os.getenv("MERT_SWARM_PROJECT_ROOT", "/workspace/mert-swarm")

router = APIRouter(prefix="/api/project", tags=["project-sync"])


def _check_api_key(key: str | None) -> None:
    api_key = os.getenv("MERT_SWARM_API_KEY", "")
    if api_key and key != api_key:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Geçersiz API anahtarı.")


@router.get("/files")
async def get_project_files(x_api_key: str | None = Header(default=None)) -> dict:
    _check_api_key(x_api_key)
    result = await list_project_files(PROJECT_ROOT)
    if not result.ok:
        raise HTTPException(status.HTTP_404_NOT_FOUND, result.output)
    files = [line for line in result.output.split("\n") if line]
    return {"root": PROJECT_ROOT, "files": files}


@router.get("/file")
async def get_project_file(
    path: str = Query(..., description="Proje köküne göre göreli dosya yolu."),
    x_api_key: str | None = Header(default=None),
) -> dict:
    _check_api_key(x_api_key)
    result = await read_project_file_b64(path, PROJECT_ROOT)
    if not result.ok:
        raise HTTPException(result.exit_code or status.HTTP_400_BAD_REQUEST, result.output)
    return {"path": path, "content_b64": result.output}
