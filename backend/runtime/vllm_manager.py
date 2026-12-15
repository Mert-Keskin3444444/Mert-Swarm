"""vLLM süreç yönetimi — model-switch (bkz. backend/api/models.py).

Tek bir vLLM sürecinin ömrünü yönetir. ``switch_model()`` önce eskisini
``runpod/durdur.sh`` ile BİREBİR AYNI sırayla durdurur: ÖNCE
``/tmp/swarm_vllm.pid``'deki ``runpod/baslat.sh``'daki ``vllm_supervisor``
crash-loop döngüsünün PID'ini öldürür (yoksa o döngü arka planda eski
modelle yeniden başlatmayı dener ve yeni süreçle port 8000 çakışması/yarışı
oluşur — bu adım atlanırsa model-switch'in Python süreci vLLM'in tek
sahibi olamaz), SONRA gerçek ``vllm.entrypoints.openai.api_server``
sürecini ve ara ``start_vllm_a40.sh`` kabuğunu komut satırına göre
(``pkill -f``) temizler. Ardından yeni modeli ``runpod/start_vllm_a40.sh``
ile (``LLM_MODEL``/``VLLM_*`` env değişkenleriyle parametrize, bkz. PR #47)
başlatır ve seçimi ``.env``'e kalıcı yazar (pod yeniden başlasa bile aynı
model yüklensin diye, bkz. ``baslat.sh`` adım 3b).

Bilinçli kapsam dışı: ``baslat.sh``'daki üstel-backoff crash-loop
supervisor'ı burada yeniden uygulanmadı — kullanıcı tetikli bir switch'in
kendi crash-loop'u olması gerekmiyor (başarısız olursa ``GET /api/models``
``vllmReady:false`` döner, kullanıcı switch'i tekrar dener).
"""
import asyncio
import os
import signal
import subprocess
from pathlib import Path

WORKSPACE = Path(os.getenv("MERT_SWARM_WORKSPACE", "/workspace/mert-swarm"))
ENV_FILE = WORKSPACE / ".env"
VLLM_PID_FILE = Path("/tmp/swarm_vllm.pid")
VLLM_LOG = WORKSPACE / ".swarm_runtime" / "vllm_switch.log"

MODEL_LLM_DIR = Path("/workspace/llm")

_current_process: asyncio.subprocess.Process | None = None


def model_dir_for(repo: str) -> Path:
    """`runpod/start_vllm_a40.sh`'daki `MODEL_DIR="/workspace/llm/$(basename $MODEL)"`
    ile birebir aynı konvansiyon — model diskte mi diye bakarken de, silerken de
    bu fonksiyon kullanılmalı, yoksa ikisi arasında sapma riski olur."""
    return MODEL_LLM_DIR / os.path.basename(repo)


def is_downloaded(repo: str) -> bool:
    return (model_dir_for(repo) / "config.json").exists()


def _write_env_overrides(values: dict[str, str]) -> None:
    """`.env`'deki `KEY=...` satırlarını günceller/ekler, diğer satırlara dokunmaz."""
    lines = ENV_FILE.read_text().splitlines() if ENV_FILE.exists() else []
    remaining = dict(values)
    new_lines = []
    for line in lines:
        key = line.split("=", 1)[0] if "=" in line else None
        if key in remaining:
            new_lines.append(f"{key}={remaining.pop(key)}")
        else:
            new_lines.append(line)
    for key, val in remaining.items():
        new_lines.append(f"{key}={val}")
    ENV_FILE.write_text("\n".join(new_lines) + "\n")


def _kill_existing_vllm() -> None:
    if VLLM_PID_FILE.exists():
        try:
            pid = int(VLLM_PID_FILE.read_text().strip())
            os.kill(pid, signal.SIGTERM)
        except (ValueError, ProcessLookupError, PermissionError):
            pass
        VLLM_PID_FILE.unlink(missing_ok=True)
    subprocess.run(["pkill", "-f", "vllm.entrypoints.openai.api_server"], check=False)
    subprocess.run(["pkill", "-f", "runpod/start_vllm_a40.sh"], check=False)


async def switch_model(
    repo: str,
    quantization: str | None,
    tool_call_parser: str | None,
    max_model_len: int | None = None,
    max_seqs: int | None = None,
) -> None:
    """Eski vLLM'i durdurur, yeni modeli env değişkenleriyle başlatır ve
    seçimi `.env`'e kalıcı yazar. `GET /health` üzerindeki `vllm_ready`
    yoklayıcısı yeni sürecin hazır olup olmadığını ayrıca takip eder —
    burada beklenmiyor (model yükleme dakikalar sürebilir)."""
    global _current_process
    _kill_existing_vllm()

    # Bu dört anahtar HER switch'te açıkça yazılır (boş string ile de olsa) —
    # aksi halde önceki modelin değeri (ör. VLLM_QUANTIZATION=awq_marlin)
    # .env'de kalıp, kuantize OLMAYAN bir sonraki modele yanlışlıkla
    # uygulanabilirdi (bkz. backend/config/models.json'daki "future" rolündeki
    # quantization=null modeller).
    env_overrides = {
        "LLM_MODEL": repo,
        "VLLM_QUANTIZATION": quantization or "",
        "VLLM_TOOL_CALL_PARSER": tool_call_parser or "",
        "VLLM_MAX_MODEL_LEN": str(max_model_len) if max_model_len is not None else "",
        "VLLM_MAX_SEQS": str(max_seqs) if max_seqs is not None else "",
    }
    _write_env_overrides(env_overrides)

    env = os.environ.copy()
    env.update(env_overrides)
    VLLM_LOG.parent.mkdir(parents=True, exist_ok=True)
    log_fh = open(VLLM_LOG, "ab")  # noqa: SIM115,ASYNC230 — fd alt sürece devredilir, altta kapatılır
    try:
        _current_process = await asyncio.create_subprocess_exec(
            "bash",
            str(WORKSPACE / "runpod" / "start_vllm_a40.sh"),
            env=env,
            stdout=log_fh,
            stderr=log_fh,
        )
    finally:
        # Alt süreç kendi (dup'lanmış) fd kopyasını tutar — ebeveyndeki bu
        # referans kapatılmazsa her switch_model çağrısında bir fd sızardı
        # (bkz. shell_tools.start_service'teki aynı desen).
        log_fh.close()
    VLLM_PID_FILE.write_text(str(_current_process.pid))
