"""backend/api/app.py lifespan entegrasyonu — register_all_tools()/set_engine() kablolaması."""
import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from backend.api import app as app_module
from backend.api import auth as auth_module
from backend.tools import local_exec_tools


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


@pytest.mark.asyncio
async def test_lifespan_wires_local_exec_client_checker_to_ws_clients(monkeypatch):
    """KK'nin sorduğu senaryo: masaüstü istemci hiç bağlı değilken/koparsa
    local_exec bir cevap için LOCAL_EXEC_TIMEOUT (120sn) beklememeli — lifespan,
    `_ws_clients` listesine bakan bir client-checker'ı local_exec_tools'a
    bağlamalı, böylece istemci yokken istek anında (503 ile) başarısız olur."""
    mock_engine = MagicMock()
    mock_engine.close = AsyncMock()
    monkeypatch.setattr(local_exec_tools, "set_client_checker", MagicMock(wraps=local_exec_tools.set_client_checker))

    with patch("backend.api.app.init_db", new=AsyncMock()), \
         patch("backend.api.app.SwarmEngine", return_value=mock_engine), \
         patch("backend.api.app.register_all_tools"), \
         patch("backend.api.app.idle_watcher", new=_noop_idle_watcher), \
         patch("backend.api.app._vllm_readiness_watcher", new=_noop_vllm_watcher):
        async with app_module.lifespan(app_module.app):
            local_exec_tools.set_client_checker.assert_called_once()
            assert app_module._ws_clients == []

            result = await local_exec_tools.local_fs_read("C:\\x.txt", role="h1")
            assert not result.ok
            assert result.exit_code == 503  # 120sn timeout değil, anında reddedildi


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


# ── /health → vllm_stage: masaüstü açılış ekranı için vllm.log'un son
#    anlamlı satırının secret-redakte özeti (v1.1.3 — canlı A40 bulgusu) ──

def test_health_vllm_stage_is_none_when_log_path_unset(monkeypatch):
    monkeypatch.setattr(app_module, "_vllm_readiness_watcher", _noop_vllm_watcher)
    monkeypatch.setattr(app_module, "VLLM_LOG_PATH", "")
    with TestClient(app_module.app) as client:
        resp = client.get("/health")
    assert resp.json()["vllm_stage"] is None


def test_health_vllm_stage_reports_last_nonempty_log_line(tmp_path, monkeypatch):
    log_file = tmp_path / "vllm.log"
    log_file.write_text("INFO vLLM başlatılıyor...\nINFO Model VRAM'e yükleniyor\n\n")
    monkeypatch.setattr(app_module, "_vllm_readiness_watcher", _noop_vllm_watcher)
    monkeypatch.setattr(app_module, "VLLM_LOG_PATH", str(log_file))
    with TestClient(app_module.app) as client:
        resp = client.get("/health")
    assert resp.json()["vllm_stage"] == "INFO Model VRAM'e yükleniyor"


def test_health_vllm_stage_redacts_secret_looking_tokens(tmp_path, monkeypatch):
    log_file = tmp_path / "vllm.log"
    secret = "a" * 32
    log_file.write_text(f"INFO served with api_key={secret}\n")
    monkeypatch.setattr(app_module, "_vllm_readiness_watcher", _noop_vllm_watcher)
    monkeypatch.setattr(app_module, "VLLM_LOG_PATH", str(log_file))
    with TestClient(app_module.app) as client:
        resp = client.get("/health")
    stage = resp.json()["vllm_stage"]
    assert secret not in stage
    assert "[redacted]" in stage


