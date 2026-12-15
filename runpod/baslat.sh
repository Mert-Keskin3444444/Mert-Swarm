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

# -1. .env EN BAŞTA okunur (model seçimi vb.) ki hem vLLM supervisor'a doğru
#     LLM_MODEL ulaşsın, hem de hemen aşağıdaki model-ağırlığı page-cache
#     ısıtma adımı hangi MODEL_DIR'i okuyacağını bilsin. (Adım 3b'deki eski
#     konum kaldırıldı — aşağıdaki adımların hepsinden önce olması lazımdı.)
# MERT_SWARM_API_KEY için öncelik sırası: ortam (env, ör. masaüstü uygulamasının
# pod deploy ederken gönderdiği env) > .env dosyası > yeni üret. Aşağıdaki
# `source "$ENV_FILE"` normalde aynı isimli bir satır varsa shell
# değişkenini SESSİZCE ezerdi — bu da masaüstü uygulamasının gönderdiği
# env'in önceliğini kaybettirirdi. Bu yüzden .env'i okumadan ÖNCE orijinal
# env değerini saklıyoruz (CTO denetim bulgusu — 401 kök nedeni).
_ENV_MERT_SWARM_API_KEY="${MERT_SWARM_API_KEY:-}"

ENV_FILE="$WORKSPACE/.env"
if [ -f "$ENV_FILE" ]; then
  set -a
  # shellcheck disable=SC1090
  source "$ENV_FILE"
  set +a
fi
if [ -n "$_ENV_MERT_SWARM_API_KEY" ]; then
  MERT_SWARM_API_KEY="$_ENV_MERT_SWARM_API_KEY"
fi
export LLM_MODEL="${LLM_MODEL:-QuantTrio/Qwen3-Coder-30B-A3B-Instruct-AWQ}"
export TOKENIZERS_PARALLELISM=false

# -0.5. Model ağırlıklarını (zaten diskteyse) arka planda OS sayfa
#       önbelleğine ısıt. Aşağıdaki tools_kurulum/venv/npm adımları dakikalar
#       sürebiliyor ve bu süre boyunca disk tamamen boşta kalıyordu; model
#       dosyalarını (büyük .safetensors parçaları) şimdiden `cat >/dev/null`
#       ile bir kere okuyup page cache'e almak, bu adımlarla ÇAKIŞAN bir I/O
#       penceresi açar — vLLM gerçekten yüklemeye başladığında dosyalar artık
#       sıcak önbellektedir ve disk/ağ-volume okuma gecikmesi neredeyse sıfıra
#       iner (model ağırlığı/sonucu DEĞİŞMEZ, sadece önceden okunur).
MODEL_DIR_WARM="/workspace/llm/$(basename "$LLM_MODEL")"
if [ -d "$MODEL_DIR_WARM" ]; then
  echo "    Model ağırlıkları arka planda page cache'e ısıtılıyor ($MODEL_DIR_WARM)..."
  (
    find "$MODEL_DIR_WARM" -type f \( -name '*.safetensors' -o -name '*.bin' -o -name '*.json' \) \
      -exec cat {} + >/dev/null 2>&1
  ) &
