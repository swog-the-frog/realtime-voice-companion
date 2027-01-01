#!/usr/bin/env bash
# Setup + service control for the realtime voice companion.
#
#   ./scripts/setup.sh              interactive menu (TTY) / full setup (non-TTY)
#   ./scripts/setup.sh setup        full setup: venv, config, voices, models
#   ./scripts/setup.sh ollama-start | ollama-stop | status
#   ./scripts/setup.sh server-start [port]   (prompts for port if omitted)
#   ./scripts/setup.sh server-stop
#
# PID files and logs live in .run/ (gitignored). Model/voice selection comes
# from config.toml; environment variables override (see server/config.py).
# Requires: uv, ffmpeg, curl, zstd, tar.
set -euo pipefail
cd "$(dirname "$0")/.."

export OLLAMA_MODELS="${OLLAMA_MODELS:-$PWD/models/ollama}"
export OLLAMA_HOST="${OLLAMA_HOST:-127.0.0.1:11434}"
RUN_DIR=".run"
OLLAMA_PIDFILE="$RUN_DIR/ollama.pid"
SERVER_PIDFILE="$RUN_DIR/server.pid"
SERVER_PORTFILE="$RUN_DIR/server.port"
OLLAMA_LOG="$RUN_DIR/ollama.log"
SERVER_LOG="$RUN_DIR/server.log"
DEFAULT_SERVER_PORT=8080

usage() {
  cat <<'EOF'
Usage: scripts/setup.sh [command]

  (no command)        Interactive menu in a terminal; full setup otherwise
  setup               Full setup: Python venv/deps, config.toml, Piper voice,
                      Ollama + configured model pull, Whisper preload
  ollama-start        Start Ollama server (detached, pid in .run/)
  ollama-stop         Stop the Ollama server started by this script
  server-start [PORT] Start app server on PORT (default: prompt, else 8080)
  server-stop         Stop the app server started by this script
  status              Show ollama/server running state
  -h, --help          This help
EOF
}

ensure_run_dir() { mkdir -p "$RUN_DIR"; }

pid_alive() { [ -n "${1:-}" ] && kill -0 "$1" 2>/dev/null; }

read_pidfile() { [ -f "$1" ] && cat "$1" 2>/dev/null || true; }

pid_on_port() { # $1 = port; prints pid or nothing. Always returns 0:
  # callers use it in assignments, where grep's exit 1 (no match) would
  # otherwise trip set -e/pipefail.
  if command -v ss >/dev/null 2>&1; then
    { ss -ltnp 2>/dev/null | grep ":$1 " | sed -n 's/.*pid=\([0-9]*\).*/\1/p' | head -1; } || true
  fi
  return 0
}

ollama_reachable() { curl -fsS -m 2 "http://$OLLAMA_HOST/api/version" >/dev/null 2>&1; }

server_health_url() { echo "http://127.0.0.1:$1/api/health"; }

find_ollama_bin() {
  if command -v ollama >/dev/null 2>&1; then
    command -v ollama
  elif [ -x "$HOME/.local/opt/ollama/bin/ollama" ]; then
    echo "$HOME/.local/opt/ollama/bin/ollama"
  else
    return 1
  fi
}

kill_pid_wait() { # $1 = pid
  local pid="$1" tries=0
  kill "$pid" 2>/dev/null || true
  while pid_alive "$pid" && [ "$tries" -lt 5 ]; do
    sleep 1; tries=$((tries + 1))
  done
  if pid_alive "$pid"; then
    echo "    force killing pid $pid"
    kill -9 "$pid" 2>/dev/null || true
    sleep 1
  fi
}

# ---------------------------------------------------------------------------
# Ollama control
# ---------------------------------------------------------------------------

start_ollama() {
  ensure_run_dir
  if ollama_reachable; then
    local existing
    existing="$(read_pidfile "$OLLAMA_PIDFILE")"
    if pid_alive "$existing"; then
      echo "ollama already running (pid $existing)"
    else
      echo "ollama already running on $OLLAMA_HOST (not started by this script)"
    fi
    return 0
  fi
  local bin
  if ! bin="$(find_ollama_bin)"; then
    echo "ollama binary not found - run './scripts/setup.sh setup' first" >&2
    return 1
  fi
  echo "starting ollama ($bin) - models in $OLLAMA_MODELS"
  nohup env OLLAMA_MODELS="$OLLAMA_MODELS" OLLAMA_HOST="$OLLAMA_HOST" \
    OLLAMA_MAX_LOADED_MODELS=1 OLLAMA_NUM_PARALLEL=1 \
    "$bin" serve >>"$OLLAMA_LOG" 2>&1 &
  echo $! >"$OLLAMA_PIDFILE"
  local tries=0
  while [ "$tries" -lt 30 ]; do
    if ollama_reachable; then
      echo "ollama running (pid $(cat "$OLLAMA_PIDFILE"), log: $OLLAMA_LOG)"
      return 0
    fi
    if ! pid_alive "$(cat "$OLLAMA_PIDFILE")"; then
      echo "ollama died during startup; last log lines:" >&2
      tail -5 "$OLLAMA_LOG" >&2 || true
      return 1
    fi
    sleep 1; tries=$((tries + 1))
  done
  echo "ollama did not become ready within 30s; see $OLLAMA_LOG" >&2
  return 1
}

