"""FAZ 4 — backend/api/models.py (model kataloğu/model-switch) testleri.

Gerçek vLLM/GPU/disk erişimi yok (sandbox) — her şey
backend/runtime/vllm_manager mock'lanarak test edilir.
"""
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi.testclient import TestClient

from backend.api import app as app_module
from backend.api import auth as auth_module
from backend.api import models as models_module

API_KEY = "gizli-anahtar"


async def _noop_vllm_watcher() -> None:
    return None


@pytest.fixture(autouse=True)
def _api_key(monkeypatch):
    monkeypatch.setattr(auth_module, "MERT_SWARM_API_KEY", API_KEY)


@pytest.fixture(autouse=True)
def _reset_active_model(monkeypatch):
    # Her testin kendi başlangıç durumundan başlaması için — testler arası
    # _active_model_id sızıntısını önler (switch testleri bunu değiştirir).
    monkeypatch.setattr(models_module, "_active_model_id", "qwen2.5-coder-32b-awq")


def _headers():
    return {"x-api-key": API_KEY}


def test_list_models_requires_api_key():
    with TestClient(app_module.app) as client:
        resp = client.get("/api/models")
    assert resp.status_code == 401


def test_list_models_returns_catalog_and_active_model(monkeypatch):
    monkeypatch.setattr(models_module.vllm_manager, "is_downloaded", lambda repo: False)
    monkeypatch.setattr(models_module, "_disk_free_gb", lambda: 123.4)
    # Gerçek _vllm_readiness_watcher boşa çıkarılır, yoksa localhost:8000'e
    # bağlanamayan gerçek yoklayıcı arka planda _vllm_ready'i False'a çekip
    # az aşağıda ayarladığımız True değerini ezebilir (bkz. test_app.py'deki
    # aynı desen — CI'da ara sıra gözlenen flaky "vllmReady is True" hatasının
    # kök nedeni buydu).
    monkeypatch.setattr(app_module, "_vllm_readiness_watcher", _noop_vllm_watcher)
    with TestClient(app_module.app) as client:
        monkeypatch.setattr(app_module, "_vllm_ready", True)
        resp = client.get("/api/models", headers=_headers())
    assert resp.status_code == 200
    body = resp.json()
    assert body["activeModelId"] == "qwen2.5-coder-32b-awq"
    assert body["vllmReady"] is True
    assert body["diskFreeGb"] == 123.4
    ids = {m["id"] for m in body["models"]}
    assert ids == {"qwen3-coder-30b-a3b-awq", "qwen4-35b-a3b", "qwen2.5-coder-32b-awq"}
    future = next(m for m in body["models"] if m["id"] == "qwen4-35b-a3b")
    assert future["a40Supported"] is False
    assert future["selectable"] is False
    assert future["badge"] == "A40 vLLM desteği bekleniyor"
    active = next(m for m in body["models"] if m["id"] == "qwen2.5-coder-32b-awq")
    assert active["active"] is True


def test_switch_model_rejects_unselectable_future_model():
    with TestClient(app_module.app) as client:
        resp = client.post(
            "/api/models/switch", json={"modelId": "qwen4-35b-a3b"}, headers=_headers()
        )
    assert resp.status_code == 200
    body = resp.json()
    assert body["ok"] is False
    assert body["status"] == "error"


def test_switch_model_rejects_unknown_id():
    with TestClient(app_module.app) as client:
        resp = client.post(
            "/api/models/switch", json={"modelId": "does-not-exist"}, headers=_headers()
        )
    assert resp.status_code == 404


def test_switch_model_success_updates_active_model_and_engine(monkeypatch):
    mock_switch = AsyncMock()
    monkeypatch.setattr(models_module.vllm_manager, "switch_model", mock_switch)
    mock_engine = MagicMock()
    mock_engine.close = AsyncMock()
    monkeypatch.setattr(app_module, "_vllm_readiness_watcher", _noop_vllm_watcher)
    with TestClient(app_module.app) as client:
        monkeypatch.setattr(app_module, "engine", mock_engine)
        monkeypatch.setattr(app_module, "_vllm_ready", True)
        resp = client.post(
            "/api/models/switch",
            json={"modelId": "qwen3-coder-30b-a3b-awq"},
            headers=_headers(),
        )
    assert resp.status_code == 200
    body = resp.json()
    assert body == {"ok": True, "status": "switching"}
    mock_switch.assert_awaited_once_with(
        "QuantTrio/Qwen3-Coder-30B-A3B-Instruct-AWQ", "awq_marlin", "qwen3_coder"
    )
    mock_engine.set_active_model.assert_called_once_with(
        "QuantTrio/Qwen3-Coder-30B-A3B-Instruct-AWQ"
    )
    assert models_module._active_model_id == "qwen3-coder-30b-a3b-awq"
    assert app_module._vllm_ready is False


def test_switch_model_handles_os_error(monkeypatch):
    monkeypatch.setattr(
        models_module.vllm_manager,
        "switch_model",
        AsyncMock(side_effect=OSError("boom")),
    )
    with TestClient(app_module.app) as client:
        resp = client.post(
            "/api/models/switch",
            json={"modelId": "qwen3-coder-30b-a3b-awq"},
            headers=_headers(),
        )
    assert resp.status_code == 200
    body = resp.json()
    assert body["ok"] is False
    assert "boom" in body["message"]


def test_delete_cache_rejects_active_model():
    with TestClient(app_module.app) as client:
        resp = client.delete(
            "/api/models/qwen2.5-coder-32b-awq/cache", headers=_headers()
        )
    assert resp.status_code == 200
    body = resp.json()
    assert body["ok"] is False
    assert "Aktif model" in body["message"]


def test_delete_cache_rejects_fallback_model_without_verified_flag(monkeypatch):
    monkeypatch.setattr(models_module, "_active_model_id", "qwen3-coder-30b-a3b-awq")
    monkeypatch.delenv("MERT_SWARM_QWEN3_CODER_VERIFIED", raising=False)
    with TestClient(app_module.app) as client:
        resp = client.delete(
            "/api/models/qwen2.5-coder-32b-awq/cache", headers=_headers()
        )
    assert resp.status_code == 200
    body = resp.json()
    assert body["ok"] is False
    assert "Emniyet kemeri" in body["message"]


def test_delete_cache_allows_fallback_model_once_verified(monkeypatch, tmp_path):
    monkeypatch.setattr(models_module, "_active_model_id", "qwen3-coder-30b-a3b-awq")
    monkeypatch.setenv("MERT_SWARM_QWEN3_CODER_VERIFIED", "1")
    fake_dir = tmp_path / "Qwen2.5-Coder-32B-Instruct-AWQ"
    fake_dir.mkdir()
    monkeypatch.setattr(models_module.vllm_manager, "model_dir_for", lambda repo: fake_dir)
    with TestClient(app_module.app) as client:
        resp = client.delete(
            "/api/models/qwen2.5-coder-32b-awq/cache", headers=_headers()
        )
    assert resp.status_code == 200
    assert resp.json() == {"ok": True}
    assert not fake_dir.exists()


def test_delete_cache_rejects_unknown_id():
    with TestClient(app_module.app) as client:
        resp = client.delete("/api/models/does-not-exist/cache", headers=_headers())
    assert resp.status_code == 404