def test_health_vllm_stage_does_not_redact_known_model_names(tmp_path, monkeypatch):
    """KK bulgusu (PR #64 incelemesi): secret-redaksiyon regex'i
    "Qwen3-Coder-30B-A3B-Instruct-AWQ" gibi model adlarını da yanlışlıkla
    [redacted] yapıyordu — hangi modelin yüklendiğini görmek teşhis için
    değerli, secret değil."""
    log_file = tmp_path / "vllm.log"
    log_file.write_text(
        "INFO [vLLM] Model: QuantTrio/Qwen3-Coder-30B-A3B-Instruct-AWQ\n"
    )
    monkeypatch.setattr(app_module, "_vllm_readiness_watcher", _noop_vllm_watcher)
    monkeypatch.setattr(app_module, "VLLM_LOG_PATH", str(log_file))
    with TestClient(app_module.app) as client:
        resp = client.get("/health")
    stage = resp.json()["vllm_stage"]
    assert "[redacted]" not in stage
    assert "Qwen3-Coder-30B-A3B-Instruct-AWQ" in stage


def test_health_vllm_stage_still_redacts_real_secret_next_to_model_name(tmp_path, monkeypatch):
    """Model adı için tanınan istisna, gerçek bir secret'ı korumamalı —
    sadece katalogdaki bilinen model kimlikleriyle eşleşen token'lar serbest."""
    log_file = tmp_path / "vllm.log"
    secret = "c" * 32
    log_file.write_text(
        f"INFO [vLLM] Model: QuantTrio/Qwen3-Coder-30B-A3B-Instruct-AWQ api_key={secret}\n"
    )
    monkeypatch.setattr(app_module, "_vllm_readiness_watcher", _noop_vllm_watcher)
    monkeypatch.setattr(app_module, "VLLM_LOG_PATH", str(log_file))
    with TestClient(app_module.app) as client:
        resp = client.get("/health")
    stage = resp.json()["vllm_stage"]
    assert "Qwen3-Coder-30B-A3B-Instruct-AWQ" in stage
    assert secret not in stage
    assert "[redacted]" in stage


def test_health_vllm_stage_is_none_when_log_file_missing(monkeypatch):
    monkeypatch.setattr(app_module, "_vllm_readiness_watcher", _noop_vllm_watcher)
    monkeypatch.setattr(app_module, "VLLM_LOG_PATH", "/nonexistent/path/vllm.log")
    with TestClient(app_module.app) as client:
        resp = client.get("/health")
    assert resp.json()["vllm_stage"] is None


def test_health_vllm_stage_prefers_error_line_over_later_status_line(tmp_path, monkeypatch):
    # v1.1.6 — mert'in canlı bulgusu: vLLM çökünce vllm_stage sadece
    # supervisor'ın "yeniden denenecek" satırını gösteriyordu, GERÇEK hatayı
    # (ModuleNotFoundError vb.) değil. Artık en son hata/traceback satırı,
    # ondan sonra gelen durum satırlarına tercih ediliyor.
    log_file = tmp_path / "vllm.log"
    log_file.write_text(
        "ModuleNotFoundError: No module named 'vllm'\n"
        "=== [vLLM supervisor] süreç sonlandı (exit=1) ===\n"
        "=== [vLLM supervisor] 40s sonra yeniden denenecek ===\n"
    )
    monkeypatch.setattr(app_module, "_vllm_readiness_watcher", _noop_vllm_watcher)
    monkeypatch.setattr(app_module, "VLLM_LOG_PATH", str(log_file))
    with TestClient(app_module.app) as client:
        resp = client.get("/health")
    assert "ModuleNotFoundError" in resp.json()["vllm_stage"]


def test_api_vllm_logs_fails_closed_without_key(monkeypatch):
    monkeypatch.setattr(auth_module, "MERT_SWARM_API_KEY", "")
    with TestClient(app_module.app, raise_server_exceptions=False) as client:
        resp = client.get("/api/vllm/logs")
    assert resp.status_code == 503


def test_api_vllm_logs_returns_tail_and_redacts_secrets(tmp_path, monkeypatch):
    log_file = tmp_path / "vllm.log"
    secret = "b" * 32
    log_file.write_text(f"line 1\nline 2\napi_key={secret}\n")
    monkeypatch.setattr(app_module, "_vllm_readiness_watcher", _noop_vllm_watcher)
    monkeypatch.setattr(app_module, "VLLM_LOG_PATH", str(log_file))
    monkeypatch.setattr(auth_module, "MERT_SWARM_API_KEY", "gizli-anahtar")
    with TestClient(app_module.app) as client:
        resp = client.get("/api/vllm/logs", headers={"x-api-key": "gizli-anahtar"})
    assert resp.status_code == 200
    lines = resp.json()["lines"]
    assert lines[0] == "line 1"
    assert secret not in lines[-1]
    assert "[redacted]" in lines[-1]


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


