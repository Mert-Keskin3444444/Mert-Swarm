#!/usr/bin/env bash
# =============================================================================
# baslat.sh — Mert Swarm tam başlatma scripti
# Kullanım: bash /workspace/mert-swarm/runpod/baslat.sh
# Pod silinip yenisi açılsa bile sadece bunu çalıştırmak yeterli.
# =============================================================================
set +e  # hataları yakala ama durma

REPO_URL="https://github.com/Mert-Keskin3444444/Mert-Swarm.git"
WORKSPACE="/workspace/mert-swarm"
LLM_DIR="/workspace/llm"
VENV="$WORKSPACE/.venv"
PORT=7779

echo "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
echo "  Mert Swarm Desktop — Başlatılıyor"
echo "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"

# 0. Dev araçları (idempotent, kalıcı /workspace/tools) — uv/pytest/ruff/mypy,
#    Node/npm/pnpm/TypeScript/Vite, git, gh CLI, ripgrep, jq, sqlite3, ffmpeg, build-essential/cmake
echo "[0/6] Geliştirme araçları kontrol ediliyor..."
if [ -f "$WORKSPACE/runpod/tools_kurulum.sh" ]; then
  bash "$WORKSPACE/runpod/tools_kurulum.sh"
elif [ -d "$WORKSPACE/.git" ]; then
  : # repo henüz klonlanmadıysa script de yok; ilk klon sonrası bir sonraki çalıştırmada devreye girer
fi
export PATH="/workspace/tools/uv:$HOME/.local/bin:$PATH"

# 1. Repo — clone veya pull
if [ ! -d "$WORKSPACE/.git" ]; then
  echo "[1/6] Repo klonlanıyor..."
  git clone "$REPO_URL" "$WORKSPACE"
  # İlk klondan hemen sonra araçları da kur (bir önceki adımda script henüz yoktu)
  [ -f "$WORKSPACE/runpod/tools_kurulum.sh" ] && bash "$WORKSPACE/runpod/tools_kurulum.sh"
else
  echo "[1/6] Repo güncelleniyor (git pull)..."
  git -C "$WORKSPACE" pull --rebase --autostash
fi

# 2. Python sanal ortam
echo "[2/6] Python ortamı hazırlanıyor..."
python3 -m venv "$VENV"
source "$VENV/bin/activate"
pip install --quiet --upgrade pip
pip install --quiet -r "$WORKSPACE/backend/requirements.txt"

# 3. Node.js / npm (UI build)
echo "[3/6] UI build kontrol ediliyor..."
if ! command -v node &>/dev/null; then
  curl -fsSL https://deb.nodesource.com/setup_20.x | bash -
  apt-get install -y nodejs
fi
if ! command -v npm &>/dev/null; then
  apt-get install -y npm
fi
cd "$WORKSPACE/frontend"
npm install --prefer-offline || npm install
npm run build || echo "[UYARI] UI build başarısız, devam ediliyor..."
cd "$WORKSPACE"
echo "    UI build hazır → $WORKSPACE/frontend/dist"

# 4. vLLM başlat (arka planda)
echo "[4/6] vLLM başlatılıyor (Qwen2.5-Coder-32B-AWQ)..."
bash "$WORKSPACE/runpod/start_vllm_a40.sh" &
VLLM_PID=$!
echo "    vLLM PID: $VLLM_PID"

# vLLM hazır olana kadar bekle (max 3 dk)
echo "    vLLM hazır olana kadar bekleniyor..."
for i in $(seq 1 36); do
  if curl -sf http://localhost:8000/health >/dev/null 2>&1; then
    echo "    ✓ vLLM hazır ($((i*5))s)"
    break
  fi
  sleep 5
done

# 4b. API anahtarı — /api/* + /ws artık anahtarsız erişimi reddediyor
#     (güvenlik açığı kapatıldı). Zaten set edilmişse veya .env'de kayıtlıysa
#     dokunulmaz; yoksa güçlü rastgele bir anahtar üretilip .env'e kalıcı
#     yazılır (pod yeniden başlasa bile aynı anahtar kullanılmaya devam eder).
ENV_FILE="$WORKSPACE/.env"
if [ -f "$ENV_FILE" ]; then
  set -a
  # shellcheck disable=SC1090
  source "$ENV_FILE"
  set +a
fi
if [ -z "${MERT_SWARM_API_KEY:-}" ]; then
  echo "[4b/6] MERT_SWARM_API_KEY ayarlı değil — yeni anahtar üretiliyor..."
  MERT_SWARM_API_KEY="$(openssl rand -hex 32 2>/dev/null || head -c 32 /dev/urandom | od -An -tx1 | tr -d ' \n')"
  umask 177
  echo "MERT_SWARM_API_KEY=$MERT_SWARM_API_KEY" >> "$ENV_FILE"
  echo "    ⚠ Yeni anahtar $ENV_FILE dosyasına yazıldı (değeri log'a basılmaz)."
else
  echo "[4b/6] MERT_SWARM_API_KEY zaten ayarlı, dokunulmadı."
fi
export MERT_SWARM_API_KEY

# 5. Backend başlat
echo "[5/6] FastAPI backend başlatılıyor (port $PORT)..."
source "$VENV/bin/activate"
export LLM_BASE_URL="http://localhost:8000"
export LLM_MODEL="Qwen/Qwen2.5-Coder-32B-Instruct-AWQ"
export UI_DIST="$WORKSPACE/frontend/dist"
# Auto-sleep: RUNPOD_API_KEY ve RUNPOD_POD_ID ortam değişkenlerini ayarla
# (RunPod konteynerinde $RUNPOD_POD_ID otomatik gelir)
export RUNPOD_POD_ID="${RUNPOD_POD_ID:-}"
export RUNPOD_API_KEY="${RUNPOD_API_KEY:-}"
export IDLE_TIMEOUT_SEC="${IDLE_TIMEOUT_SEC:-1800}"

uvicorn backend.api.app:app \
  --host 0.0.0.0 \
  --port "$PORT" \
  --workers 1 \
  --log-level info \
  --app-dir "$WORKSPACE" &
BACKEND_PID=$!
echo "    Backend PID: $BACKEND_PID"

# 6. Hazır
sleep 3
echo ""
echo "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
echo "  ✓ Mert Swarm HAZIR"
echo "  UI + API: http://localhost:$PORT"
echo "  RunPod proxy: https://<POD_ID>-$PORT.proxy.runpod.net"
echo "  MertSwarm.exe → yukarıdaki URL'i gir"
echo "  API anahtarı $ENV_FILE içinde (MERT_SWARM_API_KEY) — UI'ye bağlanırken"
echo "  URL'e ?api_key=<anahtar> ekle, aksi halde /ws reddedilir."
echo "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"

# PID'leri kaydet (durdurma için)
echo "$VLLM_PID"    > /tmp/swarm_vllm.pid
echo "$BACKEND_PID" > /tmp/swarm_backend.pid

# Arka plan processleri bekle
wait
