"""FAZ 4 — model kataloğu/model-switch REST API'si.

`backend/config/models.json`'daki katalog (Qwen3-Coder-30B-A3B birincil,
Qwen4-35B-A3B henüz A40 desteksiz/seçilemez, Qwen2.5-Coder-32B emniyet
kemeri) ile `backend/runtime/vllm_manager.py`'deki vLLM süreç yönetimini
HTTP'ye bağlar. Tek GPU/tek vLLM kuralı burada da geçerli: aynı anda en
fazla bir model "aktif" sayılır, switch eskisini durdurup yenisini açar.
"""
import json
import os
import shutil
from pathlib import Path

from fastapi import APIRouter, Header, HTTPException, status
from pydantic import BaseModel

from backend.api.auth import check_api_key
from backend.runtime import vllm_manager

router = APIRouter(prefix="/api/models", tags=["models"])

_CATALOG_PATH = Path(__file__).resolve().parent.parent / "config" / "models.json"
with open(_CATALOG_PATH, encoding="utf-8") as _f:
    _CATALOG: list[dict] = json.load(_f)["models"]

_FALLBACK_MODEL_ID = next(m["id"] for m in _CATALOG if m["role"] == "fallback")

# KK bulgusu (PR #64 incelemesi): backend/api/app.py'nin /health vllm_stage +
# /api/vllm/logs secret-redaksiyon regex'i ([A-Za-z0-9_-]{24,}) model
# adlarını da (ör. "Qwen3-Coder-30B-A3B-Instruct-AWQ") yanlışlıkla
# [redacted] yapıyordu — vLLM log'unda hangi modelin yüklendiğini görmek
# teşhis için değerli, gerçek secret değil. app.py bu kümedeki bir token'ı
# (ya da bu kümedeki bir değerin parçasını) asla redakte etmez.
KNOWN_MODEL_IDENTIFIERS: frozenset[str] = frozenset(
    {m["repo"] for m in _CATALOG} | {os.path.basename(m["repo"]) for m in _CATALOG}
)

# Aktif model: `LLM_MODEL` env'i hangi katalog girdisinin `repo`'suna
# eşleşiyorsa o — backend açılışında app.py de aynı env'i okuyup
# SwarmEngine'i o modelle kurduğu için bu, gerçek başlangıç durumuyla
# tutarlı kalır (bkz. runpod/baslat.sh adım 3b — .env kalıcı LLM_MODEL).
_DEFAULT_REPO = os.getenv("LLM_MODEL", "QuantTrio/Qwen3-Coder-30B-A3B-Instruct-AWQ")
_active_model_id: str = next(
    (m["id"] for m in _CATALOG if m["repo"] == _DEFAULT_REPO), _FALLBACK_MODEL_ID
)


def _get_model_or_404(model_id: str) -> dict:
    for m in _CATALOG:
        if m["id"] == model_id:
            return m
    raise HTTPException(status.HTTP_404_NOT_FOUND, f"Bilinmeyen model: {model_id}")


def _download_status(model: dict) -> str:
    if model["id"] == _active_model_id and not vllm_manager.is_downloaded(model["repo"]):
        return "downloading"
    return "downloaded" if vllm_manager.is_downloaded(model["repo"]) else "not_downloaded"


def _disk_free_gb() -> float:
    usage = shutil.disk_usage("/workspace")
    return round(usage.free / 1e9, 1)


@router.get("")
async def list_models(x_api_key: str | None = Header(default=None)) -> dict:
    check_api_key(x_api_key)
    from backend.api import (
        app as app_module,  # gecikmeli import — döngüsel bağımlılığı önler
    )

    return {
        "activeModelId": _active_model_id,
        "vllmReady": app_module._vllm_ready,
        "diskFreeGb": _disk_free_gb(),
        "models": [
            {
                "id": m["id"],
                "name": m["display_name"],
                "badge": m.get("badge"),
                "downloadStatus": _download_status(m),
                "a40Supported": m["a40_supported"],
                "selectable": m["selectable"],
                "active": m["id"] == _active_model_id,
            }
            for m in _CATALOG
        ],
    }


class SwitchRequest(BaseModel):
    modelId: str


@router.post("/switch")
async def switch_model(
    req: SwitchRequest, x_api_key: str | None = Header(default=None)
) -> dict:
    check_api_key(x_api_key)
    global _active_model_id
    model = _get_model_or_404(req.modelId)
    if not model["selectable"] or not model["a40_supported"]:
        return {
            "ok": False,
            "status": "error",
            "message": f"'{model['display_name']}' şu an seçilebilir değil (A40 desteği bekleniyor).",
        }

    from backend.api import (
        app as app_module,  # gecikmeli import — döngüsel bağımlılığı önler
    )

    try:
        await vllm_manager.switch_model(
            model["repo"], model.get("quantization"), model.get("tool_call_parser")
        )
    except OSError as exc:
        return {"ok": False, "status": "error", "message": f"vLLM başlatılamadı: {exc}"}

    _active_model_id = model["id"]
    app_module._vllm_ready = False
    if app_module.engine is not None:
        app_module.engine.set_active_model(model["repo"], model.get("tool_call_parser"))
    return {"ok": True, "status": "switching"}


@router.delete("/{model_id}/cache")
async def delete_model_cache(
    model_id: str, x_api_key: str | None = Header(default=None)
) -> dict:
    check_api_key(x_api_key)
    model = _get_model_or_404(model_id)

    if model_id == _active_model_id:
        return {"ok": False, "message": "Aktif model silinemez — önce başka bir modele geçin."}

    # Emniyet kemeri kuralı sabit koddadır (JSON'daki bir bayrakla DEĞİL):
    # Qwen3-Coder A40'ta canlı %100 doğrulanana kadar Qwen2.5-Coder-32B asla
    # silinemez. MERT_SWARM_QWEN3_CODER_VERIFIED=1'i sadece canlı doğrulamayı
    # yapan Koordinatör/GM elle set eder.
    if model["role"] == "fallback" and os.getenv("MERT_SWARM_QWEN3_CODER_VERIFIED") != "1":
        return {
            "ok": False,
            "message": (
                "Emniyet kemeri modeli (Qwen2.5-Coder-32B) Qwen3-Coder A40'ta canlı "
                "doğrulanana kadar silinemez."
            ),
        }

    model_dir = vllm_manager.model_dir_for(model["repo"])
    if model_dir.exists():
        shutil.rmtree(model_dir)
    return {"ok": True}
