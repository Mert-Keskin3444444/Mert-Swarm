"""backend/api/app.py lifespan entegrasyonu — register_all_tools()/set_engine() kablolaması."""
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from backend.api import app as app_module
from backend.api import auth as auth_module


async def _noop_idle_watcher() -> None:
    return None


@pytest.mark.asyncio
async def test_lifespan_registers_tools_and_wires_engine_into_swarm_tools():
    mock_engine = MagicMock()
    mock_engine.close = AsyncMock()

    with patch("backend.api.app.init_db", new=AsyncMock()), \
         patch("backend.api.app.SwarmEngine", return_value=mock_engine), \
         patch("backend.api.app.register_all_tools") as mock_register_all, \
         patch("backend.api.app.swarm_tools.set_engine") as mock_set_engine, \
         patch("backend.api.app.idle_watcher", new=_noop_idle_watcher):
        async with app_module.lifespan(app_module.app):
            mock_register_all.assert_called_once()
            mock_set_engine.assert_called_once_with(mock_engine)
            assert app_module.engine is mock_engine


# ── API anahtarı: fail-closed davranış (güvenlik açığı kapatma) ───────────

def test_check_api_key_rejects_everything_when_unset(monkeypatch):
    monkeypatch.setattr(auth_module, "MERT_SWARM_API_KEY", "")
    with pytest.raises(HTTPException) as exc:
        app_module._check_api_key(None)
    assert exc.value.status_code == 503
    with pytest.raises(HTTPException):
        app_module._check_api_key("herhangi-bir-değer")


def test_check_api_key_rejects_wrong_key_when_set(monkeypatch):
    monkeypatch.setattr(auth_module, "MERT_SWARM_API_KEY", "gizli-anahtar")
    with pytest.raises(HTTPException) as exc:
        app_module._check_api_key("yanlış")
    assert exc.value.status_code == 401
    with pytest.raises(HTTPException):
        app_module._check_api_key(None)


def test_check_api_key_accepts_correct_key_when_set(monkeypatch):
    monkeypatch.setattr(auth_module, "MERT_SWARM_API_KEY", "gizli-anahtar")
    app_module._check_api_key("gizli-anahtar")  # exception atmamalı


def test_agents_status_endpoint_fails_closed_without_key(monkeypatch):
    monkeypatch.setattr(auth_module, "MERT_SWARM_API_KEY", "")
    with TestClient(app_module.app, raise_server_exceptions=False) as client:
        resp = client.get("/agents/status")
    assert resp.status_code == 503


def test_agents_status_endpoint_requires_correct_key_when_set(monkeypatch):
    monkeypatch.setattr(auth_module, "MERT_SWARM_API_KEY", "gizli-anahtar")
    with TestClient(app_module.app, raise_server_exceptions=False) as client:
        rejected = client.get("/agents/status", headers={"x-api-key": "wrong"})
        accepted = client.get("/agents/status", headers={"x-api-key": "gizli-anahtar"})
    assert rejected.status_code == 401
    assert accepted.status_code == 200


def test_websocket_rejects_connection_when_key_unset(monkeypatch):
    monkeypatch.setattr(auth_module, "MERT_SWARM_API_KEY", "")
    client = TestClient(app_module.app)
    with pytest.raises(Exception), client.websocket_connect("/ws"):  # noqa: B017
        pass


def test_websocket_rejects_wrong_key(monkeypatch):
    monkeypatch.setattr(auth_module, "MERT_SWARM_API_KEY", "gizli-anahtar")
    client = TestClient(app_module.app)
    with pytest.raises(Exception), client.websocket_connect("/ws?api_key=wrong"):  # noqa: B017
        pass


def test_websocket_accepts_correct_key(monkeypatch):
    monkeypatch.setattr(auth_module, "MERT_SWARM_API_KEY", "gizli-anahtar")
    client = TestClient(app_module.app)
    with client.websocket_connect("/ws?api_key=gizli-anahtar") as ws:
        msg = ws.receive_json()
        assert msg["type"] == "status_update"


