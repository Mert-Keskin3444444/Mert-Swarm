"""Private GitHub repo'daki electron-updater release asset'lerini proxy'ler.

electron-updater runtime'da (kullanıcının makinesinde) güncelleme kontrolü
için GitHub Releases API'sine istek atar. Repo PRIVATE olduğundan auth'suz
istek 404 döner ve `main.js`'teki `.catch()` yüzünden sessizce başarısız olur
(build-time publish token'ı bunu kapsamaz — o sadece CI'da release YÜKLEMEK
için kullanılır).

Token'ı .exe'ye GÖMMEK yerine (o zaman her kullanıcının makinesinde okuma
yetkili bir GitHub token dolaşır), bu proxy sunucu tarafında (RunPod pod'unda,
`GITHUB_RELEASE_TOKEN` ortam değişkenindeki salt-okunur bir PAT ile) GitHub
API'sine istek atar ve asset byte'larını olduğu gibi forward eder. `main.js`
electron-updater'ı "generic" sağlayıcıyla bu endpoint'e (`/api/desktop/latest`)
yönlendirir.
"""
import os
import re

import httpx
from fastapi import APIRouter, HTTPException, Response, status

GITHUB_OWNER = os.getenv("GITHUB_RELEASE_OWNER", "Mert-Keskin3444444")
GITHUB_REPO = os.getenv("GITHUB_RELEASE_REPO", "Mert-Swarm")
GITHUB_RELEASE_TOKEN = os.getenv("GITHUB_RELEASE_TOKEN", "")

_GITHUB_API = "https://api.github.com"
# electron-updater generic provider'ın isteyebileceği dosyalar: latest.yml
# (+ latest-<arch>.yml varyantları), NSIS installer .exe'si ve .blockmap'i.
_ALLOWED_FILENAME = re.compile(r"^[A-Za-z0-9._-]+\.(?:yml|yaml|exe|blockmap)$")

router = APIRouter(prefix="/api/desktop/latest", tags=["desktop-update"])


async def _fetch_latest_release(client: httpx.AsyncClient) -> dict:
    resp = await client.get(
        f"{_GITHUB_API}/repos/{GITHUB_OWNER}/{GITHUB_REPO}/releases/latest",
        headers={
            "Authorization": f"token {GITHUB_RELEASE_TOKEN}",
            "Accept": "application/vnd.github+json",
        },
    )
    resp.raise_for_status()
    return resp.json()


@router.get("/{filename}")
async def get_latest_asset(filename: str) -> Response:
    """electron-updater'ın generic provider'ı için tek bir release asset'i döner."""
    if not GITHUB_RELEASE_TOKEN:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE, "GITHUB_RELEASE_TOKEN ayarlanmamış."
        )
    if not _ALLOWED_FILENAME.fullmatch(filename):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Geçersiz dosya adı.")

    async with httpx.AsyncClient(timeout=30.0, follow_redirects=True) as client:
        try:
            release = await _fetch_latest_release(client)
        except httpx.HTTPStatusError as e:
            raise HTTPException(
                status.HTTP_502_BAD_GATEWAY,
                f"GitHub release alınamadı: {e.response.status_code}",
            ) from e
        except httpx.HTTPError as e:
            raise HTTPException(status.HTTP_502_BAD_GATEWAY, f"GitHub'a ulaşılamadı: {e}") from e

        asset = next((a for a in release.get("assets", []) if a.get("name") == filename), None)
        if asset is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, f"Asset bulunamadı: {filename}")

        try:
            asset_resp = await client.get(
                asset["url"],
                headers={
                    "Authorization": f"token {GITHUB_RELEASE_TOKEN}",
                    "Accept": "application/octet-stream",
                },
            )
            asset_resp.raise_for_status()
        except httpx.HTTPError as e:
            raise HTTPException(status.HTTP_502_BAD_GATEWAY, f"Asset indirilemedi: {e}") from e

        return Response(content=asset_resp.content, media_type="application/octet-stream")