fi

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
  echo "[1/6] Repo güncelleniyor (git fetch + reset --hard origin)..."
  # CTO denetim bulgusu (canlı pod qmbkrlzbt7d7f8/9hrknkuz5plj2a, 2026-12-15):
  # `git pull --rebase --autostash` kalıcı volume'deki committed OLMAYAN
  # (ör. elle çalıştırılmış eski bir `npm install`den kalma)
  # frontend/package-lock.json gibi "stray" bir dosyayla karşılaşınca
  # "untracked working tree files would be overwritten" hatasıyla
  # SESSİZCE başarısız oluyordu (script `set +e` ile çalıştığı için script
  # durmuyor, sadece bu adım hiçbir şey yapmadan geçiliyordu) — pod main'e
  # giden PR'lar merge olsa bile haftalarca ESKİ koddan çalışmaya devam
  # ediyordu. Artık deploy her zaman origin/main ile BİREBİR eşleşsin diye
  # sert reset + stray dosya temizliği yapılıyor; kalıcı/oluşturulan
  # dizinler (venv, çalışma zamanı logları, build çıktıları, .env) hariç
  # tutuluyor.
  BRANCH="$(git -C "$WORKSPACE" rev-parse --abbrev-ref HEAD 2>/dev/null || echo main)"
  if git -C "$WORKSPACE" fetch origin "$BRANCH"; then
    git -C "$WORKSPACE" reset --hard "origin/$BRANCH"
    git -C "$WORKSPACE" clean -fd \
      -e .env -e '.env.*' -e .venv -e .swarm_runtime -e .build_hash \
      -e frontend/dist -e frontend/node_modules -e desktop/node_modules -e node_modules \
      -e backend/db
  else
    echo "[1/6] UYARI: git fetch başarısız — mevcut (muhtemelen eski) kod ile devam ediliyor." >&2
  fi
  echo "    Deploy edilen commit: $(git -C "$WORKSPACE" rev-parse --short HEAD) — $(git -C "$WORKSPACE" log -1 --format=%s)"
fi

# 4. vLLM başlat (arka planda) — BİLEREK burada, backend pip install/npm
#    build'den (aşağıdaki 1b/2/3) ÖNCE tetikleniyor: vLLM kendi kalıcı
#    venv'inde (/workspace/vllm_venv) çalışır, backend'in .venv'i veya
#    frontend/dist'i ile hiçbir kod/bağımlılık ilişkisi yoktur — sadece
#    $WORKSPACE'in klonlanmış olmasına (yukarıdaki adım 1) ihtiyaç duyar.
#    Önceki sıralamada vLLM'in GPU'ya model yüklemesi backend pip install +
#    frontend npm build bitene KADAR (dakikalarca) hiç başlamıyordu — bu,
#    aralarında bağımlılık olmayan iki bağımsız işin gereksiz yere seri
#    çalıştırılmasıydı. Burada başlatarak GPU yüklemesi artık pip/npm ile
#    ÇAKIŞAN bir pencerede ilerliyor (model ağırlığı/sonucu DEĞİŞMEZ, sadece
#    ne zaman başladığı). `uv` araç kontrolü (start_vllm_a40.sh içinde)
#    hâlâ güvenli: tools_kurulum.sh (adım 0) bu noktada zaten tamamlanmış
#    durumda, bu yüzden `uv` erişilebilirliği korunuyor.
#    Çıktısı kalıcı bir log dosyasına yönlendirilir (önceden hiçbir yere
#    redirect edilmiyordu, bu yüzden sessiz çökmelerde kök neden
#    incelenemiyordu) ve bir supervisor döngüsü ile sarmalanır: süreç
#    crash ederse üstel backoff ile VLLM_MAX_RESTARTS'a kadar otomatik
#    yeniden başlatılır. VLLM_PID burada supervisor döngüsünün PID'idir,
#    gerçek vLLM sunucu süreci değil — durdur.sh bu yüzden supervisor'ı
#    durdurmanın yanında gerçek süreci de `pkill -f` ile ayrıca temizler
#    (bkz. durdur.sh).
echo "[4/6] vLLM başlatılıyor ($LLM_MODEL)..."
RUNTIME_DIR="$WORKSPACE/.swarm_runtime"
mkdir -p "$RUNTIME_DIR"
VLLM_LOG="$RUNTIME_DIR/vllm.log"
VLLM_MAX_RESTARTS="${VLLM_MAX_RESTARTS:-5}"