def test_websocket_auth_uses_shared_check_api_key(monkeypatch):
    """/ws, REST uçlarıyla AYNI _check_api_key'i (fail-closed + secrets.compare_digest
    sabit-zamanlı karşılaştırma) kullanmalı — önceden düz `!=` kullanıyordu, bu da
    RunPod'un herkese açık proxy URL'sinde zamanlama saldırısına karşı korumasızdı.
    """
    monkeypatch.setattr(auth_module, "MERT_SWARM_API_KEY", "gizli-anahtar")
    calls = []
    original = app_module._check_api_key

    def spy(key):
        calls.append(key)
        return original(key)

    monkeypatch.setattr(app_module, "_check_api_key", spy)
    client = TestClient(app_module.app)
    with client.websocket_connect("/ws?api_key=gizli-anahtar"):
        pass
    assert calls == ["gizli-anahtar"]


def test_websocket_disconnect_triggers_local_exec_cancel_when_last_client(monkeypatch):
    """KK'nin sorduğu senaryo: masaüstü istemci bir local_exec isteği gönderildikten
    SONRA, yanıt vermeden kopar. `websocket_endpoint`'in `finally` bloğu, son
    istemci de ayrılınca `cancel_all_pending()`'i çağırmalı — böylece bekleyen
    istekler LOCAL_EXEC_TIMEOUT (120sn) yerine bağlantı koptuğu anda başarısız
    olur."""
    monkeypatch.setattr(auth_module, "MERT_SWARM_API_KEY", "gizli-anahtar")
    cancel_calls = []
    monkeypatch.setattr(
        local_exec_tools, "cancel_all_pending",
        lambda *a, **kw: cancel_calls.append(True) or 0,
    )
    client = TestClient(app_module.app)
    with client.websocket_connect("/ws?api_key=gizli-anahtar"):
        pass  # bağlanır, context'ten çıkınca kopar (tek istemci)

    assert cancel_calls == [True]
    assert not app_module._ws_clients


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


def test_api_chat_returns_503_on_max_tool_iterations(monkeypatch):
    """H1'in PR #82'si: MAX_TOOL_ITERATIONS turunda da bitmeyen bir görev
    artık MaxToolIterationsError fırlatıyor — /api/chat bunu çıplak 500
    yerine temiz 503'e çevirmeli (PR #36'nın aynı deseni)."""
    monkeypatch.setattr(auth_module, "MERT_SWARM_API_KEY", "gizli-anahtar")
    with TestClient(app_module.app, raise_server_exceptions=False) as client:
        mock_engine = MagicMock()
        mock_engine.dispatch = AsyncMock(side_effect=app_module.MaxToolIterationsError("h1"))
        mock_engine.close = AsyncMock()
        monkeypatch.setattr(app_module, "engine", mock_engine)
        resp = client.post(
            "/api/chat",
            json={"role": "koordinator", "message": "merhaba"},
            headers={"x-api-key": "gizli-anahtar"},
        )
    assert resp.status_code == 503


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
        # PR #68'den önce burada bağlantı "streaming" durumunda kilitli
        # kalıyordu: error event'ten sonra stream_end hiç gönderilmiyordu.
        stream_end_event = ws.receive_json()
    assert error_event["type"] == "error"
    assert "zaman aşımına" in error_event["message"]
    assert stream_end_event["type"] == "stream_end"


