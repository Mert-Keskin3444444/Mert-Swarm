"""Paylaşılan API anahtarı kontrolü — tüm /api/* router'ları BUNU kullanır.

Fail-closed: `MERT_SWARM_API_KEY` boşsa (ör. runpod/baslat.sh henüz
çalışmadıysa) tüm korumalı uçlar reddedilir. "Boşsa herkese açık" eski
davranışı kesinlikle YOKTUR — bu bir güvenlik açığıydı (RunPod proxy URL'si
tahmin/keşfedilirse tam yetkisiz erişim). Her yeni router kendi kontrolünü
YAZMAZ, bu modülden import eder.
"""
import os
import secrets

from fastapi import HTTPException, status

MERT_SWARM_API_KEY = os.getenv("MERT_SWARM_API_KEY", "")


def check_api_key(key: str | None) -> None:
    if not MERT_SWARM_API_KEY:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="MERT_SWARM_API_KEY yapılandırılmamış — güvenlik nedeniyle erişim reddedildi.",
        )
    # secrets.compare_digest: '!=' karakter karakter kısa devre yapar ve
    # anahtarın doğru bilinen önekinin uzunluğuna göre ölçülebilir bir
    # zamanlama farkı bırakır (timing-attack yüzeyi) — RunPod proxy URL'si
    # herkese açık olduğundan bu karşılaştırma sabit zamanlı olmalı.
    # compare_digest, non-ASCII içeren `str` çiftlerini reddeder (TypeError) —
    # bayt dizisine çevirerek herhangi bir anahtar değeriyle güvenli çalışır.
    if key is None or not secrets.compare_digest(
        key.encode("utf-8"), MERT_SWARM_API_KEY.encode("utf-8")
    ):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Geçersiz API anahtarı.")
