#!/usr/bin/env bash
# =============================================================================
# start_vllm_a40.sh — A40 48GB için vLLM sunucusu
# Varsayılan model: Qwen/Qwen2.5-Coder-32B-Instruct-AWQ (~20GB VRAM, değiştirilmedi)
#
# Model/quantization/tool-call-parser/max-model-len artık env değişkenleriyle
# dışarıdan parametrize edilir (backend/api/models.py → POST /api/models/switch
# bu script'i farklı değerlerle çağırıp vLLM'i yeniden başlatabilsin diye,
# bkz. FAZ 4 — Qwen3-Coder-30B-A3B birincil model geçişi). Varsayılanlar
# birebir önceki sabit değerlerdir, hiçbir mevcut davranış değişmedi:
#
#   LLM_MODEL="QuantTrio/Qwen3-Coder-30B-A3B-Instruct-AWQ" \
#   VLLM_TOOL_CALL_PARSER="qwen3_coder" \
#     bash start_vllm_a40.sh
#
# backend/api/app.py da aynı LLM_MODEL'i okur — ikisi birlikte değiştirilmeli.
#
# vLLM artık kalıcı volume üzerindeki /workspace/vllm_venv'e kuruluyor:
# ilk pod açılışında kurulum (~4GB indirme) bir kez yapılır, sonraki her
# pod açılışında venv zaten var olduğundan kurulum tamamen atlanır (önceki
# davranış: sistem Python'a her pod açılışında yeniden `pip install vllm`,
# ~5 dk + VRAM %0 bekleme — canlı A40 testinde yakalandı).
# =============================================================================
set -euo pipefail

# FlashInfer sampling kernel'inin JIT derlemesi bazı CUDA/toolchain
# kombinasyonlarında `nvcc fatal: Unknown option --compress-mode=size`
# hatasıyla başarısız oluyor ve bu da "Engine core initialization failed"
# ile sessiz çöküşe yol açıyor (ara sıra başarılı olmalar muhtemelen
# flashinfer JIT cache'inin önceden derlenmiş olmasına bağlıydı). Native
# sampler'a dönerek JIT derlemesini tamamen devre dışı bırakıyoruz — bkz.
# vLLM'in kendi uyarı mesajı (topk_topp_sampler.py).
export VLLM_USE_FLASHINFER_SAMPLER="${VLLM_USE_FLASHINFER_SAMPLER:-0}"
export VLLM_TORCH_COMPILE_LEVEL="${VLLM_TORCH_COMPILE_LEVEL:-0}"
export VLLM_LOGGING_LEVEL="${VLLM_LOGGING_LEVEL:-WARNING}"
export PYTHONDONTWRITEBYTECODE=1
export VLLM_NO_USAGE_STATS=1
export DO_NOT_TRACK=1

# Soğuk başlangıç profiling (Mert'in talebi): bu script kendi alt-süreci
# olarak çalıştığı için baslat.sh'ın PROFILE_LOG/stage() fonksiyonunu
# miras almaz — kendi saati ve kendi log satır öneki ile aynı kalıcı
# dosyaya (varsa) ekliyoruz, yoksa sadece stdout'a (zaten vllm.log'a
# yönlendiriliyor).
_VLLM_PROFILE_LOG="/workspace/.swarm_cold_start_profile.log"
_VLLM_T0="$(date +%s.%N)"
vllm_stage() {
  local name="$1" now elapsed
  now="$(date +%s.%N)"
  elapsed="$(awk -v a="$_VLLM_T0" -v b="$now" 'BEGIN{printf "%.2f", (b-a)}' 2>/dev/null || echo "?")"
  local line="[PROFILE vLLM] $(date -Is)  t(vllm)=+${elapsed}s  ${name}"
  echo "$line"
  [ -w "$(dirname "$_VLLM_PROFILE_LOG")" ] && echo "$line" >>"$_VLLM_PROFILE_LOG" 2>/dev/null
}
vllm_stage "start_vllm_a40.sh başladı"