# ── dispatch() zaman aşımı/delegasyon döngüsü → temiz HTTP/WS hatası ───────

def test_api_chat_returns_504_on_dispatch_timeout(monkeypatch):
    """Y1'in canlı A40 testinde bulduğu hata: dispatch() TimeoutError fırlatınca
    /api/chat önceden çıplak 500 dönüyordu — artık temiz 504 dönmeli."""
    monkeypatch.setattr(auth_module, "MERT_SWARM_API_KEY", "gizli-anahtar")
    with TestClient(app_module.app, raise_server_exceptions=False) as client:
        mock_engine = MagicMock()
        mock_engine.dispatch = AsyncMock(side_effect=TimeoutError())
        mock_engine.close = AsyncMock()
        monkeypatch.setattr(app_module, "engine", mock_engine)
        resp = client.post(
            "/api/chat",
            json={"role": "koordinator", "message": "merhaba"},
            headers={"x-api-key": "gizli-anahtar"},
        )
    assert resp.status_code == 504


def test_api_chat_returns_409_on_delegation_cycle(monkeypatch):
    monkeypatch.setattr(auth_module, "MERT_SWARM_API_KEY", "gizli-anahtar")
    with TestClient(app_module.app, raise_server_exceptions=False) as client:
        mock_engine = MagicMock()
        mock_engine.dispatch = AsyncMock(side_effect=app_module.DelegationCycleError("h1"))
        mock_engine.close = AsyncMock()
        monkeypatch.setattr(app_module, "engine", mock_engine)
        resp = client.post(
            "/api/chat",
            json={"role": "koordinator", "message": "merhaba"},
            headers={"x-api-key": "gizli-anahtar"},
        )
    assert resp.status_code == 409


def test_websocket_sends_error_event_on_dispatch_timeout(monkeypatch):
    monkeypatch.setattr(auth_module, "MERT_SWARM_API_KEY", "gizli-anahtar")
    client = TestClient(app_module.app)
    with client.websocket_connect("/ws?api_key=gizli-anahtar") as ws:
        mock_engine = MagicMock()
        mock_engine.get_status_snapshot.return_value = {}

        async def _raising_stream_dispatch(role, message):
            raise TimeoutError()
            yield  # pragma: no cover - jeneratörü işaretlemek için

        mock_engine.stream_dispatch = _raising_stream_dispatch
        mock_engine.close = AsyncMock()
        monkeypatch.setattr(app_module, "engine", mock_engine)

        ws.receive_json()  # ilk status_update
        ws.send_json({"type": "chat", "role": "koordinator", "message": "merhaba"})
        ws.receive_json()  # stream_start
        error_event = ws.receive_json()
    assert error_event["type"] == "error"
    assert "zaman aşımına" in error_event["message"]


# ── /api/reset — masaüstü "yeni sohbet/konu" eylemi ─────────────────────────

def test_api_reset_without_role_resets_all_agents(monkeypatch):
    monkeypatch.setattr(auth_module, "MERT_SWARM_API_KEY", "gizli-anahtar")
    with TestClient(app_module.app, raise_server_exceptions=False) as client:
        mock_engine = MagicMock()
        mock_engine.reset_all_agents = AsyncMock()
        mock_engine.get_status_snapshot.return_value = {}
        mock_engine.close = AsyncMock()
        monkeypatch.setattr(app_module, "engine", mock_engine)
        resp = client.post("/api/reset", json={}, headers={"x-api-key": "gizli-anahtar"})
    assert resp.status_code == 200
    assert resp.json() == {"reset": "all"}
    mock_engine.reset_all_agents.assert_awaited_once()


