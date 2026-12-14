"""
Çift güvenlik: 30 dakika idle → RunPod API ile pod durdur.
FastAPI lifespan'ından başlatılır.
"""
import asyncio
import logging
import os
import time

import httpx

log = logging.getLogger(__name__)

IDLE_TIMEOUT_SEC = int(os.getenv("IDLE_TIMEOUT_SEC", "1800"))  # 30 dk
RUNPOD_API_URL   = "https://api.runpod.io/graphql"

_last_activity = time.time()
_stopped = False


def touch():
    """Her WebSocket mesajı veya /api/chat isteğinde çağrılır."""
    global _last_activity, _stopped
    _last_activity = time.time()
    _stopped = False  # Yeni aktivite: watcher'ı tekrar etkinleştir.


async def _stop_pod(api_key: str, pod_id: str) -> None:
    query = """
    mutation($id: String!) { podStop(input: { podId: $id }) { id desiredStatus } }
    """
    async with httpx.AsyncClient(timeout=10) as client:
        resp = await client.post(
            RUNPOD_API_URL,
            json={"query": query, "variables": {"id": pod_id}},
            headers={"Authorization": f"Bearer {api_key}"},
        )
        data = resp.json()
        if "errors" in data:
            raise RuntimeError(data["errors"][0]["message"])
        log.info("[auto-sleep] Pod durduruldu: %s", data)


async def idle_watcher():
    """
    Her 60 saniyede idle süresini kontrol eder.
    IDLE_TIMEOUT_SEC geçmişse pod'u durdurur ve süreci sonlandırır.
    """
    api_key = os.getenv("RUNPOD_API_KEY", "")
    pod_id  = os.getenv("RUNPOD_POD_ID", "")

    if not api_key or not pod_id:
        log.warning("[auto-sleep] RUNPOD_API_KEY veya RUNPOD_POD_ID eksik — idle watcher devre dışı.")
        return

    global _stopped
    log.info("[auto-sleep] Başladı. Timeout=%ds, pod=%s", IDLE_TIMEOUT_SEC, pod_id)
    while True:
        await asyncio.sleep(60)
        if _stopped:
            continue
        idle_sec = time.time() - _last_activity
        if idle_sec >= IDLE_TIMEOUT_SEC:
            log.warning("[auto-sleep] %d saniye idle — pod durduruluyor…", idle_sec)
            try:
                await _stop_pod(api_key, pod_id)
                _stopped = True
                log.info("[auto-sleep] Pod durduruldu, watcher pasif moda geçti (yeni aktivite gelirse tekrar etkinleşir).")
            except Exception as exc:  # noqa: BLE001
                log.error("[auto-sleep] Pod durdurulamadı, 60s sonra tekrar denenecek: %s", exc)
