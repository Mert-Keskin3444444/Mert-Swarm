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

# Soğuk başlangıç profiling: Mert'in "tahminle değil kanıtla optimize et"
# talebi üzerine her aşamanın bitişini saniye hassasiyetinde kalıcı bir
# log dosyasına (ve stdout'a) yazıyoruz. Persistent volume'de duruyor
# (repo klonundan BAĞIMSIZ bir konumda — ilk klon öncesi de yazılabilsin
# diye), böylece canlı A40 testinde "önce/sonra" kanıtı bu dosyadan
# doğrudan okunabilir.
PROFILE_LOG="/workspace/.swarm_cold_start_profile.log"
mkdir -p /workspace 2>/dev/null
_PROFILE_T0="$(date +%s.%N)"
: > "$PROFILE_LOG" 2>/dev/null || PROFILE_LOG="/tmp/.swarm_cold_start_profile.log"
stage() {
  local name="$1" now elapsed
  now="$(date +%s.%N)"
  elapsed="$(awk -v a="$_PROFILE_T0" -v b="$now" 'BEGIN{printf "%.2f", (b-a)}' 2>/dev/null || echo "?")"
  # ISO zaman damgası da eklenir: start_vllm_a40.sh ve backend/api/app.py
  # (vLLM gerçek "ready" anı) farklı süreçler olduğu için kendi T0'larına
  # göre ayrı elapsed hesaplıyor — tüm süreçlerin loglarını TEK bir gerçek
  # soğuk-başlangıç süresinde birleştirmek için ortak referans duvar saati.
  echo "[PROFILE] $(date -Is)  t=+${elapsed}s  ${name}" | tee -a "$PROFILE_LOG"
}
stage "baslat.sh başladı"

# Kullanıcının talebi: kullanılmayan Qwen2.5-Coder yedeğini diskten temizle (~20GB boş alan)
rm -rf /workspace/llm/Qwen2.5-Coder-32B-Instruct-AWQ 2>/dev/null || true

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
# Mert'in şüphesi (CTO denetimi, 2026-12-15): bu warmup ile vLLM'in kendi
# ağırlık okuması artık (bir önceki PR'dan beri vLLM çok daha erken
# başladığı için) ZAMANSAL olarak çakışabilir ve aynı ağ-volume disk
# bant genişliğini ikiye bölerek vLLM'in GERÇEK yüklemesini YAVAŞLATABİLİR
# — ki bu tam da warmup'ın önlemeye çalıştığı şeyin tersi olurdu. Canlı
# ölçüm olmadan warmup'ı tamamen kaldırmak (tahminle) riskli; bunun yerine
# bu arka plan okumayı `ionice -c3` (idle I/O sınıfı) + `nice -n19` ile en
# düşük önceliğe alıyoruz — kernel I/O zamanlayıcısı bu okumayı SADECE
# başka hiçbir süreç disk istemiyorken yapar, bu yüzden vLLM'in kendi
# (foreground, normal öncelikli) okumasıyla asla bant genişliği için
# yarışmaz. Çakışsalar bile artık sıfır risk: ya hâlâ fayda sağlar
# (boşta disk varsa) ya da tamamen etkisiz kalır, ama ASLA vLLM'i
# yavaşlatmaz.
MODEL_DIR_WARM="/workspace/llm/$(basename "$LLM_MODEL")"
if [ "${ENABLE_PAGE_CACHE_WARMUP:-0}" = "1" ] && [ -d "$MODEL_DIR_WARM" ]; then
  echo "    Model ağırlıkları arka planda (düşük I/O öncelikli) page cache'e ısıtılıyor ($MODEL_DIR_WARM)..."
  (
    WARM_PRIO_CMD=()
    if command -v ionice >/dev/null 2>&1; then
      WARM_PRIO_CMD=(ionice -c3)
    fi
    if command -v nice >/dev/null 2>&1; then
      WARM_PRIO_CMD+=(nice -n19)
    fi
    "${WARM_PRIO_CMD[@]}" find "$MODEL_DIR_WARM" -type f \( -name '*.safetensors' -o -name '*.bin' -o -name '*.json' \) \
      -exec cat {} + >/dev/null 2>&1
    stage "page-cache warmup (arka plan, düşük öncelik) tamamlandı"
  ) &
fi
stage "page-cache warmup başlatıldı (arka plan)"

