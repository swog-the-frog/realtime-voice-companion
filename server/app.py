"""FastAPI app: static web UI + one WebSocket per spoken turn.

Protocol (client -> server): one binary message = the recorded turn.
Protocol (server -> client): JSON events
  transcript      {text, durations:{decode_ms, stt_ms}}
  assistant_delta {text}
  audio_chunk     {index, sentence, audio_b64}   (Piper WAV, per sentence)
  turn_done       {text, durations:{...}}
  error           {stage, message}
Durations are milliseconds relative to the server receiving the turn,
except llm_ttft_ms / llm_total_ms / tts_first_from_stt_ms which are
stage-relative (see notes/latency-log.md for definitions).
"""

from __future__ import annotations

import asyncio
import base64
import os
import sys
import time
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from server.config import ConfigError, get_config
from server.llm import OllamaClient, SentenceSplitter
from server.stt import WhisperSTT, decode_audio
from server.tts import PiperTTS

PROJECT_ROOT = Path(__file__).resolve().parent.parent
WEB_DIR = PROJECT_ROOT / "web"

try:
    CFG = get_config()
except ConfigError as exc:
    print(f"configuration error: {exc}", file=sys.stderr)
    raise SystemExit(2) from exc

stt = WhisperSTT(CFG)
tts = PiperTTS(CFG)
llm = OllamaClient(CFG)
history: list[dict] = []  # single-user, in-memory only


def _ms(seconds: float) -> int:
    return int(round(seconds * 1000))


@asynccontextmanager
async def lifespan(_app: FastAPI):
    # Load local models once at startup; failures surface in /api/health
    # instead of preventing the (error-reporting) server from starting.
    for name, loader in (("stt", stt.load), ("tts", tts.load)):
        try:
            await asyncio.to_thread(loader)
        except Exception:
            pass  # load_error already recorded on the component
    yield


app = FastAPI(title="Realtime Voice Companion", lifespan=lifespan)


@app.get("/api/health")
async def health():
    return {
        "stt": {
            "model": stt.model_name,
            "loaded": stt.loaded,
            "error": stt.load_error,
        },
        "tts": {
            "voice": str(tts.voice_path),
            "voice_present": tts.voice_present,
            "loaded": tts.loaded,
            "error": tts.load_error,
        },
        "llm": await llm.health(),
        "persona": {"active": CFG.persona_name, "history_limit": CFG.history_limit},
        "history_turns": len(history) // 2,
    }


@app.post("/api/reset")
async def reset():
    history.clear()
    return {"ok": True}


async def _send_error(ws: WebSocket, stage: str, message: str) -> None:
    try:
        await ws.send_json({"type": "error", "stage": stage, "message": message})
    except Exception:
        pass


@app.websocket("/api/turn")
async def turn(ws: WebSocket):
    await ws.accept()
    turn_start = time.monotonic()
    stage = "receive"
    try:
        audio_bytes = await ws.receive_bytes()
        if not audio_bytes:
            await _send_error(ws, stage, "No audio was received.")
            return

        stage = "decode"
        t0 = time.monotonic()
        pcm = await asyncio.to_thread(decode_audio, audio_bytes)
        decode_ms = _ms(time.monotonic() - t0)
        if len(pcm) < 1600:  # < 0.1 s of audio
            await _send_error(ws, "decode", "Recording was too short to hear.")
            return

        stage = "stt"
        t0 = time.monotonic()
        text = await asyncio.to_thread(
            stt.transcribe, pcm, CFG.whisper_prompt
        )
        stt_ms = _ms(time.monotonic() - t0)
        if not text:
            await _send_error(
                ws, "stt", "I couldn't hear any speech in that recording."
            )
            return
        await ws.send_json(
            {
                "type": "transcript",
                "text": text,
                "durations": {"decode_ms": decode_ms, "stt_ms": stt_ms},
            }
        )

        history.append({"role": "user", "content": text})
        messages = [{"role": "system", "content": CFG.system_prompt}] + history[
            -CFG.history_limit:
        ]

        stage = "llm"
        llm_start = time.monotonic()
        llm_ttft_ms = None
        splitter = SentenceSplitter()
        assistant_parts: list[str] = []
        sentence_index = 0
        tts_first_ms: int | None = None

        async def speak(sentence: str) -> None:
            nonlocal sentence_index, tts_first_ms
            stage_t0 = time.monotonic()
            wav = await asyncio.to_thread(tts.synthesize, sentence)
            if tts_first_ms is None:
                # ms from LLM start until the first synthesized sentence is sent
                tts_first_ms = _ms(time.monotonic() - llm_start)
            await ws.send_json(
                {
                    "type": "audio_chunk",
                    "index": sentence_index,
                    "sentence": sentence,
                    "audio_b64": base64.b64encode(wav).decode(),
                    "synth_ms": _ms(time.monotonic() - stage_t0),
                }
            )
            sentence_index += 1

        async for chunk in llm.stream_chat(messages):
            if llm_ttft_ms is None:
                llm_ttft_ms = _ms(time.monotonic() - llm_start)
            assistant_parts.append(chunk)
            await ws.send_json({"type": "assistant_delta", "text": chunk})
            for sentence in splitter.feed(chunk):
                stage = "tts"
                await speak(sentence)
        llm_total_ms = _ms(time.monotonic() - llm_start)

        tail = splitter.flush()
        if tail:
            assistant_parts.append(tail)
            await speak(tail)

        assistant_text = "".join(assistant_parts).strip()
        if assistant_text:
            history.append({"role": "assistant", "content": assistant_text})
            del history[:-CFG.history_limit]

        await ws.send_json(
            {
                "type": "turn_done",
                "text": assistant_text,
                "durations": {
                    "decode_ms": decode_ms,
                    "stt_ms": stt_ms,
                    "llm_ttft_ms": llm_ttft_ms or 0,
                    "llm_total_ms": llm_total_ms,
                    "tts_first_ms": tts_first_ms or 0,
                    "server_total_ms": _ms(time.monotonic() - turn_start),
                },
            }
        )
    except WebSocketDisconnect:
        return
    except Exception as exc:
        hint = {
            "llm": f"Ollama LLM failed ({llm.base_url}, model {llm.model}). "
            "Is `ollama serve` running and the model pulled?",
            "tts": "Piper TTS failed. Is the voice downloaded (./scripts/setup.sh)?",
            "stt": "Speech-to-text failed (Whisper).",
            "decode": "Could not decode the recorded audio.",
        }.get(stage, "Turn failed.")
        await _send_error(ws, stage, f"{hint} [{type(exc).__name__}: {exc}]")
    finally:
        try:
            await ws.close()
        except Exception:
            pass


# Registered last: API routes above win over the static mount.
app.mount("/", StaticFiles(directory=str(WEB_DIR), html=True), name="web")


def main() -> None:
    import uvicorn

    host = os.environ.get("HOST", "127.0.0.1")
    port = int(os.environ.get("PORT", "8000"))
    uvicorn.run(app, host=host, port=port)


if __name__ == "__main__":
    main()