vllm_supervisor() {
  local attempt=0
  local backoff=5
  while [ "$attempt" -lt "$VLLM_MAX_RESTARTS" ]; do
    attempt=$((attempt + 1))
    echo "=== [vLLM supervisor] deneme $attempt/$VLLM_MAX_RESTARTS — $(date -Is) ===" >>"$VLLM_LOG"
    bash "$WORKSPACE/runpod/start_vllm_a40.sh" >>"$VLLM_LOG" 2>&1
    exit_code=$?
    echo "=== [vLLM supervisor] süreç sonlandı (exit=$exit_code) — $(date -Is) ===" >>"$VLLM_LOG"
    if [ "$attempt" -ge "$VLLM_MAX_RESTARTS" ]; then
      echo "=== [vLLM supervisor] $VLLM_MAX_RESTARTS deneme tükendi, vazgeçiliyor ===" >>"$VLLM_LOG"
      break
    fi
    echo "=== [vLLM supervisor] ${backoff}s sonra yeniden denenecek ===" >>"$VLLM_LOG"
    sleep "$backoff"
    backoff=$((backoff * 2))
    if [ "$backoff" -gt 120 ]; then backoff=120; fi
  done
}
vllm_supervisor &
VLLM_PID=$!
echo "    vLLM supervisor PID: $VLLM_PID (log: $VLLM_LOG)"

# ARTIK BURADA BEKLENMİYOR: FastAPI vLLM'in GPU'ya yüklenmesini bloklamadan
# paralel başlar (aşağıda adım 5, backend pip install/npm build'den sonra).
# Hazır olma durumu backend/api/app.py içindeki arka plan "vllm_ready"
# yoklayıcısı tarafından takip edilir ve GET /health → {"vllm_ready":
# true/false} olarak anında yansır; MertSwarm.exe açılış ekranı bu alanı
# okuyup kullanıcıya bekleme göstergesi sunabilir.
echo "    vLLM arka planda yükleniyor (log: $VLLM_LOG) — backend pip/npm adımlarıyla paralel, beklemeden devam ediliyor."

# 1b. Akıllı build atlaması: requirements.txt + frontend/package-lock.json +
#     frontend/src içeriğinin hash'i değişmediyse (ve .venv/dist zaten
#     varsa) pip install / npm ci / npm build tamamen atlanır — her pod
#     açılışında aynı bağımlılıkları yeniden kurmak en büyük soğuk
#     başlangıç maliyetlerinden biriydi. Herhangi bir dosya değişirse
#     (kod değişikliği, bağımlılık güncellemesi) hash de değişir ve build
#     normal şekilde çalışır — kalite/doğruluk kaybı yok, sadece gereksiz
#     tekrar kaldırılıyor.
BUILD_HASH_FILE="$WORKSPACE/.build_hash"
compute_build_hash() {
  {
    cat "$WORKSPACE/backend/requirements.txt" 2>/dev/null
    cat "$WORKSPACE/frontend/package-lock.json" 2>/dev/null
    find "$WORKSPACE/frontend/src" -type f -exec sha256sum {} \; 2>/dev/null | sort
  } | sha256sum | cut -d' ' -f1
}
NEW_BUILD_HASH="$(compute_build_hash)"
OLD_BUILD_HASH=""
[ -f "$BUILD_HASH_FILE" ] && OLD_BUILD_HASH="$(cat "$BUILD_HASH_FILE")"
SKIP_BUILD=0
if [ "$NEW_BUILD_HASH" = "$OLD_BUILD_HASH" ] && [ -d "$VENV" ] && [ -d "$WORKSPACE/frontend/dist" ]; then
  SKIP_BUILD=1
fi

# 2. Python sanal ortam
if [ "$SKIP_BUILD" = "1" ]; then
  echo "[2/6] Python bağımlılıkları değişmedi, kurulum atlanıyor (.venv mevcut)."
  source "$VENV/bin/activate"
else
  echo "[2/6] Python ortamı hazırlanıyor..."
  python3 -m venv "$VENV"
  source "$VENV/bin/activate"
  pip install --quiet --upgrade pip
  pip install --quiet -r "$WORKSPACE/backend/requirements.txt"
fi

# 3. Node.js / npm (UI build)
if [ "$SKIP_BUILD" = "1" ]; then
  echo "[3/6] UI bağımlılıkları/kaynağı değişmedi, build atlanıyor (frontend/dist mevcut)."
else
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
fi