stop_ollama() {
  local pid port_pid
  pid="$(read_pidfile "$OLLAMA_PIDFILE")"
  if pid_alive "$pid"; then
    echo "stopping ollama (pid $pid)"
    kill_pid_wait "$pid"
  else
    port_pid="$(pid_on_port 11434)"
    if [ -n "$port_pid" ]; then
      echo "stopping ollama on port 11434 (pid $port_pid, no pidfile)"
      kill_pid_wait "$port_pid"
    else
      echo "ollama is not running"
    fi
  fi
  rm -f "$OLLAMA_PIDFILE"
}

# ---------------------------------------------------------------------------
# App server control
# ---------------------------------------------------------------------------

start_server() {
  ensure_run_dir
  local pid port tries
  pid="$(read_pidfile "$SERVER_PIDFILE")"
  if pid_alive "$pid"; then
    echo "server already running (pid $pid, port $(cat "$SERVER_PORTFILE" 2>/dev/null || echo '?'))"
    return 0
  fi
  rm -f "$SERVER_PIDFILE" "$SERVER_PORTFILE"

  port="${1:-}"
  if [ -z "$port" ]; then
    read -rp "Port [$DEFAULT_SERVER_PORT]: " port || true
    port="${port:-$DEFAULT_SERVER_PORT}"
  fi
  case "$port" in
    ''|*[!0-9]*)
      echo "invalid port: $port" >&2; return 1 ;;
  esac
  if [ "$port" -lt 1 ] || [ "$port" -gt 65535 ]; then
    echo "port out of range (1-65535): $port" >&2; return 1
  fi
  if [ -n "$(pid_on_port "$port")" ]; then
    echo "port $port is already in use (pid $(pid_on_port "$port"))" >&2
    return 1
  fi

  local -a py_cmd
  if [ -x .venv/bin/python ]; then
    py_cmd=(.venv/bin/python)
  elif command -v uv >/dev/null 2>&1; then
    echo "warning: .venv not found, using 'uv run' (pidfile tracks the launcher)"
    py_cmd=(uv run python)
  else
    echo "no Python env found - run './scripts/setup.sh setup' first" >&2
    return 1
  fi

  echo "starting server on http://127.0.0.1:$port (log: $SERVER_LOG)"
  nohup env PORT="$port" "${py_cmd[@]}" -m server.app >>"$SERVER_LOG" 2>&1 &
  echo $! >"$SERVER_PIDFILE"
  echo "$port" >"$SERVER_PORTFILE"

  tries=0
  while [ "$tries" -lt 90 ]; do
    if curl -fsS -m 2 "$(server_health_url "$port")" >/dev/null 2>&1; then
      echo "server running (pid $(cat "$SERVER_PIDFILE"), http://127.0.0.1:$port)"
      return 0
    fi
    if ! pid_alive "$(cat "$SERVER_PIDFILE")"; then
      echo "server died during startup; last log lines:" >&2
      tail -8 "$SERVER_LOG" >&2 || true
      rm -f "$SERVER_PIDFILE" "$SERVER_PORTFILE"
      return 1
    fi
    sleep 1; tries=$((tries + 1))
  done
  echo "server did not become ready within 90s; see $SERVER_LOG" >&2
  return 1
}

stop_server() {
  local pid port port_pid
  pid="$(read_pidfile "$SERVER_PIDFILE")"
  port="$(cat "$SERVER_PORTFILE" 2>/dev/null || true)"
  if pid_alive "$pid"; then
    echo "stopping server (pid $pid${port:+, port $port})"
    kill_pid_wait "$pid"
  else
    port_pid="$(pid_on_port "${port:-$DEFAULT_SERVER_PORT}")"
    if [ -n "$port_pid" ]; then
      echo "stopping process on port ${port:-$DEFAULT_SERVER_PORT} (pid $port_pid, no pidfile)"
      kill_pid_wait "$port_pid"
    else
      echo "server is not running"
    fi
  fi
  rm -f "$SERVER_PIDFILE" "$SERVER_PORTFILE"
}

# ---------------------------------------------------------------------------
# Status
# ---------------------------------------------------------------------------