# 0. Dev araçları — Mert'in CANLI BUG bulgusu (2026-12-15, pod testi):
#    tools_kurulum.sh (apt-get + gh/uv/node/pnpm/vite/... CLI araçları)
#    SENKRON çalışıyordu ve her yeni pod açılışında 1-2dk sürüp uvicorn'un
#    başlamasını gereksiz yere bekletiyordu — bu araçların HİÇBİRİ backend'i
#    (uvicorn) çalıştırmak için gerekli değil, sadece geliştirme/CI/ileride
#    gereken build adımları içindir. TEK istisna: git — adım 1'deki
#    clone/fetch için şart. Bu yüzden SADECE git'in var olduğundan emin
#    oluyoruz (çoğu RunPod image'ında zaten kurulu olduğu için bu kontrol
#    o durumda anlık/no-op), geri kalan HER ŞEY arka planda kurulur ve
#    uvicorn'u asla bloklamaz.
echo "[0/6] git kontrol ediliyor (adım 1/6 için şart, gerisi arka planda kurulacak)..."
if ! command -v git &>/dev/null; then
  apt-get update -qq && apt-get install -y -qq git
fi
stage "git hazır (adım 0/6 ön kontrol)"

if [ -f "$WORKSPACE/runpod/tools_kurulum.sh" ]; then
  mkdir -p "$WORKSPACE/.swarm_runtime" 2>/dev/null
  (
    bash "$WORKSPACE/runpod/tools_kurulum.sh" >>"$WORKSPACE/.swarm_runtime/tools_kurulum.log" 2>&1
    stage "tools_kurulum.sh (arka plan) tamamlandı"
  ) &
  TOOLS_KURULUM_PID=$!
  stage "tools_kurulum.sh arka planda başlatıldı (adım 0/6, PID $TOOLS_KURULUM_PID) — uvicorn'u beklemiyor"
elif [ -d "$WORKSPACE/.git" ]; then
  : # repo henüz klonlanmadıysa script de yok; ilk klon sonrası bir sonraki çalıştırmada devreye girer
  stage "tools_kurulum.sh henüz yok (ilk klon bekleniyor, adım 0/6)"
else
  stage "tools_kurulum.sh atlandı — repo henüz yok (adım 0/6, ilk klon sonrası senkron çalışacak)"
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
  if git -C "$WORKSPACE" fetch --no-tags --quiet origin "$BRANCH"; then
    git -C "$WORKSPACE" reset --hard "origin/$BRANCH"
    git -C "$WORKSPACE" clean -fd \
      -e .env -e '.env.*' -e .venv -e .swarm_runtime \
      -e .build_hash -e .backend_hash -e .frontend_hash \
      -e frontend/dist -e frontend/node_modules -e desktop/node_modules -e node_modules \
      -e backend/db
  else
    echo "[1/6] UYARI: git fetch başarısız — mevcut (muhtemelen eski) kod ile devam ediliyor." >&2
  fi
  echo "    Deploy edilen commit: $(git -C "$WORKSPACE" rev-parse --short HEAD) — $(git -C "$WORKSPACE" log -1 --format=%s)"
fi
stage "repo güncel (adım 1/6)"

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
#    ne zaman başladığı). NOT (Y2 denetimi, tools_kurulum.sh arka plana
#    alındıktan sonra — bkz. adım 0): `uv` artık bu noktada HENÜZ kurulu
#    olmayabilir (tools_kurulum.sh hâlâ arka planda çalışıyor olabilir).
#    Bu GÜVENLİDİR — start_vllm_a40.sh zaten `command -v uv` ile kontrol
#    edip yoksa `python3 -m venv` + `ensurepip` yoluna sessizce düşüyor
#    (sadece ilk kurulumda, bir kerelik, biraz daha yavaş olabilir; model
#    zaten kuruluysa/venv varsa bu kontrol hiç çalışmaz). Çöküş riski yok.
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
stage "vLLM supervisor başlatıldı (arka plan, GPU yüklemesi sürüyor — gerçek bitiş vllm.log'daki 'vllm_ready' alanında)"

# ARTIK BURADA BEKLENMİYOR: FastAPI vLLM'in GPU'ya yüklenmesini bloklamadan
# paralel başlar (aşağıda adım 5, backend pip install/npm build'den sonra).
# Hazır olma durumu backend/api/app.py içindeki arka plan "vllm_ready"
# yoklayıcısı tarafından takip edilir ve GET /health → {"vllm_ready":
# true/false} olarak anında yansır; MertSwarm.exe açılış ekranı bu alanı
# okuyup kullanıcıya bekleme göstergesi sunabilir.
echo "    vLLM arka planda yükleniyor (log: $VLLM_LOG) — backend pip/npm adımlarıyla paralel, beklemeden devam ediliyor."

