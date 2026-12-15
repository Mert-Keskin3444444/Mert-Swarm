"""desktop_update proxy testleri: gerçek ağ çağrısı yok, httpx.Response'lar bellekte kurulur."""
import httpx
import pytest
from fastapi import HTTPException

from backend.api import desktop_update


def _response(url: str, status_code: int, json_data=None, content: bytes = b"") -> httpx.Response:
    request = httpx.Request("GET", url)
    if json_data is not None:
        return httpx.Response(status_code, json=json_data, request=request)
    return httpx.Response(status_code, content=content, request=request)


class _FakeAsyncClient:
    def __init__(self, release_status=200, release_json=None, asset_status=200, asset_bytes=b"binary"):
        self._release_status = release_status
        self._release_json = release_json if release_json is not None else {"assets": []}
        self._asset_status = asset_status
        self._asset_bytes = asset_bytes

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc_info):
        return False

    async def get(self, url, headers=None):
        if "releases/latest" in url:
            return _response(url, self._release_status, json_data=self._release_json)
        return _response(url, self._asset_status, content=self._asset_bytes)


def _patch_client(monkeypatch, fake_client: _FakeAsyncClient) -> None:
    monkeypatch.setattr(desktop_update, "GITHUB_RELEASE_TOKEN", "fake-token")
    monkeypatch.setattr(desktop_update.httpx, "AsyncClient", lambda **kwargs: fake_client)


@pytest.mark.asyncio
async def test_missing_token_returns_503(monkeypatch):
    monkeypatch.setattr(desktop_update, "GITHUB_RELEASE_TOKEN", "")
    with pytest.raises(HTTPException) as exc_info:
        await desktop_update.get_latest_asset("latest.yml")
    assert exc_info.value.status_code == 503


@pytest.mark.parametrize("filename", ["../../etc/passwd", "evil.sh", "latest.yml/../x", ""])
@pytest.mark.asyncio
async def test_invalid_filename_rejected(monkeypatch, filename):
    monkeypatch.setattr(desktop_update, "GITHUB_RELEASE_TOKEN", "fake-token")
    with pytest.raises(HTTPException) as exc_info:
        await desktop_update.get_latest_asset(filename)
    assert exc_info.value.status_code == 400


@pytest.mark.asyncio
async def test_release_fetch_failure_returns_502(monkeypatch):
    _patch_client(monkeypatch, _FakeAsyncClient(release_status=404, release_json={"message": "Not Found"}))
    with pytest.raises(HTTPException) as exc_info:
        await desktop_update.get_latest_asset("latest.yml")
    assert exc_info.value.status_code == 502


@pytest.mark.asyncio
async def test_asset_not_found_returns_404(monkeypatch):
    _patch_client(monkeypatch, _FakeAsyncClient(release_json={"assets": [{"name": "other.exe", "url": "x"}]}))
    with pytest.raises(HTTPException) as exc_info:
        await desktop_update.get_latest_asset("latest.yml")
    assert exc_info.value.status_code == 404


@pytest.mark.asyncio
async def test_success_returns_asset_bytes(monkeypatch):
    release_json = {
        "assets": [{"name": "latest.yml", "url": "https://api.github.com/.../assets/1"}],
    }
    _patch_client(monkeypatch, _FakeAsyncClient(release_json=release_json, asset_bytes=b"version: 1.0.2\n"))
    result = await desktop_update.get_latest_asset("latest.yml")
    assert result.body == b"version: 1.0.2\n"
    assert result.media_type == "application/octet-stream"


@pytest.mark.asyncio
async def test_asset_download_failure_returns_502(monkeypatch):
    release_json = {"assets": [{"name": "latest.yml", "url": "https://api.github.com/.../assets/1"}]}
    _patch_client(monkeypatch, _FakeAsyncClient(release_json=release_json, asset_status=500))
    with pytest.raises(HTTPException) as exc_info:
        await desktop_update.get_latest_asset("latest.yml")
    assert exc_info.value.status_code == 502