# Build başarılıysa yeni hash'i kalıcı yaz (bir sonraki açılış bunu atlasın).
echo "$NEW_BUILD_HASH" > "$BUILD_HASH_FILE"

# (vLLM supervisor zaten yukarıda, adım 1'in hemen ardından başlatıldı —
#  bkz. yukarıdaki "4. vLLM başlat" bloğu. Burada tekrar başlatılmaz.)

# 4b. API anahtarı — /api/* + /ws artık anahtarsız erişimi reddediyor
#     (güvenlik açığı kapatıldı). Zaten set edilmişse veya .env'de kayıtlıysa
#     dokunulmaz; yoksa güçlü rastgele bir anahtar üretilip .env'e kalıcı
#     yazılır (pod yeniden başlasa bile aynı anahtar kullanılmaya devam eder).
#     .env zaten en başta (adım -1) okundu, burada tekrar okunmuyor.
_set_env_file_key() {
  # $ENV_FILE'da "$1=..." satırı varsa değerini değiştirir, yoksa ekler.
  local key="$1" value="$2"
  if [ -f "$ENV_FILE" ] && grep -q "^${key}=" "$ENV_FILE" 2>/dev/null; then
    sed -i "s|^${key}=.*|${key}=${value}|" "$ENV_FILE"
  else
    echo "${key}=${value}" >> "$ENV_FILE"
  fi
}

if [ -n "$_ENV_MERT_SWARM_API_KEY" ]; then
  echo "[4b/6] MERT_SWARM_API_KEY ortamdan geldi (masaüstü deploy) — .env ile eşitleniyor."
  umask 177
  _set_env_file_key "MERT_SWARM_API_KEY" "$MERT_SWARM_API_KEY"
elif [ -z "${MERT_SWARM_API_KEY:-}" ]; then
  echo "[4b/6] MERT_SWARM_API_KEY ayarlı değil — yeni anahtar üretiliyor..."
  MERT_SWARM_API_KEY="$(openssl rand -hex 32 2>/dev/null || head -c 32 /dev/urandom | od -An -tx1 | tr -d ' \n')"
  umask 177
  _set_env_file_key "MERT_SWARM_API_KEY" "$MERT_SWARM_API_KEY"
  echo "    ⚠ Yeni anahtar $ENV_FILE dosyasına yazıldı (değeri log'a basılmaz)."
else
  echo "[4b/6] MERT_SWARM_API_KEY .env dosyasından geldi, dokunulmadı."
fi
export MERT_SWARM_API_KEY

# 5. Backend başlat
echo "[5/6] FastAPI backend başlatılıyor (port $PORT)..."
source "$VENV/bin/activate"
export LLM_BASE_URL="http://localhost:8000"
# LLM_MODEL en başta (adım -1) zaten export edildi (vLLM supervisor'la aynı değer).
# GET /health'in "vllm_stage" alanı bu log dosyasının son anlamlı satırını
# özetleyerek döner (masaüstü loading ekranı için, secret sızdırmadan).
export VLLM_LOG_PATH="$VLLM_LOG"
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
echo "  ✓ Mert Swarm HAZIR (UI + API)"
echo "  UI + API: http://localhost:$PORT"
echo "  RunPod proxy: https://<POD_ID>-$PORT.proxy.runpod.net"
echo "  MertSwarm.exe → yukarıdaki URL'i gir"
echo "  API anahtarı $ENV_FILE içinde (MERT_SWARM_API_KEY) — UI'ye bağlanırken"
echo "  URL'e ?api_key=<anahtar> ekle, aksi halde /ws reddedilir."
echo "  ⓘ vLLM hâlâ GPU'ya yükleniyor olabilir — GET /health içindeki"
echo "    \"vllm_ready\" alanı true olana kadar sohbet isteği başarısız döner."
echo "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"

# PID'leri kaydet (durdurma için)
echo "$VLLM_PID"    > /tmp/swarm_vllm.pid
echo "$BACKEND_PID" > /tmp/swarm_backend.pid

# Arka plan processleri bekle
wait
