# Realtime Voice Companion

A push-to-talk web page that holds a spoken conversation with a local LLM
persona (a Fortnite Battle Royale character) and shows **where the time
goes** on every turn. Fully local — no API keys, no spend:

```
mic ─► push-to-talk ─► Whisper STT ─► Ollama LLM (streamed) ─► Piper TTS ─► speakers
                         └──── per-stage latency shown on screen ────┘
```

Built from `realtime-voice-companion-plan.md` (weekend cut: push-to-talk +
latency readout, no barge-in / hands-free VAD). Measured results and the
one deliberate optimization are in [`notes/latency-log.md`](notes/latency-log.md);
takeaways in [`notes/retro.md`](notes/retro.md).

## Quick start

Requirements: Linux, ~3 GiB RAM free, network access for the one-time
model downloads (~2.3 GB total), Chrome/Chromium. Tooling used:
`uv`, `ffmpeg`, `curl`, `zstd`, `tar` (all detected/installed by setup
notes below if present; Ollama is installed user-locally by the script).

```bash
./scripts/setup.sh setup        # venv, config.toml, Piper voice, Ollama + model,
                                # Whisper preload. Idempotent; safe to re-run.

./scripts/setup.sh ollama-start # LLM server (detached; pid/log in .run/)
./scripts/setup.sh server-start 8080   # app server (prompted for port in the menu)

# Then open http://127.0.0.1:8080 in Chrome and grant microphone access.
# Stop everything: ./scripts/setup.sh server-stop && ./scripts/setup.sh ollama-stop
```

Manual equivalent (if you prefer explicit terminals):

```bash
export OLLAMA_MODELS="$PWD/models/ollama"
ollama serve                           # terminal 1 (skip if already running)
PORT=8080 uv run python -m server.app  # terminal 2
```

Hold the button (or hold `Space`) to talk, release to send. The page header
shows per-stage readiness (`/api/health`); each turn adds a row to the
latency table, and **Copy latency JSON** exports the raw numbers.

`./scripts/setup.sh` in a terminal opens an interactive menu with the same
controls plus `status`. PIDs and logs live in `.run/` (gitignored).

Headless check without a browser/mic:

```bash
uv run python scripts/smoke.py   # synth prompt → transcript → streamed reply → WAV
```

## How it works

- **One local server process** (FastAPI/uvicorn, `127.0.0.1:8000`) serves
  `web/` and owns all models. Models load once at startup (Whisper+Piper in
  the app process; LLM in Ollama, 1 loaded model / 1 parallel sequence).
- **One WebSocket per turn** (`/api/turn`): the client sends the recorded
  `webm/opus` blob on button release; the server replies with typed events —
  `transcript`, `assistant_delta`, `audio_chunk` (one Piper WAV per
  sentence), `turn_done`, `error` — each carrying stage durations.
- **Sentence-pipelined TTS:** LLM tokens stream; a sentence splitter hands
  each finished sentence to Piper immediately, so first audio plays while
  later sentences are still being generated (~2 s saved vs batch).
- **State:** last 20 turns kept in server memory only. No database, no auth,
  nothing persists across restarts. (The generous limit is deliberate —
  trimming changes the prompt prefix and busts the LLM prompt cache; see
  `notes/latency-log.md`.)
- **Failures are visible:** mic denied, silent recording, Ollama down, and
  decode/STT/TTS errors each produce a distinct on-page message.

## Configuration

Settings live in `config.toml` at the repo root — copy `config.example.toml`
to get started (`./scripts/setup.sh` does this for you). It holds the active
persona profile (system prompt + Whisper vocabulary), LLM parameters,
Whisper model, and Piper voice. The file is loaded **once at server
startup**: restart the server to apply changes (conversation history is
in-memory, so it resets too — usually what a persona switch wants).
Precedence: built-in defaults < `config.toml` < environment variables.
`CONFIG_PATH` can point at an alternate file. A malformed file, wrong
types, or an unknown persona fail startup with a clear error.

Environment variables (override the file):

| Var | Default | Meaning |
|---|---|---|
| `LLM_MODEL` | `llama3.2:1b-instruct-q4_K_M` | Ollama model. Q4_K_M is deliberate: the plain `llama3.2:1b` tag is Q8_0 (1.45 GiB) and OOMs next to Whisper+Piper on 3.3 GiB RAM |
| `WHISPER_MODEL` | `base` | faster-whisper size (`tiny` faster, `small` slower/more accurate) |
| `LLM_NUM_CTX` / `LLM_NUM_PREDICT` | `2048` / `120` | Short spoken replies keep generation (and TTFA) fast |
| `PIPER_VOICE` | `models/piper/en_US-ryan-medium.onnx` | Swap the voice by file path |
| `OLLAMA_HOST` | `127.0.0.1:11434` | Ollama address |
| `OLLAMA_MODELS` | `$PWD/models/ollama` | Where Ollama stores models (server must share it) |
| `HOST` / `PORT` | `127.0.0.1` / `8000` | App server bind |

Models are downloaded to `models/` (gitignored): Piper voice ~61 MB,
Whisper `base` ~142 MB, Ollama model ~807 MB.

## Layout

```
server/   app.py (FastAPI + /api/turn WebSocket) · stt.py · llm.py · tts.py · persona.py
web/      index.html · app.js (MediaRecorder, playback queue, latency table) · styles.css
scripts/  setup.sh · smoke.py (headless end-to-end check)
notes/    latency-log.md (baseline + one-change, quoted numbers) · retro.md
```

## Numbers worth quoting

Warm, CPU-only, this machine (4 cores / 3.3 GiB): decode ~0.15 s,
STT ~1.3 s, LLM first token ~0.4 s, first audio ~4.1 s end-to-end after
button release (server-side proxy; see the log for definitions and the
before/after cache-fix table). Push-to-talk excludes hands-free
VAD/endpointing delay by design.

## Recording the demo

Run the app, open the page full-screen, grant mic permission, and record
~60 s of screen+mic while holding a few turns — the latency table updates
per turn. This step needs a real desktop browser and is intentionally not
scripted here.

## Troubleshooting

- **Page loads but turns fail** — check the header readiness line and
  `GET /api/health`. Most commonly Ollama isn't running or `OLLAMA_MODELS`
  points somewhere the model isn't.
- **Mic never prompts / permission denied** — must be a secure context:
  use `http://127.0.0.1:8000` (or `localhost`) in Chrome.
- **Process killed / OOM** — you have ~3.3 GiB. Keep the Q4_K_M default,
  Whisper at `base`, one Ollama model. `free -h` before blaming the code.
- **`import piper` deprecation warning** — harmless; the package renamed
  itself to `piper_tts`.
