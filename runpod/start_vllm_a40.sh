#!/usr/bin/env bash
# =============================================================================
# start_vllm_a40.sh — A40 48GB için vLLM sunucusu
# Model: Qwen/Qwen2.5-Coder-32B-Instruct-AWQ (~20GB VRAM, varsayılan — değiştirilmedi)
# İsteğe bağlı 2. model: DeepSeek-R1-Distill-Qwen-32B-AWQ
#
# Model seçimi zaten LLM_MODEL env değişkeniyle yapılır (varsayılan değişmedi):
#   LLM_MODEL="Qwen/Qwen3-32B-AWQ" bash start_vllm_a40.sh
# backend/api/app.py da aynı LLM_MODEL'i okur — ikisi birlikte değiştirilmeli.
# Qwen3-32B-AWQ, native tool-calling'i (hermes parser ile) Qwen2.5-Coder'dan
# daha güvenilir desteklediği bilinen bir alternatiftir (bkz. Araştırmacı
# bulgusu: Qwen2.5-Coder fine-tune çıktısı hermes'in beklediği <tool_call>
# etiketiyle değil <tools> etiketiyle eşleşiyor — engine.py'deki fallback
# content-parser + few-shot system prompt eki bunu telafi ediyor, PR aynı).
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

MODEL="${LLM_MODEL:-Qwen/Qwen2.5-Coder-32B-Instruct-AWQ}"
MODEL_DIR="/workspace/llm/$(basename $MODEL)"
PORT=8000
MAX_SEQS=16

echo "[vLLM] Model: $MODEL"
echo "[vLLM] Port:  $PORT"
echo "[vLLM] Max parallel sequences: $MAX_SEQS"

# Model indir (yoksa). Zaten diskteyse (config.json var) hiçbir HF ağ
# çağrısı yapılmaz — HF_HUB_OFFLINE/TRANSFORMERS_OFFLINE bunu ayrıca
# garanti eder (bazı kütüphaneler config.json varken bile revizyon/etag
# kontrolü için küçük bir HTTP isteği atabiliyor; offline bayrakları bunu
# tamamen keser, soğuk başlangıçta gereksiz bekleme kalmaz).
if [ ! -f "$MODEL_DIR/config.json" ]; then
  echo "[vLLM] Model indiriliyor → $MODEL_DIR"
  mkdir -p "$MODEL_DIR"
  pip install -q "huggingface_hub[cli]"
  huggingface-cli download "$MODEL" --local-dir "$MODEL_DIR"
fi
export HF_HUB_OFFLINE=1
export TRANSFORMERS_OFFLINE=1

# vLLM kur (yoksa)
if ! python3 -c "import vllm" 2>/dev/null; then
  echo "[vLLM] vLLM kuruluyor..."
  pip install -q vllm
fi

# Ağırlık yükleme hızı: fastsafetensors kuruluysa (ve vLLM bu load-format'ı
# destekliyorsa) paralel/mmap tabanlı yükleme kullan — model hassasiyeti/
# ağırlıkları DEĞİŞMEZ, sadece diskten GPU'ya kopyalama şekli değişir.
# Kurulu değilse ya da vLLM sürümü desteklemiyorsa sessizce varsayılana
# (safetensors, tek iş parçacıklı) düş — asla başlatmayı engellemez.
LOAD_FORMAT_ARGS=()
if python3 -c "import fastsafetensors" 2>/dev/null \
   && python3 -c "
import sys
from vllm.config import LoadFormat
sys.exit(0 if 'fastsafetensors' in [f.value for f in LoadFormat] else 1)
" 2>/dev/null; then
  echo "[vLLM] fastsafetensors bulundu, hızlı ağırlık yükleme etkin."
  LOAD_FORMAT_ARGS=(--load-format fastsafetensors)
else
  echo "[vLLM] fastsafetensors yok/desteklenmiyor, varsayılan safetensors yükleme kullanılacak."
fi

echo "[vLLM] Sunucu başlatılıyor..."
exec python3 -m vllm.entrypoints.openai.api_server \
  --model           "$MODEL_DIR" \
  --quantization    awq_marlin \
  --dtype           auto \
  --max-num-seqs    "$MAX_SEQS" \
  --max-model-len   32768 \
  --enable-auto-tool-choice \
  --tool-call-parser hermes \
  --enforce-eager \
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