# 1b. Akıllı build atlaması — backend (pip) ve frontend (npm) ARTIK
#     BAĞIMSIZ hash'leniyor (önceden TEK ortak hash'ti: frontend'de ufak
#     bir kaynak değişikliği bile gereksiz yere backend pip install'ı da
#     tetikliyordu ve tam tersi). Herhangi bir dosya değişirse sadece o
#     tarafın build'i çalışır — kalite/doğruluk kaybı yok.
BACKEND_HASH_FILE="$WORKSPACE/.backend_hash"
FRONTEND_HASH_FILE="$WORKSPACE/.frontend_hash"
NEW_BACKEND_HASH="$(sha256sum "$WORKSPACE/backend/requirements.txt" 2>/dev/null | cut -d' ' -f1)"
NEW_FRONTEND_HASH="$( { cat "$WORKSPACE/frontend/package-lock.json" 2>/dev/null; \
  find "$WORKSPACE/frontend/src" -type f -exec sha256sum {} \; 2>/dev/null | sort; } \
  | sha256sum | cut -d' ' -f1)"
OLD_BACKEND_HASH=""
[ -f "$BACKEND_HASH_FILE" ] && OLD_BACKEND_HASH="$(cat "$BACKEND_HASH_FILE")"
OLD_FRONTEND_HASH=""
[ -f "$FRONTEND_HASH_FILE" ] && OLD_FRONTEND_HASH="$(cat "$FRONTEND_HASH_FILE")"
SKIP_PY=0
[ "$NEW_BACKEND_HASH" = "$OLD_BACKEND_HASH" ] && [ -d "$VENV" ] && SKIP_PY=1
SKIP_UI=0
[ "$NEW_FRONTEND_HASH" = "$OLD_FRONTEND_HASH" ] && [ -d "$WORKSPACE/frontend/dist" ] && SKIP_UI=1
stage "build hash kontrolü tamamlandı (SKIP_PY=$SKIP_PY, SKIP_UI=$SKIP_UI)"

# 2. Python sanal ortam (senkron — backend bunsuz hiç çalışamaz, uvicorn
#    bu adımı bekleyebilir güvenle).
if [ "$SKIP_PY" = "1" ]; then
  echo "[2/6] Python bağımlılıkları değişmedi, kurulum atlanıyor (.venv mevcut)."
  source "$VENV/bin/activate"
else
  echo "[2/6] Python ortamı hazırlanıyor..."
  python3 -m venv "$VENV"
  source "$VENV/bin/activate"
  pip install --quiet --upgrade pip
  pip install --quiet -r "$WORKSPACE/backend/requirements.txt"
  echo "$NEW_BACKEND_HASH" > "$BACKEND_HASH_FILE"
fi
stage "python venv hazır (adım 2/6)"