MODEL="${LLM_MODEL:-QuantTrio/Qwen3-Coder-30B-A3B-Instruct-AWQ}"
MODEL_DIR="/workspace/llm/$(basename $MODEL)"
PORT=8000
MAX_SEQS="${VLLM_MAX_SEQS:-8}"
QUANTIZATION="${VLLM_QUANTIZATION:-awq_marlin}"
MAX_MODEL_LEN="${VLLM_MAX_MODEL_LEN:-32768}"
TOOL_CALL_PARSER="${VLLM_TOOL_CALL_PARSER:-qwen3_coder}"

# Kalıcı venv (kalıcı volume /workspace üzerinde) — pod her kapanıp
# açıldığında vLLM'in yeniden kurulmasını önler.
VENV_DIR="/workspace/vllm_venv"
PYTHON_BIN="$VENV_DIR/bin/python"
PIP_BIN="$VENV_DIR/bin/pip"
HF_BIN="$VENV_DIR/bin/hf"

echo "[vLLM] Model: $MODEL"
echo "[vLLM] Port:  $PORT"
echo "[vLLM] Max parallel sequences: $MAX_SEQS"
echo "[vLLM] Quantization: $QUANTIZATION, max-model-len: $MAX_MODEL_LEN, tool-call-parser: $TOOL_CALL_PARSER"
echo "[vLLM] venv: $VENV_DIR"

NEEDS_INSTALL=0
if [ ! -x "$PYTHON_BIN" ]; then
  echo "[vLLM] Kalıcı venv bulunamadı, oluşturuluyor → $VENV_DIR"
  NEEDS_INSTALL=1
elif [ ! -d "$VENV_DIR/lib/python3.11/site-packages/vllm" ] && ! "$PYTHON_BIN" -c "import vllm" 2>/dev/null; then
  # Venv/python ikili dosyası var ama vllm paketi içe aktarılamıyor —
  # önceki bir kurulumun yarıda kesilmiş/bozuk kalıntısı (ör. pip
  # ikili dosyası bile eksik). Sadece "python çalıştırılabilir mi"
  # kontrolü bunu yakalamıyordu ve her pod açılışında sessizce
  # "ModuleNotFoundError: No module named 'vllm'" ile çöküyordu.
  echo "[vLLM] Kalıcı venv bozuk/eksik (vllm içe aktarılamıyor), yeniden kuruluyor → $VENV_DIR"
  rm -rf "$VENV_DIR"
  NEEDS_INSTALL=1
else
  echo "[vLLM] Kalıcı venv zaten mevcut ve vllm kurulu, kurulum atlanıyor."
fi
vllm_stage "venv/vllm kontrolü tamamlandı (NEEDS_INSTALL=$NEEDS_INSTALL)"