show_status() {
  local pid port
  pid="$(read_pidfile "$OLLAMA_PIDFILE")"
  if ollama_reachable; then
    echo "ollama: running on $OLLAMA_HOST${pid:+ (pid $pid)}"
  else
    echo "ollama: stopped"
  fi
  pid="$(read_pidfile "$SERVER_PIDFILE")"
  port="$(cat "$SERVER_PORTFILE" 2>/dev/null || true)"
  if pid_alive "$pid" && [ -n "$port" ] \
     && curl -fsS -m 2 "$(server_health_url "$port")" >/dev/null 2>&1; then
    local persona
    persona="$(curl -fsS -m 2 "$(server_health_url "$port")" 2>/dev/null \
      | python3 -c 'import json,sys; print(json.load(sys.stdin).get("persona",{}).get("active","?"))' 2>/dev/null || echo '?')"
    echo "server: running at http://127.0.0.1:$port (pid $pid, persona: $persona)"
  elif pid_alive "$pid"; then
    echo "server: process $pid alive but not answering on port ${port:-?} yet"
  else
    echo "server: stopped"
  fi
}

# ---------------------------------------------------------------------------
# Full setup (the original flow)
# ---------------------------------------------------------------------------

run_setup() {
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
  local LLM_MODEL WHISPER_MODEL PIPER_VOICE_FILE
  LLM_MODEL="$(uv run python -c 'from server.config import get_config; print(get_config().llm_model)')"
  WHISPER_MODEL="$(uv run python -c 'from server.config import get_config; print(get_config().whisper_model)')"
  PIPER_VOICE_FILE="$(uv run python -c 'from server.config import get_config; print(get_config().piper_voice)')"
  echo "    llm=$LLM_MODEL whisper=$WHISPER_MODEL"
  echo "    piper=$PIPER_VOICE_FILE"

  echo "==> Piper voice ($PIPER_VOICE_FILE)"
  local VOICE_NAME VOICE_DIR
  VOICE_NAME="$(basename "$PIPER_VOICE_FILE")"
  VOICE_DIR="$(dirname "$PIPER_VOICE_FILE")"
  mkdir -p "$VOICE_DIR"
  if [ ! -s "$PIPER_VOICE_FILE" ] || [ ! -s "$PIPER_VOICE_FILE.json" ]; then
    # piper-voices layout: <lang>/<locale>/<speaker>/<quality>/<voice>.onnx,
    # derived from names like en_US-ryan-medium.onnx.
    local STEM LOCALE REST SPEAKER QUALITY LANG VOICE_URL f suffix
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
  local OLLAMA_BIN
  if OLLAMA_BIN="$(find_ollama_bin)"; then
    :
  else
    mkdir -p "$HOME/.local/opt/ollama"
    echo "    downloading ollama-linux-amd64.tar.zst (~1.6 GB) ..."
    curl -fsSL https://ollama.com/download/ollama-linux-amd64.tar.zst \
      | zstd -d -q | tar -xf - -C "$HOME/.local/opt/ollama"
    OLLAMA_BIN="$HOME/.local/opt/ollama/bin/ollama"
  fi
  echo "    using $OLLAMA_BIN ($("$OLLAMA_BIN" --version 2>/dev/null | head -1))"

  echo "==> Ollama server + model $LLM_MODEL"
  mkdir -p "$OLLAMA_MODELS"
  start_ollama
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
  ./scripts/setup.sh ollama-start         # LLM server
  ./scripts/setup.sh server-start 8080    # app server (custom port ok)
  ./scripts/setup.sh status
Or simply ./scripts/setup.sh for the interactive menu.
Smoke check:  uv run python scripts/smoke.py
EOF
}

# ---------------------------------------------------------------------------
# Interactive menu
# ---------------------------------------------------------------------------

interactive_menu() {
  local choice
  while true; do
    echo
    echo "Realtime Voice Companion - setup & services"
    show_status
    echo "  1) Full setup"
    echo "  2) Start Ollama"
    echo "  3) Stop Ollama"
    echo "  4) Start server (custom port)"
    echo "  5) Stop server"
    echo "  6) Status"
    echo "  q) Quit"
    read -rp "> " choice || { echo; break; }
    case "$choice" in
      1) run_setup || echo "setup failed (see above)" ;;
      2) start_ollama || echo "failed to start ollama (see above)" ;;
      3) stop_ollama || true ;;
      4) start_server || echo "failed to start server (see above)" ;;
      5) stop_server || true ;;
      6) show_status ;;
      q|Q) break ;;
      "") : ;;
      *) echo "unknown choice: $choice" ;;
    esac
  done
}

# ---------------------------------------------------------------------------
# Dispatch
# ---------------------------------------------------------------------------

case "${1:-}" in
  setup)        run_setup ;;
  ollama-start) start_ollama ;;
  ollama-stop)  stop_ollama ;;
  server-start) start_server "${2:-}" ;;
  server-stop)  stop_server ;;
  status)       show_status ;;
  -h|--help|help) usage ;;
  "")
    if [ -t 0 ]; then
      interactive_menu
    else
      echo "non-interactive stdin: running full setup (see './scripts/setup.sh --help')"
      run_setup
    fi
    ;;
  *)
    echo "unknown command: $1" >&2
    usage >&2
    exit 2
    ;;
esac
