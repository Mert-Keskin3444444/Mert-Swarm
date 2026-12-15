"""
FastAPI backend — hem REST/WebSocket API hem de React UI serve eder.
Thin client (MertSwarm.exe) bu sunucuya bağlanır; UI güncellemeleri
otomatik olarak yansır — exe'de değişiklik gerekmez.
"""
import asyncio
import contextlib
import json
import os
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
from fastapi import (
    FastAPI,
    Header,
    HTTPException,
    WebSocket,
    WebSocketDisconnect,
    status,
)
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from backend.agents.engine import SwarmEngine
from backend.agents.roles import AgentRole
from backend.api.desktop_update import router as desktop_update_router
from backend.auto_sleep import idle_watcher, touch
from backend.db.database import init_db
from backend.tools import swarm_tools
from backend.tools.registry import register_all_tools

LLM_BASE_URL = os.getenv("LLM_BASE_URL", "http://localhost:8000")
LLM_MODEL    = os.getenv("LLM_MODEL",    "Qwen/Qwen2.5-Coder-32B-Instruct-AWQ")
LLM_API_KEY  = os.getenv("LLM_API_KEY",  "dummy")

# Erişim koruması: /api/* ve /ws için ZORUNLU. MERT_SWARM_API_KEY boşsa
# (örn. runpod/baslat.sh henüz çalışmadıysa) güvenli varsayılan uygulanır:
# tüm korumalı uçlar reddedilir. "Boşsa herkese açık" eski davranışı kaldırıldı
# — bu bir güvenlik açığıydı (RunPod proxy URL'si tahmin/keşfedilirse tam
# yetkisiz erişim). Bilinçli olarak halka açık bırakılan tek uç:
# /api/desktop/latest (kendi GitHub token kontrolünü kendi yapan release proxy'si).
MERT_SWARM_API_KEY = os.getenv("MERT_SWARM_API_KEY", "")


def _check_api_key(key: str | None) -> None:
    if not MERT_SWARM_API_KEY:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="MERT_SWARM_API_KEY yapılandırılmamış — güvenlik nedeniyle erişim reddedildi.",
        )
    if key != MERT_SWARM_API_KEY:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Geçersiz API anahtarı.")

# React build çıktısı: /workspace/mert-swarm/frontend/dist
UI_DIST = Path(os.getenv("UI_DIST", "/workspace/mert-swarm/frontend/dist"))

engine: SwarmEngine | None = None

# vLLM soğuk başlangıcı (model GPU'ya yükleniyor) FastAPI'nin başlamasını
# bloklamaması için runpod/baslat.sh artık vLLM'i beklemeden backend'i açıyor.
# Hazır olma durumu burada arka planda yoklanır; MertSwarm.exe açılış ekranı
# /health üzerinden anında bağlanıp vllm_ready=false iken bekleme göstergesi
# sunabilir, true olunca sohbete geçebilir.
_vllm_ready = False


async def _vllm_readiness_watcher() -> None:
    global _vllm_ready
    url = f"{LLM_BASE_URL.rstrip('/')}/health"
    async with httpx.AsyncClient(timeout=2.0) as client:
        while True:
            try:
                resp = await client.get(url)
                _vllm_ready = resp.status_code == 200
            except Exception:  # noqa: BLE001 — vLLM henüz ayakta değil, normal
                _vllm_ready = False
            # Henüz hazır değilken sık (2s), hazır olduktan sonra seyrek (10s) yokla.
            await asyncio.sleep(2.0 if not _vllm_ready else 10.0)


@asynccontextmanager
async def lifespan(app: FastAPI):
    global engine
    await init_db()
    register_all_tools()
    engine = SwarmEngine(LLM_BASE_URL, LLM_MODEL, LLM_API_KEY)
    swarm_tools.set_engine(engine)
    asyncio.create_task(idle_watcher())
    watcher_task = asyncio.create_task(_vllm_readiness_watcher())
    yield
    watcher_task.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await watcher_task
    if engine:
        await engine.close()


app = FastAPI(title="Mert Swarm", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)
# MertSwarm.exe'nin electron-updater'ı için private-repo release proxy'si —
# bkz. backend/api/desktop_update.py.
app.include_router(desktop_update_router)

# React UI statik dosyaları — /workspace/mert-swarm/frontend/dist
if UI_DIST.exists():
    app.mount("/assets", StaticFiles(directory=str(UI_DIST / "assets")), name="assets")

_ws_clients: list[WebSocket] = []


async def broadcast(data: dict):
    dead = []
    for ws in _ws_clients:
        try:
            await ws.send_json(data)
        except Exception:  # noqa: BLE001
            dead.append(ws)
    for ws in dead:
        if ws in _ws_clients:
            _ws_clients.remove(ws)


# ── REST API ──────────────────────────────────────────────────────────────

@app.get("/health")
async def health():
    return {"status": "ok", "engine": engine is not None, "vllm_ready": _vllm_ready}


@app.get("/agents/status")
async def agents_status(x_api_key: str | None = Header(default=None)):
    _check_api_key(x_api_key)
    if not engine:
        return {"error": "engine not ready"}
    return engine.get_status_snapshot()


class ChatRequest(BaseModel):
    role: str = "koordinator"
    message: str = Field(..., max_length=32000)


@app.post("/api/chat")
async def chat(req: ChatRequest, x_api_key: str | None = Header(default=None)):
    _check_api_key(x_api_key)
    touch()
    try:
        role = AgentRole(req.role)
    except ValueError:
        role = AgentRole.COORDINATOR
    reply = await engine.dispatch(role, req.message)
    await broadcast({"type": "status_update", "data": engine.get_status_snapshot()})
    return {"role": role.value, "reply": reply}


# ── WebSocket ─────────────────────────────────────────────────────────────

@app.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket, api_key: str | None = None):
    if not MERT_SWARM_API_KEY or api_key != MERT_SWARM_API_KEY:
        await websocket.close(code=4401, reason="Geçersiz veya eksik API anahtarı.")
        return
    await websocket.accept()
    _ws_clients.append(websocket)
    try:
        if engine:
            await websocket.send_json({
                "type": "status_update",
                "data": engine.get_status_snapshot(),
            })
        while True:
            raw = await websocket.receive_text()
            touch()
            try:
                msg = json.loads(raw)
            except (ValueError, TypeError) as exc:
                await websocket.send_json({"type": "error", "message": f"Geçersiz JSON: {exc}"})
                continue
            if msg.get("type") == "chat" and "message" in msg:
                try:
                    role = AgentRole(msg.get("role", "koordinator"))
                except ValueError:
                    role = AgentRole.COORDINATOR
                await websocket.send_json({"type": "stream_start", "role": role.value})
                full = ""
                async for chunk in engine.stream_dispatch(role, msg["message"]):
                    full += chunk
                    await websocket.send_json({"type": "stream_chunk", "chunk": chunk})
                await websocket.send_json({"type": "stream_end", "full": full})
                await broadcast({"type": "status_update", "data": engine.get_status_snapshot()})
    except WebSocketDisconnect:
        pass
    finally:
        if websocket in _ws_clients:
            _ws_clients.remove(websocket)


# ── React UI catch-all (SPA) ──────────────────────────────────────────────

@app.get("/{full_path:path}")
async def serve_ui(full_path: str):
    """API olmayan her path → React SPA index.html döndür."""
    index = UI_DIST / "index.html"
    if index.exists():
        return FileResponse(str(index))
    return {"error": "UI build bulunamadı. `npm run build` çalıştırın.", "path": str(UI_DIST)}
