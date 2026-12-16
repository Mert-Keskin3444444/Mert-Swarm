"""
FastAPI backend — hem REST/WebSocket API hem de React UI serve eder.
Thin client (MertSwarm.exe) bu sunucuya bağlanır; UI güncellemeleri
otomatik olarak yansır — exe'de değişiklik gerekmez.
"""
import asyncio
import contextlib
import json
import os
import re
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
from fastapi import (
    FastAPI,
    File,
    Header,
    HTTPException,
    UploadFile,
    WebSocket,
    WebSocketDisconnect,
    status,
)
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from backend.agents.engine import (
    DelegationCycleError,
    MaxToolIterationsError,
    SwarmEngine,
)
from backend.agents.roles import AgentRole
from backend.api.auth import check_api_key as _check_api_key
from backend.api.desktop_update import router as desktop_update_router
from backend.api.models import KNOWN_MODEL_IDENTIFIERS
from backend.api.models import router as models_router
from backend.api.project_sync import router as project_sync_router
from backend.auto_sleep import idle_watcher, touch
from backend.db.database import init_db
from backend.tools import local_exec_tools, swarm_tools
from backend.tools.registry import register_all_tools

LLM_BASE_URL = os.getenv("LLM_BASE_URL", "http://localhost:8000")
LLM_MODEL    = os.getenv("LLM_MODEL",    "QuantTrio/Qwen3-Coder-30B-A3B-Instruct-AWQ")
LLM_API_KEY  = os.getenv("LLM_API_KEY",  "dummy")

# runpod/baslat.sh bu env'i vllm.log'un yoluna ayarlar (bkz. start_vllm_a40.sh
# supervisor döngüsü) — masaüstü açılış ekranının canlı durum göstermesi için
# /health'in vllm_stage alanı bu dosyanın son anlamlı satırını özetler.
VLLM_LOG_PATH = os.getenv("VLLM_LOG_PATH", "")

_SECRET_PATTERN = re.compile(r"[A-Za-z0-9_\-]{24,}")


def _redact_secrets(text: str) -> str:
    """`_SECRET_PATTERN`'ın yakaladığı bir eşleşme, katalogdaki (bkz.
    backend/config/models.json) bilinen bir model adının kendisi veya bir
    parçasıysa (ör. "Qwen3-Coder-30B-A3B-Instruct-AWQ", ya da "/" veya "."
    gibi regex'in ayırdığı bir karakterden sonraki alt dizisi) redakte
    edilmez — model adı secret değil, teşhis için değerli bilgidir (KK
    bulgusu, PR #64 incelemesi)."""

    def _maybe_redact(match: re.Match) -> str:
        token = match.group(0)
        if any(token in identifier for identifier in KNOWN_MODEL_IDENTIFIERS):
            return token
        return "[redacted]"

    return _SECRET_PATTERN.sub(_maybe_redact, text)


_ERROR_MARKERS = ("error", "traceback", "exception")


def _read_vllm_log_tail(max_lines: int = 200) -> list[str]:
    if not VLLM_LOG_PATH:
        return []
    try:
        with open(VLLM_LOG_PATH, encoding="utf-8", errors="ignore") as f:
            return f.readlines()[-max_lines:]
    except OSError:
        return []


def _read_vllm_stage() -> str | None:
    """vllm.log'un durumunu özetler (masaüstü loading ekranı için), olası
    secret/token değerleri redakte edilmiş halde. Son satırlarda bir hata/
    traceback görünüyorsa (çökme teşhisi için en değerli bilgi) onu, yoksa
    supervisor'ın son anlamlı satırını döner."""
    lines = _read_vllm_log_tail()
    last_meaningful = None
    for line in reversed(lines):
        stripped = line.strip()
        if not stripped:
            continue
        if last_meaningful is None:
            last_meaningful = stripped
        if any(marker in stripped.lower() for marker in _ERROR_MARKERS):
            return _redact_secrets(stripped)[:300]
    if last_meaningful is None:
        return None
    return _redact_secrets(last_meaningful)[:300]