def test_api_reset_with_role_resets_only_that_agent(monkeypatch):
    monkeypatch.setattr(auth_module, "MERT_SWARM_API_KEY", "gizli-anahtar")
    with TestClient(app_module.app, raise_server_exceptions=False) as client:
        mock_engine = MagicMock()
        mock_engine.reset_agent = AsyncMock()
        mock_engine.get_status_snapshot.return_value = {}
        mock_engine.close = AsyncMock()
        monkeypatch.setattr(app_module, "engine", mock_engine)
        resp = client.post("/api/reset", json={"role": "h1"}, headers={"x-api-key": "gizli-anahtar"})
    assert resp.status_code == 200
    assert resp.json() == {"reset": "h1"}
    mock_engine.reset_agent.assert_awaited_once_with(app_module.AgentRole.H1)


def test_api_reset_rejects_unknown_role(monkeypatch):
    monkeypatch.setattr(auth_module, "MERT_SWARM_API_KEY", "gizli-anahtar")
    with TestClient(app_module.app, raise_server_exceptions=False) as client:
        resp = client.post(
            "/api/reset", json={"role": "bilinmeyen_rol"}, headers={"x-api-key": "gizli-anahtar"}
        )
    assert resp.status_code == 400


def test_api_reset_fails_closed_without_key(monkeypatch):
    monkeypatch.setattr(auth_module, "MERT_SWARM_API_KEY", "")
    with TestClient(app_module.app, raise_server_exceptions=False) as client:
        resp = client.post("/api/reset", json={})
    assert resp.status_code == 503


def test_websocket_reset_message_resets_all_agents(monkeypatch):
    monkeypatch.setattr(auth_module, "MERT_SWARM_API_KEY", "gizli-anahtar")
    client = TestClient(app_module.app)
    with client.websocket_connect("/ws?api_key=gizli-anahtar") as ws:
        mock_engine = MagicMock()
        mock_engine.reset_all_agents = AsyncMock()
        mock_engine.get_status_snapshot.return_value = {}
        mock_engine.close = AsyncMock()
        monkeypatch.setattr(app_module, "engine", mock_engine)

        ws.receive_json()  # ilk status_update
        ws.send_json({"type": "reset"})
        reset_done = ws.receive_json()
    assert reset_done == {"type": "reset_done", "reset": "all"}
    mock_engine.reset_all_agents.assert_awaited_once()


def test_websocket_reset_message_with_role_resets_only_that_agent(monkeypatch):
    monkeypatch.setattr(auth_module, "MERT_SWARM_API_KEY", "gizli-anahtar")
    client = TestClient(app_module.app)
    with client.websocket_connect("/ws?api_key=gizli-anahtar") as ws:
        mock_engine = MagicMock()
        mock_engine.reset_agent = AsyncMock()
        mock_engine.get_status_snapshot.return_value = {}
        mock_engine.close = AsyncMock()
        monkeypatch.setattr(app_module, "engine", mock_engine)

        ws.receive_json()  # ilk status_update
        ws.send_json({"type": "reset", "role": "h2"})
        reset_done = ws.receive_json()
    assert reset_done == {"type": "reset_done", "reset": "h2"}
    mock_engine.reset_agent.assert_awaited_once_with(app_module.AgentRole.H2)


def test_websocket_reset_message_rejects_unknown_role(monkeypatch):
    monkeypatch.setattr(auth_module, "MERT_SWARM_API_KEY", "gizli-anahtar")
    client = TestClient(app_module.app)
    with client.websocket_connect("/ws?api_key=gizli-anahtar") as ws:
        ws.receive_json()  # ilk status_update
        ws.send_json({"type": "reset", "role": "bilinmeyen_rol"})
        error_event = ws.receive_json()
    assert error_event["type"] == "error"


def test_desktop_update_route_is_intentionally_unauthenticated(monkeypatch):
    """Bilinçli açık uç: /api/desktop/latest, _check_api_key'den geçmez —
    kendi GITHUB_RELEASE_TOKEN kontrolünü kendi yapar (403/503 farklı sebepten)."""
    monkeypatch.setattr(auth_module, "MERT_SWARM_API_KEY", "")
    with TestClient(app_module.app, raise_server_exceptions=False) as client:
        resp = client.get("/api/desktop/latest/MertSwarmSetup.exe")
    assert "MERT_SWARM_API_KEY" not in resp.text
