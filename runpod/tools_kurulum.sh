#!/usr/bin/env bash
# =============================================================================
# tools_kurulum.sh — Mert Swarm geliştirme araçları kurulumu (idempotent)
#
# Kalıcı volume (`esp5gmxb9r`, /workspace) altındaki /workspace/tools/ dizinine
# kurar: pod silinip yeniden açılsa bile (aynı volume ile) araçlar kalır ve
# ikinci çalıştırmada zaten-kurulu kontrolleriyle atlanır.
#
# Kurulan araçlar: git, gh CLI, ripgrep, jq, curl, sqlite3, ffmpeg,
# gcc/g++/cmake (build-essential), uv (+ pytest/ruff/mypy), Node.js
# (+ npm/pnpm/TypeScript/Vite/React/Next.js scaffold'ları). Go/Rust
# opsiyoneldir: INSTALL_GO=1 / INSTALL_RUST=1 ortam değişkenleriyle açılır.
#
# Paralel tetiklenirse (ör. 4 kodcu aynı anda baslat.sh çalıştırırsa) apt/npm
# kurulumlarının birbirini bozmaması için flock ile tekilleştirilir.
#
# Kullanım: bash runpod/tools_kurulum.sh
# =============================================================================
set -uo pipefail

TOOLS_DIR="/workspace/tools"
MARKER_DIR="$TOOLS_DIR/.kurulu"
LOCK_FILE="/workspace/tools_kurulum.lock"

mkdir -p "$TOOLS_DIR" "$MARKER_DIR"

exec 200>"$LOCK_FILE"
echo "[tools_kurulum] Kilit bekleniyor (paralel çağrılara karşı)..."
if ! flock -w 600 200; then
  echo "[tools_kurulum] Kilit 600s içinde alınamadı, çıkılıyor."
  exit 1
fi
echo "[tools_kurulum] Kilit alındı, kurulum başlıyor."

already() { [ -f "$MARKER_DIR/$1" ]; }
mark() { touch "$MARKER_DIR/$1"; }
apt_installed() { dpkg -s "$1" &>/dev/null; }

# --- 1. apt tabanlı temel araçlar -------------------------------------------
BASE_PKGS=(git curl jq ripgrep sqlite3 ffmpeg build-essential cmake)
MISSING=()
for p in "${BASE_PKGS[@]}"; do
  apt_installed "$p" || MISSING+=("$p")
done
if [ "${#MISSING[@]}" -gt 0 ]; then
  echo "[tools_kurulum] apt paketleri kuruluyor: ${MISSING[*]}"
  apt-get update -qq
  apt-get install -y -qq "${MISSING[@]}"
else
  echo "[tools_kurulum] apt temel paketleri zaten kurulu, atlanıyor."
fi

# --- 2. GitHub CLI (gh) ------------------------------------------------------
if command -v gh &>/dev/null; then
  echo "[tools_kurulum] gh CLI zaten kurulu ($(gh --version | head -1))."
else
  echo "[tools_kurulum] gh CLI kuruluyor..."
  mkdir -p /usr/share/keyrings
  curl -fsSL https://cli.github.com/packages/githubcli-archive-keyring.gpg \
    -o /usr/share/keyrings/githubcli-archive-keyring.gpg
  chmod go+r /usr/share/keyrings/githubcli-archive-keyring.gpg
  echo "deb [arch=$(dpkg --print-architecture) signed-by=/usr/share/keyrings/githubcli-archive-keyring.gpg] https://cli.github.com/packages stable main" \
    > /etc/apt/sources.list.d/github-cli.list
  apt-get update -qq
  apt-get install -y -qq gh
fi

# --- 3. uv + pytest/ruff/mypy (Python) ---------------------------------------
UV_INSTALL_DIR="$TOOLS_DIR/uv"
mkdir -p "$UV_INSTALL_DIR"
export PATH="$UV_INSTALL_DIR:$PATH"
if command -v uv &>/dev/null; then
  echo "[tools_kurulum] uv zaten kurulu ($(uv --version))."
else
  echo "[tools_kurulum] uv kuruluyor..."
  curl -LsSf https://astral.sh/uv/install.sh | env UV_INSTALL_DIR="$UV_INSTALL_DIR" UV_NO_MODIFY_PATH=1 sh
fi
export PATH="$HOME/.local/bin:$PATH"

if already python-tools; then
  echo "[tools_kurulum] pytest/ruff/mypy zaten kurulu, atlanıyor."
else
  echo "[tools_kurulum] pytest/ruff/mypy kuruluyor (uv tool)..."
  uv tool install pytest >/dev/null 2>&1 || echo "[UYARI] pytest kurulamadı."
  uv tool install ruff >/dev/null 2>&1 || echo "[UYARI] ruff kurulamadı."
  uv tool install mypy >/dev/null 2>&1 || echo "[UYARI] mypy kurulamadı."
  mark python-tools
fi

# --- 4. Node.js + npm/pnpm + TypeScript/Vite/React/Next.js scaffold'ları ----
if command -v node &>/dev/null; then
  echo "[tools_kurulum] Node.js zaten kurulu ($(node --version))."
else
  echo "[tools_kurulum] Node.js 20 kuruluyor..."
  curl -fsSL https://deb.nodesource.com/setup_20.x | bash - &>/dev/null
  apt-get install -y -qq nodejs
fi

if already node-globals; then
  echo "[tools_kurulum] npm global paketleri zaten kurulu, atlanıyor."
else
  echo "[tools_kurulum] pnpm/typescript/vite/create-next-app kuruluyor..."
  npm install -g --silent pnpm typescript vite create-vite create-next-app \
    || echo "[UYARI] bazı npm global paketleri kurulamadı."
  mark node-globals
fi

# --- 5. Opsiyonel: Go / Rust --------------------------------------------------
if [ "${INSTALL_GO:-0}" = "1" ] && ! command -v go &>/dev/null; then
  echo "[tools_kurulum] Go kuruluyor..."
  GO_VERSION="1.22.5"
  curl -fsSL "https://go.dev/dl/go${GO_VERSION}.linux-amd64.tar.gz" -o /tmp/go.tar.gz \
    && tar -C "$TOOLS_DIR" -xzf /tmp/go.tar.gz \
    && rm -f /tmp/go.tar.gz
  export PATH="$TOOLS_DIR/go/bin:$PATH"
fi

if [ "${INSTALL_RUST:-0}" = "1" ] && ! command -v cargo &>/dev/null; then
  echo "[tools_kurulum] Rust kuruluyor..."
  export RUSTUP_HOME="$TOOLS_DIR/rustup"
  export CARGO_HOME="$TOOLS_DIR/cargo"
  curl -fsSL https://sh.rustup.rs | sh -s -- -y --no-modify-path --default-toolchain stable &>/dev/null
  export PATH="$CARGO_HOME/bin:$PATH"
fi

flock -u 200
echo "[tools_kurulum] ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
echo "[tools_kurulum] ✓ Kurulum tamamlandı (/workspace/tools altında kalıcı)."
echo "[tools_kurulum] PATH'e eklenmesi gerekenler:"
echo "[tools_kurulum]   export PATH=\"$UV_INSTALL_DIR:\$HOME/.local/bin:\$PATH\""