# Erişim koruması: /api/* ve /ws için ZORUNLU, bkz. backend/api/auth.py
# (MERT_SWARM_API_KEY + check_api_key — tüm router'lar bunu kullanır, kendi
# kopyasını yazmaz). Bilinçli olarak halka açık bırakılan tek uç:
# /api/desktop/latest (kendi GitHub token kontrolünü kendi yapan release proxy'si).

# React build çıktısı: /workspace/mert-swarm/frontend/dist
UI_DIST = Path(os.getenv("UI_DIST", "/workspace/mert-swarm/frontend/dist"))

engine: SwarmEngine | None = None

# vLLM soğuk başlangıcı (model GPU'ya yükleniyor) FastAPI'nin başlamasını
# bloklamaması için runpod/baslat.sh artık vLLM'i beklemeden backend'i açıyor.
# Hazır olma durumu burada arka planda yoklanır; MertSwarm.exe açılış ekranı
# /health üzerinden anında bağlanıp vllm_ready=false iken bekleme göstergesi
# sunabilir, true olunca sohbete geçebilir.
_vllm_ready = False


async def _wait_for_vllm_ready(timeout_sec: float = 180.0) -> bool:
    """vLLM /health 200 dönene kadar bekle (soğuk başlangıç kuyruğu)."""
    if _vllm_ready:
        return True
    deadline = asyncio.get_running_loop().time() + timeout_sec
    while asyncio.get_running_loop().time() < deadline:
        if _vllm_ready:
            return True
        await asyncio.sleep(1.5)
    return _vllm_ready


def _is_vllm_connect_error(exc: Exception) -> bool:
    msg = str(exc).lower()
    return isinstance(exc, (httpx.ConnectError, ConnectionRefusedError)) or (
        "all connection attempts failed" in msg or "connection refused" in msg
    )

# Soğuk başlangıç profiling (Mert'in talebi, 2026-12-15): baslat.sh ve
# start_vllm_a40.sh kendi aşamalarını bu dosyaya yazıyor; vLLM'in GERÇEKTEN
# hazır olduğu an (/health ilk kez 200 döndüğünde) tek doğrulanmış "bitiş"
# çizgisidir — onu da aynı dosyaya tek seferlik yazarak üç ayrı sürecin
# logunu tek bir soğuk-başlangıç zaman çizelgesinde birleştirir.
_PROFILE_LOG = "/workspace/.swarm_cold_start_profile.log"


def _profile_log(line: str) -> None:
    try:
        with open(_PROFILE_LOG, "a", encoding="utf-8") as f:
            import datetime

            f.write(f"[PROFILE backend] {datetime.datetime.now().isoformat()}  {line}\n")
    except OSError:
        pass


async def _vllm_readiness_watcher() -> None:
    global _vllm_ready
    url = f"{LLM_BASE_URL.rstrip('/')}/health"
    was_ready = False
    async with httpx.AsyncClient(timeout=2.0) as client:
        while True:
            try:
                resp = await client.get(url)
                _vllm_ready = resp.status_code == 200
            except Exception:  # noqa: BLE001 — vLLM henüz ayakta değil, normal
                _vllm_ready = False
            if _vllm_ready and not was_ready:
                _profile_log("vLLM GERÇEKTEN hazır (ilk kez /health 200) — soğuk başlangıç bitiş çizgisi")
            was_ready = _vllm_ready
            # Henüz hazır değilken sık (2s), hazır olduktan sonra seyrek (10s) yokla.
            await asyncio.sleep(2.0 if not _vllm_ready else 10.0)