# 3. Node.js / npm (UI build) — Mert'in kesin talebi (2026-12-15): frontend
#    build'in uvicorn'u ENGELLEMESİ kabul edilemez (2dk'lık 502 bekleme).
#    frontend/dist zaten diskteyse (çoğu açılış — pod kapanıp açılsa bile
#    kalıcı volume'de durur), uvicorn bunu HEMEN serve etmeye başlar;
#    yeniden build gerekiyorsa (SKIP_UI=0) bu build ARKA PLANDA çalışır ve
#    bittiğinde dosyaları yerinde değiştirir — FastAPI'nin StaticFiles'ı
#    her isteği diskten okur, bu yüzden restart gerekmeden "canlı" güncellenir.
#    SADECE dist hiç yoksa (gerçek ilk açılış, serve edilecek içerik yok)
#    senkron beklenir — o durumda zaten bekleyecek başka içerik yok.
UI_BUILD_LOG="$WORKSPACE/.swarm_runtime/ui_build.log"
mkdir -p "$WORKSPACE/.swarm_runtime"
_ui_build() {
  echo "[3/6] UI build başlıyor..." >>"$UI_BUILD_LOG"
  if ! command -v node &>/dev/null; then
    curl -fsSL https://deb.nodesource.com/setup_20.x | bash - >>"$UI_BUILD_LOG" 2>&1
    apt-get install -y nodejs >>"$UI_BUILD_LOG" 2>&1
  fi
  if ! command -v npm &>/dev/null; then
    apt-get install -y npm >>"$UI_BUILD_LOG" 2>&1
  fi
  cd "$WORKSPACE/frontend" || return 1
  { npm install --prefer-offline || npm install; } >>"$UI_BUILD_LOG" 2>&1
  if npm run build >>"$UI_BUILD_LOG" 2>&1; then
    echo "$NEW_FRONTEND_HASH" > "$FRONTEND_HASH_FILE"
    echo "    UI build tamamlandı → $WORKSPACE/frontend/dist" >>"$UI_BUILD_LOG"
  else
    echo "[UYARI] UI build başarısız — hash yazılmadı, bir sonraki açılışta tekrar denenecek." >>"$UI_BUILD_LOG"
  fi
  cd "$WORKSPACE" || true
}
# Mert'in canlı bulgusu (2026-12-15): koyu arka plan üstünde tüm yazılar
# siyah görünüyordu. Kök neden burada: pod sık sık ("tek pod/tek GPU"
# ihlali sırasında çok sayıda pod açılıp kapanırken) kısa ömürlü olunca,
# arka planda başlatılan _ui_build HİÇ BİTEMEDEN pod değişebiliyor — vite
# build'i önce eski dist/'i boşaltır (emptyOutDir), sonra yeni dosyaları
# yazar; pod bu ikisinin ARASINDA kesilirse kalıcı volume'de index.html
# var ama onun referans verdiği hash'li .css/.js dosyaları eksik/boş kalır.
# FastAPI StaticFiles eksik dosyaya 404 döner, tarayıcı stylesheet'i hiç
# uygulayamaz — html/body için inline stiller (background: var(--bg-deep))
# zaten :root'taki CSS custom property'den geldiği için (bir önceki geçerli
# yüklemeden kalıntı/cache DEĞİL, gerçek karşılaşılan durum budur) arka plan
# doğru görünse bile metin rengi (global.css'in color kuralı) hiç uygulanmaz.
# Bu yüzden "dist var mı" tek başına yeterli değil — dist'in index.html'inin
# referans verdiği TÜM /assets/ dosyalarının gerçekten diskte ve dolu
# olduğu da doğrulanmalı; değilse bozuk sayılıp SENKRON yeniden build edilir.
_dist_is_valid() {
  local index="$WORKSPACE/frontend/dist/index.html"
  [ -s "$index" ] || return 1
  local rel
  while IFS= read -r rel; do
    [ -n "$rel" ] || continue
    [ -s "$WORKSPACE/frontend/dist${rel}" ] || return 1
  done < <(grep -oE '(src|href)="/assets/[^"]+"' "$index" | sed -E 's/^[a-z]+="//; s/"$//')
  return 0
}
DIST_VALID=0
[ -d "$WORKSPACE/frontend/dist" ] && _dist_is_valid && DIST_VALID=1
if [ "$SKIP_UI" = "1" ] && [ "$DIST_VALID" = "0" ]; then
  echo "[3/6] frontend_hash eşleşiyor ama dist bozuk/eksik (yarım kalmış önceki build) — yine de yeniden build edilecek."
  SKIP_UI=0
fi

if [ "$SKIP_UI" = "1" ]; then
  echo "[3/6] UI bağımlılıkları/kaynağı değişmedi, build atlanıyor (frontend/dist mevcut ve geçerli)."
  stage "frontend build atlandı (adım 3/6, SKIP_UI=1)"
elif [ "$DIST_VALID" = "1" ]; then
  echo "[3/6] UI yeniden inşa gerekiyor ama ESKİ dist zaten mevcut VE geçerli — arka planda build ediliyor, uvicorn bekletilmeyecek (log: $UI_BUILD_LOG)."
  ( _ui_build; stage "frontend build (arka plan) tamamlandı" ) &
  UI_BUILD_PID=$!
  stage "frontend build arka planda başlatıldı (adım 3/6, PID $UI_BUILD_PID) — eski (ama geçerli) dist bu arada serve ediliyor"
else
  echo "[3/6] UI build kontrol ediliyor (dist yok ya da bozuk — serve edilecek geçerli içerik yok, senkron bekleniyor)..."
  _ui_build
  stage "frontend build hazır (adım 3/6, senkron — dist yok/bozuktu)"
fi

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
stage "API key hazır (adım 4b/6)"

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
stage "backend (uvicorn) başlatıldı (adım 5/6, arka plan)"

# 6. Hazır
sleep 3
stage "baslat.sh ana akış tamamlandı — UI erişilebilir olmalı (vLLM hâlâ arka planda yükleniyor olabilir, bkz. $PROFILE_LOG ve GET /health.vllm_ready)"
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
