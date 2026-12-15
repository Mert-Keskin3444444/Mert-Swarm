"""backend/api/app.py lifespan entegrasyonu — register_all_tools()/set_engine() kablolaması."""
import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from backend.api import app as app_module


async def _noop_idle_watcher() -> None:
    return None


async def _noop_vllm_watcher() -> None:
    return None


@pytest.mark.asyncio
async def test_lifespan_registers_tools_and_wires_engine_into_swarm_tools():
    mock_engine = MagicMock()
    mock_engine.close = AsyncMock()

    with patch("backend.api.app.init_db", new=AsyncMock()), \
         patch("backend.api.app.SwarmEngine", return_value=mock_engine), \
         patch("backend.api.app.register_all_tools") as mock_register_all, \
         patch("backend.api.app.swarm_tools.set_engine") as mock_set_engine, \
         patch("backend.api.app.idle_watcher", new=_noop_idle_watcher), \
         patch("backend.api.app._vllm_readiness_watcher", new=_noop_vllm_watcher):
        async with app_module.lifespan(app_module.app):
            mock_register_all.assert_called_once()
            mock_set_engine.assert_called_once_with(mock_engine)
            assert app_module.engine is mock_engine


# ── vLLM soğuk başlangıcı: FastAPI onu beklemeden açılır, /health durumu
#    yansıtır (FAZ 3 "fast boot" — Yönetici 1) ───────────────────────────

def test_health_reports_vllm_ready_field(monkeypatch):
    monkeypatch.setattr(app_module, "_vllm_readiness_watcher", _noop_vllm_watcher)
    monkeypatch.setattr(app_module, "_vllm_ready", False)
    with TestClient(app_module.app) as client:
        resp = client.get("/health")
    assert resp.status_code == 200
    assert resp.json()["vllm_ready"] is False


def test_health_reports_vllm_ready_true_once_watcher_sets_it(monkeypatch):
    # Gerçek lifespan içindeki _vllm_readiness_watcher burada boşa çıkarılır,
    # yoksa localhost:8000'e bağlanamayan gerçek yoklayıcı _vllm_ready'i hemen
    # False'a çeker ve bu test tam da ayarladığımız True değerini ezer.
    monkeypatch.setattr(app_module, "_vllm_readiness_watcher", _noop_vllm_watcher)
    monkeypatch.setattr(app_module, "_vllm_ready", True)
    with TestClient(app_module.app) as client:
        resp = client.get("/health")
    assert resp.json()["vllm_ready"] is True


@pytest.mark.asyncio
async def test_vllm_readiness_watcher_sets_true_on_200(monkeypatch):
    monkeypatch.setattr(app_module, "_vllm_ready", False)

    class _FakeClient:
        def __init__(self, *a, **kw):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def get(self, url):
            return httpx.Response(200, request=httpx.Request("GET", url))

    monkeypatch.setattr(app_module.httpx, "AsyncClient", _FakeClient)
    task = asyncio.create_task(app_module._vllm_readiness_watcher())
    try:
        for _ in range(50):
            if app_module._vllm_ready:
                break
            await asyncio.sleep(0.01)
        assert app_module._vllm_ready is True
    finally:
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task


@pytest.mark.asyncio
async def test_vllm_readiness_watcher_sets_false_on_connection_error(monkeypatch):
    monkeypatch.setattr(app_module, "_vllm_ready", True)

    class _FailingClient:
        def __init__(self, *a, **kw):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def get(self, url):
            raise httpx.ConnectError("vLLM henüz ayakta değil", request=httpx.Request("GET", url))

    monkeypatch.setattr(app_module.httpx, "AsyncClient", _FailingClient)
    task = asyncio.create_task(app_module._vllm_readiness_watcher())
    try:
        for _ in range(50):
            if app_module._vllm_ready is False:
                break
            await asyncio.sleep(0.01)
        assert app_module._vllm_ready is False
    finally:
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task


# ── API anahtarı: fail-closed davranış (güvenlik açığı kapatma) ───────────

def test_check_api_key_rejects_everything_when_unset(monkeypatch):
    monkeypatch.setattr(app_module, "MERT_SWARM_API_KEY", "")
    with pytest.raises(HTTPException) as exc:
        app_module._check_api_key(None)
    assert exc.value.status_code == 503
    with pytest.raises(HTTPException):
        app_module._check_api_key("herhangi-bir-değer")


def test_check_api_key_rejects_wrong_key_when_set(monkeypatch):
    monkeypatch.setattr(app_module, "MERT_SWARM_API_KEY", "gizli-anahtar")
    with pytest.raises(HTTPException) as exc:
        app_module._check_api_key("yanlış")
    assert exc.value.status_code == 401
    with pytest.raises(HTTPException):
        app_module._check_api_key(None)


def test_check_api_key_accepts_correct_key_when_set(monkeypatch):
    monkeypatch.setattr(app_module, "MERT_SWARM_API_KEY", "gizli-anahtar")
    app_module._check_api_key("gizli-anahtar")  # exception atmamalı


def test_agents_status_endpoint_fails_closed_without_key(monkeypatch):
    monkeypatch.setattr(app_module, "MERT_SWARM_API_KEY", "")
    with TestClient(app_module.app, raise_server_exceptions=False) as client:
        resp = client.get("/agents/status")
    assert resp.status_code == 503


def test_agents_status_endpoint_requires_correct_key_when_set(monkeypatch):
    monkeypatch.setattr(app_module, "MERT_SWARM_API_KEY", "gizli-anahtar")
    with TestClient(app_module.app, raise_server_exceptions=False) as client:
        rejected = client.get("/agents/status", headers={"x-api-key": "wrong"})
        accepted = client.get("/agents/status", headers={"x-api-key": "gizli-anahtar"})
    assert rejected.status_code == 401
    assert accepted.status_code == 200


def test_websocket_rejects_connection_when_key_unset(monkeypatch):
    monkeypatch.setattr(app_module, "MERT_SWARM_API_KEY", "")
    client = TestClient(app_module.app)
    with pytest.raises(Exception), client.websocket_connect("/ws"):  # noqa: B017
        pass


def test_websocket_rejects_wrong_key(monkeypatch):
    monkeypatch.setattr(app_module, "MERT_SWARM_API_KEY", "gizli-anahtar")
    client = TestClient(app_module.app)
    with pytest.raises(Exception), client.websocket_connect("/ws?api_key=wrong"):  # noqa: B017
        pass


def test_websocket_accepts_correct_key(monkeypatch):
    monkeypatch.setattr(app_module, "MERT_SWARM_API_KEY", "gizli-anahtar")
    client = TestClient(app_module.app)
    with client.websocket_connect("/ws?api_key=gizli-anahtar") as ws:
        msg = ws.receive_json()
        assert msg["type"] == "status_update"


def test_desktop_update_route_is_intentionally_unauthenticated(monkeypatch):
    """Bilinçli açık uç: /api/desktop/latest, _check_api_key'den geçmez —
    kendi GITHUB_RELEASE_TOKEN kontrolünü kendi yapar (403/503 farklı sebepten)."""
    monkeypatch.setattr(app_module, "MERT_SWARM_API_KEY", "")
    with TestClient(app_module.app, raise_server_exceptions=False) as client:
        resp = client.get("/api/desktop/latest/MertSwarmSetup.exe")
    assert "MERT_SWARM_API_KEY" not in resp.text