@asynccontextmanager
async def lifespan(app: FastAPI):
    global engine
    await init_db()
    register_all_tools()
    engine = SwarmEngine(LLM_BASE_URL, LLM_MODEL, LLM_API_KEY)
    swarm_tools.set_engine(engine)
    local_exec_tools.set_sender(broadcast)
    local_exec_tools.set_client_checker(lambda: bool(_ws_clients))
    asyncio.create_task(idle_watcher())
    watcher_task = asyncio.create_task(_vllm_readiness_watcher())
    _profile_log("backend (FastAPI) hazır — UI erişilebilir olmalı (vLLM hâlâ ayrı yükleniyor olabilir)")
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
# Yerel klasör köprüsü ("📥 Projeyi PC'ye Kaydet") — bkz. backend/api/project_sync.py.
app.include_router(project_sync_router)
# FAZ 4 — model kataloğu/model-switch (Qwen3-Coder-30B-A3B birincil model geçişi).
app.include_router(models_router)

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
    return {
        "status": "ok",
        "engine": engine is not None,
        "vllm_ready": _vllm_ready,
        "vllm_stage": _read_vllm_stage(),
    }


@app.get("/api/vllm/logs")
async def vllm_logs(x_api_key: str | None = Header(default=None)):
    """vllm.log'un son satırlarını döner (secret redakte edilmiş) — vLLM
    neden başlamadığını/çöktüğünü hızlıca teşhis etmek için."""
    _check_api_key(x_api_key)
    lines = [
        _redact_secrets(line.rstrip("\n"))
        for line in _read_vllm_log_tail(50)
    ]
    return {"lines": lines}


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
    try:
        try:
            reply = await engine.dispatch(role, req.message)
        except Exception as exc:
            if not _vllm_ready and _is_vllm_connect_error(exc):
                ready = await _wait_for_vllm_ready(timeout_sec=180.0)
                if not ready:
                    raise HTTPException(
                        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                        detail="vLLM henüz GPU'ya yüklenemedi, lütfen 1 dakika sonra tekrar deneyin.",
                    ) from exc
                reply = await engine.dispatch(role, req.message)
            else:
                raise
    except TimeoutError as exc:
        raise HTTPException(
            status_code=status.HTTP_504_GATEWAY_TIMEOUT,
            detail="İşlem zaman aşımına uğradı, tekrar deneyin.",
        ) from exc
    except DelegationCycleError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Delegasyon döngüsü tespit edildi: {exc}",
        ) from exc
    except MaxToolIterationsError as exc:
        # H1'in PR #82'si: görev MAX_TOOL_ITERATIONS turunda da bitmezse artık
        # sessizce yarım bir yanıt değil, bu istisna fırlatılıyor — 504
        # (zaman aşımı) ve 409 (delegasyon döngüsü) ile aynı ailede, ayrı bir
        # 503 ile ayırt ediliyor (bkz. PR #36'nın aynı deseni).
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"Görev tamamlanamadı: {exc}",
        ) from exc
    await broadcast({"type": "status_update", "data": engine.get_status_snapshot()})
    return {"role": role.value, "reply": reply}


class ResetRequest(BaseModel):
    role: str | None = None  # None/boş -> tüm ajanlar (masaüstü "yeni sohbet" eylemi)


@app.post("/api/reset")
async def reset(req: ResetRequest, x_api_key: str | None = Header(default=None)):
    """Masaüstü istemcinin "yeni sohbet/konu" eylemi — Temiz Mod sıfırlaması.

    Bir rol verilmişse sadece o ajanın RAM geçmişi, verilmemişse tüm
    ajanların geçmişi sıfırlanır (bkz. SwarmEngine.reset_agent/reset_all_agents).
    """
    _check_api_key(x_api_key)
    touch()
    if req.role:
        try:
            role = AgentRole(req.role)
        except ValueError:
            raise HTTPException(status_code=400, detail=f"Bilinmeyen rol: {req.role}") from None
        await engine.reset_agent(role)
        reset_target = role.value
    else:
        await engine.reset_all_agents()
        reset_target = "all"
    await broadcast({"type": "status_update", "data": engine.get_status_snapshot()})
    return {"reset": reset_target}


# ── WebSocket ─────────────────────────────────────────────────────────────