if [ "$NEEDS_INSTALL" = "1" ]; then
  # Her iki üst daldan (python yok/çalıştırılamıyor VEYA vllm import
  # edilemiyor) buraya gelinebilir; ikinci dal zaten rm -rf yapıyor ama
  # ilk dal yapmıyordu — bu yüzden "python yok ama dizin zaten var" (ör.
  # başka bir ajanın/denemenin yarıda kalan `rm -rf && install` adımı,
  # ya da bozuk bir önceki `python3 -m venv` çıktısı) durumunda `uv venv`
  # "directory already exists" ile exit 2 veriyor ve 5 supervisor denemesi
  # de AYNI hatayla tükeniyordu (canlı A40 podu qmbkrlzbt7d7f8'de
  # yakalandı). Kurulum her zaman tamamen boş bir dizine yapılsın diye
  # burada koşulsuz temizleniyor.
  rm -rf "$VENV_DIR"
  if command -v uv >/dev/null 2>&1; then
    # `uv venv` pip'i varsayılan olarak venv'e KURMAZ ("seedsiz" mod).
    # Önceki sürüm venv'i önce yaratıp sonra `$PYTHON_BIN -m ensurepip`
    # ile pip'i içine kurmaya çalışıyordu ama bu adım bazı ortamlarda
    # sessizce (`|| true` ile yutularak) başarısız oluyor, böylece bir
    # sonraki `$PIP_BIN install` satırı "pip: not found" ile çöküyordu —
    # canlı A40 testinde ikinci kez yakalanan regresyon. Çözüm: pip'e
    # hiç ihtiyaç duymadan doğrudan `uv pip install --python` ile venv'in
    # python'una kuruyoruz (uv kendi paket yöneticisi, ayrı bir pip
    # ikili dosyası gerektirmez).
    uv venv "$VENV_DIR" --python 3.11
    echo "[vLLM] vllm + huggingface_hub + fastsafetensors kuruluyor (uv pip install, ilk açılış ~4GB)..."
    uv pip install --python "$PYTHON_BIN" -q vllm huggingface_hub fastsafetensors
  else
    python3 -m venv "$VENV_DIR"
    "$PYTHON_BIN" -m ensurepip --upgrade
    "$PIP_BIN" install -q -U pip
    echo "[vLLM] vllm + huggingface_hub + fastsafetensors kuruluyor (ilk açılış, ~4GB)..."
    "$PIP_BIN" install -q vllm huggingface_hub fastsafetensors
  fi
  if ! "$PYTHON_BIN" -c "import vllm" 2>/dev/null; then
    echo "[vLLM] HATA: kurulumdan sonra bile vllm içe aktarılamıyor, başlatılmıyor." >&2
    exit 1
  fi
  vllm_stage "vllm venv kurulumu tamamlandı (ilk açılış maliyeti, ~4GB)"
fi

# Model indir (yoksa). Zaten diskteyse (config.json var) hiçbir HF ağ
# çağrısı yapılmaz — HF_HUB_OFFLINE/TRANSFORMERS_OFFLINE bunu ayrıca
# garanti eder (bazı kütüphaneler config.json varken bile revizyon/etag
# kontrolü için küçük bir HTTP isteği atabiliyor; offline bayrakları bunu
# tamamen keser, soğuk başlangıçta gereksiz bekleme kalmaz).
#
# NOT: önceden `pip install "huggingface_hub[cli]"` + `huggingface-cli
# download` kullanılıyordu. Güncel huggingface_hub artık "cli" extra'sını
# sağlamıyor (pip sessizce sadece uyarı basıp devam ediyor) ve
# `huggingface-cli` komutu kurulu gelmiyor ("command not found", exit 127)
# — canlı A40 testinde (Kural Uyumcu bulgusu) yakalandı. `hf` komutu
# huggingface_hub paketiyle birlikte gelir, ayrı extra gerekmez.
if [ ! -f "$MODEL_DIR/config.json" ]; then
  echo "[vLLM] Model indiriliyor → $MODEL_DIR"
  mkdir -p "$MODEL_DIR"
  "$HF_BIN" download "$MODEL" --local-dir "$MODEL_DIR"
  # Yukarıdaki satır sessizce (set -e'yi atlatarak) başarısız olursa
  # vLLM'in boş bir dizinle başlatılmaya çalışılmasını önlemek için
  # açık bir son kontrol: config.json hâlâ yoksa burada gürültülü dur.
  if [ ! -f "$MODEL_DIR/config.json" ]; then
    echo "[vLLM] HATA: model indirilemedi, $MODEL_DIR/config.json yok. vLLM başlatılmıyor." >&2
    exit 1
  fi
  vllm_stage "model indirme tamamlandı"
fi
export HF_HUB_OFFLINE=1
export TRANSFORMERS_OFFLINE=1
vllm_stage "model dizini hazır, GPU'ya ağırlık yükleme başlıyor (disk→GPU — page-cache warmup ile burada çakışma olasılığı en yüksek nokta)"

