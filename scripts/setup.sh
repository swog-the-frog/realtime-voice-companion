#!/usr/bin/env bash
# Idempotent setup: Python 3.12 venv + deps, Piper voice, Ollama + model,
# Whisper preload. Model/voice selection comes from config.toml (env vars
# override, via server/config.py). Safe to re-run.
# Requires: uv, ffmpeg, curl, zstd, tar.
set -euo pipefail
cd "$(dirname "$0")/.."

export OLLAMA_MODELS="${OLLAMA_MODELS:-$PWD/models/ollama}"
export OLLAMA_HOST="${OLLAMA_HOST:-127.0.0.1:11434}"

echo "==> Python deps (uv, pinned by .python-version)"
uv sync

echo "==> Config file"
if [ ! -f config.toml ]; then
  cp config.example.toml config.toml
  echo "    created config.toml from config.example.toml (edit to taste)"
else
  echo "    config.toml already present, keeping it"
fi

echo "==> Effective configuration (config.toml; env vars override)"
LLM_MODEL="$(uv run python -c 'from server.config import get_config; print(get_config().llm_model)')"
WHISPER_MODEL="$(uv run python -c 'from server.config import get_config; print(get_config().whisper_model)')"
PIPER_VOICE_FILE="$(uv run python -c 'from server.config import get_config; print(get_config().piper_voice)')"
echo "    llm=$LLM_MODEL whisper=$WHISPER_MODEL"
echo "    piper=$PIPER_VOICE_FILE"

echo "==> Piper voice ($PIPER_VOICE_FILE)"
VOICE_NAME="$(basename "$PIPER_VOICE_FILE")"
VOICE_DIR="$(dirname "$PIPER_VOICE_FILE")"
mkdir -p "$VOICE_DIR"
if [ ! -s "$PIPER_VOICE_FILE" ] || [ ! -s "$PIPER_VOICE_FILE.json" ]; then
  # piper-voices layout: <lang>/<locale>/<speaker>/<quality>/<voice>.onnx,
  # derived from names like en_US-ryan-medium.onnx.
  STEM="${VOICE_NAME%.onnx}"
  LOCALE="${STEM%%-*}"
  REST="${STEM#*-}"
  SPEAKER="${REST%-*}"
  QUALITY="${REST##*-}"
  LANG="${LOCALE%%_*}"
  VOICE_URL="https://huggingface.co/rhasspy/piper-voices/resolve/main/$LANG/$LOCALE/$SPEAKER/$QUALITY"
  for suffix in "" ".json"; do
    f="$VOICE_NAME$suffix"
    if [ ! -s "$VOICE_DIR/$f" ]; then
      echo "    downloading $f from $VOICE_URL/$f"
      curl -fsSL -o "$VOICE_DIR/$f" "$VOICE_URL/$f" \
        || echo "    WARNING: download failed; place $f in $VOICE_DIR/ manually"
    fi
  done
fi

echo "==> Ollama binary (user-local; no sudo needed)"
OLLAMA_BIN=""
if command -v ollama >/dev/null 2>&1; then
  OLLAMA_BIN="$(command -v ollama)"
elif [ -x "$HOME/.local/opt/ollama/bin/ollama" ]; then
  OLLAMA_BIN="$HOME/.local/opt/ollama/bin/ollama"
else
  mkdir -p "$HOME/.local/opt/ollama"
  echo "    downloading ollama-linux-amd64.tar.zst (~1.6 GB) …"
  curl -fsSL https://ollama.com/download/ollama-linux-amd64.tar.zst \
    | zstd -d -q | tar -xf - -C "$HOME/.local/opt/ollama"
  OLLAMA_BIN="$HOME/.local/opt/ollama/bin/ollama"
fi
echo "    using $OLLAMA_BIN ($("$OLLAMA_BIN" --version 2>/dev/null | head -1))"

echo "==> Ollama server + model $LLM_MODEL"
mkdir -p "$OLLAMA_MODELS"
if ! curl -fsS -m 3 "http://$OLLAMA_HOST/api/version" >/dev/null 2>&1; then
  echo "    starting ollama serve (detached, log: models/ollama-serve.log)"
  nohup env OLLAMA_MODELS="$OLLAMA_MODELS" OLLAMA_HOST="$OLLAMA_HOST" \
    OLLAMA_MAX_LOADED_MODELS=1 OLLAMA_NUM_PARALLEL=1 \
    "$OLLAMA_BIN" serve > models/ollama-serve.log 2>&1 &
  for _ in $(seq 1 30); do
    curl -fsS -m 2 "http://$OLLAMA_HOST/api/version" >/dev/null 2>&1 && break
    sleep 1
  done
fi
"$OLLAMA_BIN" pull "$LLM_MODEL" >/dev/null
echo "    model ready: $("$OLLAMA_BIN" list | tail -n +2 | awk '{print $1, $3}')"

echo "==> Whisper preload ($WHISPER_MODEL, int8)"
uv run python - <<'PY'
from server.stt import WhisperSTT
s = WhisperSTT(); s.load()
print(f"    whisper {s.model_name} ready")
PY

cat <<EOF

Done. Run:
  # terminals running the app must share this models dir:
  export OLLAMA_MODELS="$OLLAMA_MODELS"
  # 1) Ollama (skip if already running):
  $OLLAMA_BIN serve
  # 2) App server:
  uv run python -m server.app
  # 3) Open http://127.0.0.1:8000 in Chrome and grant microphone access.
  # Smoke check (no browser):  uv run python scripts/smoke.py
EOF