@app.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket, api_key: str | None = None):
    # _check_api_key ile aynı (fail-closed + secrets.compare_digest sabit-zamanlı
    # karşılaştırma) — önceden burada düz `!=` kullanılıyordu, bu da /ws'i auth.py'nin
    # kendi gerekçe gösterdiği zamanlama saldırısına (RunPod proxy URL'si herkese
    # açık olduğundan) karşı REST uçlarından farklı/korumasız bırakıyordu.
    try:
        _check_api_key(api_key)
    except HTTPException:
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
                try:
                    try:
                        async for chunk in engine.stream_dispatch(role, msg["message"]):
                            full += chunk
                            await websocket.send_json({"type": "stream_chunk", "chunk": chunk})
                    except Exception as exc:
                        if not full and not _vllm_ready and _is_vllm_connect_error(exc):
                            wait_notice = "⏳ vLLM GPU'ya yükleniyor — hazır olduğu an yanıtın otomatik gelecek...\n\n"
                            await websocket.send_json({"type": "stream_chunk", "chunk": wait_notice})
                            ready = await _wait_for_vllm_ready(timeout_sec=180.0)
                            if not ready:
                                raise RuntimeError("vLLM 3 dakika içinde hazır olmadı, lütfen tekrar deneyin.") from exc
                            async for chunk in engine.stream_dispatch(role, msg["message"]):
                                full += chunk
                                await websocket.send_json({"type": "stream_chunk", "chunk": chunk})
                        else:
                            raise
                except TimeoutError:
                    await websocket.send_json({
                        "type": "error",
                        "message": "İşlem zaman aşımına uğradı, tekrar deneyin.",
                    })
                    await websocket.send_json({"type": "stream_end", "full": full})
                    continue
                except DelegationCycleError as exc:
                    await websocket.send_json({
                        "type": "error",
                        "message": f"Delegasyon döngüsü tespit edildi: {exc}",
                    })
                    await websocket.send_json({"type": "stream_end", "full": full})
                    continue
                except MaxToolIterationsError as exc:
                    await websocket.send_json({
                        "type": "error",
                        "message": f"Görev tamamlanamadı: {exc}",
                    })
                    await websocket.send_json({"type": "stream_end", "full": full})
                    continue
                except Exception as exc:  # noqa: BLE001 - istemciyi sonsuza kadar "Yanıt üretiliyor..."da bırakmamak için
                    # Beklenmeyen bir motor/vLLM hatası: istemcinin streaming durumunda
                    # kilitli kalmaması için her zaman bir error + stream_end çifti
                    # gönderilir (bkz. frontend useSwarm.js — stream_end olmadan
                    # "streaming" hiç False olmuyor ve sohbet kutusu kalıcı olarak
                    # kilitleniyordu).
                    await websocket.send_json({
                        "type": "error",
                        "message": f"Beklenmeyen hata: {exc}",
                    })
                    await websocket.send_json({"type": "stream_end", "full": full})
                    continue
                await websocket.send_json({"type": "stream_end", "full": full})
                await broadcast({"type": "status_update", "data": engine.get_status_snapshot()})
            elif msg.get("type") == "reset":
                role_str = msg.get("role")
                if role_str:
                    try:
                        role = AgentRole(role_str)
                    except ValueError:
                        await websocket.send_json({"type": "error", "message": f"Bilinmeyen rol: {role_str}"})
                        continue
                    await engine.reset_agent(role)
                    reset_target = role.value
                else:
                    await engine.reset_all_agents()
                    reset_target = "all"
                await websocket.send_json({"type": "reset_done", "reset": reset_target})
                await broadcast({"type": "status_update", "data": engine.get_status_snapshot()})
            elif msg.get("type") == "local_exec_result":
                # Masaüstü istemcinin local_exec_tools.local_fs_*/local_run_command
                # isteklerine verdiği yanıt — korelasyon id'siyle bekleyen tool-call'a
                # iletilir (bkz. local_exec_tools.resolve_result). Client'a bir
                # yanıt gönderilmez, sadece bekleyen Future çözülür.
                local_exec_tools.resolve_result(msg)
    except WebSocketDisconnect:
        pass
    finally:
        if websocket in _ws_clients:
            _ws_clients.remove(websocket)
        if not _ws_clients:
            # Hiç masaüstü istemci kalmadıysa, bekleyen local_exec istekleri
            # LOCAL_EXEC_TIMEOUT (120sn) dolana kadar değil, hemen başarısız olsun.
            local_exec_tools.cancel_all_pending()