# Ağırlık yükleme hızı: fastsafetensors kuruluysa (ve vLLM bu load-format'ı
# destekliyorsa) paralel/mmap tabanlı yükleme kullan — model hassasiyeti/
# ağırlıkları DEĞİŞMEZ, sadece diskten GPU'ya kopyalama şekli değişir.
# Kurulu değilse ya da vLLM sürümü desteklemiyorsa sessizce varsayılana
# (safetensors, tek iş parçacıklı) düş — asla başlatmayı engellemez.
#
# Bu kontrol `vllm.config`'i içe aktarıyor, ki bu da torch/CUDA dahil
# vLLM'in AYNI ağır import zincirini ayrı bir Python sürecinde İKİNCİ
# KEZ tetikliyordu (asıl sunucu süreci birazdan zaten aynısını yapacak)
# — "neden her açılış yavaş" sorusunda ölçülen gerçek bir katkı (canlı
# A40 podunda bu tek kontrol ~20sn+ sürdü). Venv ömrü boyunca sonuç
# değişmediği için (aynı vllm+fastsafetensors sürümü) sonuç venv'in
# içine tek seferlik önbelleklenip sonraki her açılışta ÖNBELLEKTEN
# okunuyor; venv yeniden kurulduğunda (NEEDS_INSTALL=1 → rm -rf
# "$VENV_DIR") önbellek de onunla birlikte siliniyor, bu yüzden stale
# kalamaz.
FASTST_CACHE="$VENV_DIR/.fastsafetensors_supported"
if [ ! -f "$FASTST_CACHE" ]; then
  if "$PYTHON_BIN" -c "import fastsafetensors" 2>/dev/null \
     && "$PYTHON_BIN" -c "
import sys
from vllm.config import LoadFormat
sys.exit(0 if 'fastsafetensors' in [f.value for f in LoadFormat] else 1)
" 2>/dev/null; then
    echo "1" > "$FASTST_CACHE"
  else
    echo "0" > "$FASTST_CACHE"
  fi
fi
LOAD_FORMAT_ARGS=()
if [ "$(cat "$FASTST_CACHE" 2>/dev/null)" = "1" ]; then
  echo "[vLLM] fastsafetensors bulundu, hızlı ağırlık yükleme etkin (önbellekten)."
  LOAD_FORMAT_ARGS=(--load-format fastsafetensors)
else
  echo "[vLLM] fastsafetensors yok/desteklenmiyor, varsayılan safetensors yükleme kullanılacak (önbellekten)."
fi
vllm_stage "fastsafetensors kontrolü tamamlandı (load_format=${LOAD_FORMAT_ARGS[1]:-safetensors-varsayılan}) — sunucu başlıyor"

echo "[vLLM] Sunucu başlatılıyor..."
exec "$PYTHON_BIN" -m vllm.entrypoints.openai.api_server \
  --model           "$MODEL_DIR" \
  --quantization    "$QUANTIZATION" \
  --dtype           auto \
  --max-num-seqs    "$MAX_SEQS" \
  --max-model-len   "$MAX_MODEL_LEN" \
  --enable-auto-tool-choice \
  --tool-call-parser "$TOOL_CALL_PARSER" \
  --enforce-eager \
  --enable-prefix-caching \
  --disable-log-stats \
  --gpu-memory-utilization 0.90 \
  "${LOAD_FORMAT_ARGS[@]}" \
  --host            0.0.0.0 \
  --port            "$PORT" \
  --served-model-name "$MODEL"
  # --served-model-name "$MODEL" (ve basename degil): backend (LLM_MODEL/app.py)
  # chat-completion isteklerinde "model" alanina tam HF adini ("Qwen/...")
  # koyuyor. served-model-name basename'e kisaltilmis olunca vLLM "model
  # bulunamadi" (404) donuyordu — served ad istemcinin gonderdigi adla
  # birebir eslesmeli.
  # --enforce-eager: CUDA graph derlemesini atlar, soguk baslangicta ~30-60sn kazandirir
  # (pod her kapanip acildiginda model GPU'ya yeniden yuklenmek zorunda, bu kacinilmaz;
  #  ama derleme adimini atlayarak bu sureyi kisaltiyoruz)