def test_websocket_sends_stream_end_after_error_on_delegation_cycle(monkeypatch):
    monkeypatch.setattr(auth_module, "MERT_SWARM_API_KEY", "gizli-anahtar")
    client = TestClient(app_module.app)
    with client.websocket_connect("/ws?api_key=gizli-anahtar") as ws:
        mock_engine = MagicMock()
        mock_engine.get_status_snapshot.return_value = {}

        async def _raising_stream_dispatch(role, message):
            raise app_module.DelegationCycleError("h1")
            yield  # pragma: no cover - jeneratörü işaretlemek için

        mock_engine.stream_dispatch = _raising_stream_dispatch
        mock_engine.close = AsyncMock()
        monkeypatch.setattr(app_module, "engine", mock_engine)

        ws.receive_json()  # ilk status_update
        ws.send_json({"type": "chat", "role": "koordinator", "message": "merhaba"})
        ws.receive_json()  # stream_start
        error_event = ws.receive_json()
        stream_end_event = ws.receive_json()
    assert error_event["type"] == "error"
    assert "Delegasyon döngüsü" in error_event["message"]
    assert stream_end_event["type"] == "stream_end"


def test_websocket_sends_stream_end_after_error_on_max_tool_iterations(monkeypatch):
    monkeypatch.setattr(auth_module, "MERT_SWARM_API_KEY", "gizli-anahtar")
    client = TestClient(app_module.app)
    with client.websocket_connect("/ws?api_key=gizli-anahtar") as ws:
        mock_engine = MagicMock()
        mock_engine.get_status_snapshot.return_value = {}

        async def _raising_stream_dispatch(role, message):
            raise app_module.MaxToolIterationsError("h1")
            yield  # pragma: no cover - jeneratörü işaretlemek için

        mock_engine.stream_dispatch = _raising_stream_dispatch
        mock_engine.close = AsyncMock()
        monkeypatch.setattr(app_module, "engine", mock_engine)

        ws.receive_json()  # ilk status_update
        ws.send_json({"type": "chat", "role": "koordinator", "message": "merhaba"})
        ws.receive_json()  # stream_start
        error_event = ws.receive_json()
        stream_end_event = ws.receive_json()
    assert error_event["type"] == "error"
    assert "Görev tamamlanamadı" in error_event["message"]
    assert stream_end_event["type"] == "stream_end"


def test_websocket_sends_error_and_stream_end_on_unexpected_dispatch_exception(monkeypatch):
    """PR #68: stream_dispatch'teki beklenmeyen (TimeoutError/DelegationCycleError
    DIŞINDAKİ) bir istisna artık bağlantıyı sessizce düşürmek yerine
    error+stream_end çifti gönderip istemciyi "Yanıt üretiliyor..."da
    kilitli bırakmıyor."""
    monkeypatch.setattr(auth_module, "MERT_SWARM_API_KEY", "gizli-anahtar")
    client = TestClient(app_module.app)
    with client.websocket_connect("/ws?api_key=gizli-anahtar") as ws:
        mock_engine = MagicMock()
        mock_engine.get_status_snapshot.return_value = {}

        async def _raising_stream_dispatch(role, message):
            raise RuntimeError("vLLM beklenmedik şekilde çöktü")
            yield  # pragma: no cover - jeneratörü işaretlemek için

        mock_engine.stream_dispatch = _raising_stream_dispatch
        mock_engine.close = AsyncMock()
        mock_engine.reset_all_agents = AsyncMock()
        monkeypatch.setattr(app_module, "engine", mock_engine)

        ws.receive_json()  # ilk status_update
        ws.send_json({"type": "chat", "role": "koordinator", "message": "merhaba"})
        ws.receive_json()  # stream_start
        error_event = ws.receive_json()
        stream_end_event = ws.receive_json()

        # Bağlantı hâlâ açık ve kullanılabilir olmalı (önceki davranışta
        # yakalanmayan istisna websocket'i çökertip kapatıyordu).
        ws.send_json({"type": "reset"})
        reset_done_event = ws.receive_json()
    assert error_event["type"] == "error"
    assert "Beklenmeyen hata" in error_event["message"]
    assert stream_end_event["type"] == "stream_end"
    assert reset_done_event["type"] == "reset_done"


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