# ── Faz 5: Otonom Evrim & Kalıcı Hafıza API ───────────────────────────────

@app.get("/api/evolve/lessons")
async def evolve_lessons(limit: int = 30, x_api_key: str | None = Header(default=None)):
    """Ajanların kalıcı hafızada (kind='lesson') biriktirdiği dersleri listeler."""
    _check_api_key(x_api_key)
    from backend.agents.self_evolve import list_lessons

    return {"lessons": list_lessons(limit=min(max(limit, 1), 100))}


@app.post("/api/evolve/audit")
async def evolve_audit(x_api_key: str | None = Header(default=None)):
    """Kod tabanında gerçek öz-denetim (syntax + kontrast testi) çalıştırır."""
    _check_api_key(x_api_key)
    touch()
    from backend.agents.self_evolve import run_self_audit

    return await run_self_audit()


@app.post("/api/stt")
async def speech_to_text(
    audio: UploadFile = File(...),
    lang: str = "tr",
    x_api_key: str | None = Header(default=None),
):
    """Mikrofondan gelen sesi (webm/wav) A40 üzerinde faster-whisper ile Türkçe metne çevirir."""
    _check_api_key(x_api_key)
    touch()
    import tempfile

    raw = await audio.read()
    if not raw or len(raw) > 15 * 1024 * 1024:
        raise HTTPException(status_code=400, detail="Geçersiz veya çok büyük ses dosyası (max 15 MB).")

    try:
        from faster_whisper import WhisperModel
    except ImportError:
        return {
            "ok": False,
            "text": "",
            "error": "Sunucuda faster-whisper kurulu değil. Windows'ta anında sesli yazmak için Win + H kullanabilirsin.",
        }

    with tempfile.NamedTemporaryFile(suffix=".webm", delete=False) as tmp:
        tmp.write(raw)
        tmp_path = tmp.name

    try:
        def _transcribe() -> str:
            model = WhisperModel("small", device="auto", compute_type="int8")
            segments, _ = model.transcribe(tmp_path, language=lang[:2] or "tr")
            return " ".join(seg.text.strip() for seg in segments).strip()

        text = await asyncio.to_thread(_transcribe)
        return {"ok": True, "text": text}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "text": "", "error": f"Ses çözümleme hatası: {exc}"}
    finally:
        with contextlib.suppress(OSError):
            os.unlink(tmp_path)


@app.get("/api/git/status")
async def git_status_summary(x_api_key: str | None = Header(default=None)):
    """Çalışma alanındaki değişen dosyaları (git status --short) güvenli şekilde döner."""
    _check_api_key(x_api_key)
    repo_root = Path(__file__).resolve().parent.parent.parent
    try:
        proc = await asyncio.create_subprocess_exec(
            "git", "-C", str(repo_root), "status", "--short",
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=5.0)
        lines = [ln for ln in stdout.decode("utf-8", errors="replace").splitlines() if ln.strip()]
        return {"ok": proc.returncode == 0, "files": lines[:50]}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "files": [], "error": str(exc)}


# ── React UI catch-all (SPA) ──────────────────────────────────────────────

@app.get("/{full_path:path}")
async def serve_ui(full_path: str):
    """API olmayan her path → React SPA index.html döndür."""
    index = UI_DIST / "index.html"
    if index.exists():
        return FileResponse(str(index))
    return {"error": "UI build bulunamadı. `npm run build` çalıştırın.", "path": str(UI_DIST)}
