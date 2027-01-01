#!/usr/bin/env bash
# Idempotent setup: Python 3.12 venv + deps, Piper voice, Ollama + model,
# Whisper preload. Safe to re-run. Requires: uv, ffmpeg, curl, zstd, tar.
set -euo pipefail
cd "$(dirname "$0")/.."

LLM_MODEL="${LLM_MODEL:-llama3.2:1b-instruct-q4_K_M}"
PIPER_VOICE_URL="https://huggingface.co/rhasspy/piper-voices/resolve/main/en/en_US/ryan/medium"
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

echo "==> Piper voice (en_US-ryan-medium, ~61 MB)"
mkdir -p models/piper
for f in en_US-ryan-medium.onnx en_US-ryan-medium.onnx.json; do
  if [ ! -s "models/piper/$f" ]; then
    curl -fsSL -o "models/piper/$f" "$PIPER_VOICE_URL/$f"
  fi
done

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

echo "==> Whisper preload (${WHISPER_MODEL:-base}, int8)"
WHISPER_MODEL="${WHISPER_MODEL:-base}" uv run python - <<'PY'
import os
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
