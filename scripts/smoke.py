"""Headless pipeline check (no browser, no mic):

  text prompt --Piper--> wav --ffmpeg/Whisper--> transcript
              --Ollama (streamed)--> reply --Piper--> wav

Uses a synthesized voice as the "user" so the check is repeatable.
Run:  uv run python scripts/smoke.py [--user-text "..."] [--wav file.wav]
If --wav is given it is transcribed instead of synthesizing the prompt.
Prints per-stage timings (the numbers that belong in notes/latency-log.md).
"""

from __future__ import annotations

import argparse
import asyncio
import resource
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from server.config import get_config
from server.llm import OllamaClient, SentenceSplitter
from server.stt import WhisperSTT, decode_audio
from server.tts import PiperTTS


def rss_mib() -> float:
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024


async def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument(
        "--user-text",
        default="Hey! I just landed at Tilted Towers. Where should I loot first?",
    )
    ap.add_argument("--wav", default=None, help="transcribe this file instead of synthesizing")
    args = ap.parse_args()

    cfg = get_config()
    print(f"[config] persona={cfg.persona_name} llm={cfg.llm_model} "
          f"whisper={cfg.whisper_model} voice={Path(cfg.piper_voice).name}", flush=True)

    tts = PiperTTS(cfg)
    stt = WhisperSTT(cfg)
    llm = OllamaClient(cfg)

    print(f"[tts] loading voice {tts.voice_path.name} …", flush=True)
    t0 = time.monotonic(); tts.load()
    print(f"[tts] load {time.monotonic()-t0:.2f}s  RSS {rss_mib():.0f}MiB", flush=True)

    if args.wav:
        user_wav = Path(args.wav).read_bytes()
        print(f"[input] {args.wav} ({len(user_wav)} bytes)", flush=True)
    else:
        t0 = time.monotonic()
        user_wav = tts.synthesize(args.user_text)
        print(f"[tts] synthesized user prompt in {time.monotonic()-t0:.2f}s ({len(user_wav)} bytes)", flush=True)

    print(f"[stt] loading {stt.model_name} (int8) …", flush=True)
    t0 = time.monotonic(); stt.load()
    print(f"[stt] load {time.monotonic()-t0:.2f}s  RSS {rss_mib():.0f}MiB", flush=True)

    t0 = time.monotonic()
    pcm = decode_audio(user_wav)
    decode_s = time.monotonic() - t0
    t0 = time.monotonic()
    transcript = stt.transcribe(pcm, cfg.whisper_prompt)
    print(f"[stt] decode {decode_s:.2f}s | transcribe {time.monotonic()-t0:.2f}s | RSS {rss_mib():.0f}MiB", flush=True)
    print(f"[stt] transcript: {transcript!r}", flush=True)
    if not transcript:
        print("FAIL: empty transcript", file=sys.stderr)
        return 1

    health = await llm.health()
    print(f"[llm] health: {health}", flush=True)
    if not health["reachable"] or not health["model_present"]:
        print("FAIL: Ollama unreachable or model not pulled (see scripts/setup.sh)", file=sys.stderr)
        return 1

    messages = [
        {"role": "system", "content": cfg.system_prompt},
        {"role": "user", "content": transcript},
    ]
    splitter = SentenceSplitter()
    reply_parts: list[str] = []
    tts_first = None
    ttft_printed = False
    t0 = time.monotonic()
    async for chunk in llm.stream_chat(messages):
        if not ttft_printed and chunk:
            ttft_printed = True
            print(f"[llm] first token {time.monotonic()-t0:.2f}s", flush=True)
        reply_parts.append(chunk)
        for sentence in splitter.feed(chunk):
            ts = time.monotonic()
            wav = tts.synthesize(sentence)
            dur = time.monotonic() - ts
            if tts_first is None:
                tts_first = time.monotonic() - t0
            print(f"[tts] sentence ({dur:.2f}s, {len(wav)}B): {sentence!r}", flush=True)
    tail = splitter.flush()
    if tail:
        wav = tts.synthesize(tail)
        print(f"[tts] tail ({len(wav)}B): {tail!r}", flush=True)
        reply_parts.append(tail)
    total = time.monotonic() - t0
    reply = "".join(reply_parts).strip()
    print(f"[llm] total {total:.2f}s | tts-first-sentence at {tts_first if tts_first is None else round(tts_first,2)}s | RSS {rss_mib():.0f}MiB", flush=True)
    print(f"[llm] reply: {reply!r}", flush=True)
    if not reply:
        print("FAIL: empty LLM reply", file=sys.stderr)
        return 1
    print("SMOKE OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
