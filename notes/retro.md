# Retro

## Concept learned

A voice turn is a *budget*, not a single latency number. On this machine a
warm push-to-talk turn spends ~0.15 s decoding, ~1.3 s in Whisper, ~0.4 s
waiting for the LLM's first token, and ~2.3 s more before its first
sentence is complete enough to speak — about 4.1 s to first audio in
total (see `latency-log.md`). The two big wins were not faster models:
(1) **streaming sentence-by-sentence TTS** buys ~2 s of time-to-first-audio
over generate-then-speak, and (2) **keeping the LLM prompt prefix stable**
so llama.cpp's prompt cache hits — trimming one old history message cost
~2.9 s of re-prefill on every subsequent turn.

## Failure modes (all hit, all visible)

- **OOM is the weekend killer on 3.3 GiB.** The plain `llama3.2:1b` tag is
  Q8_0 (1.45 GiB resident); next to Whisper+Piper it killed the host
  process repeatedly. Q4_K_M (807 MB) fixed it. Model *quantization* is a
  load-bearing decision on small machines, not a detail.
- **Newer Python ≠ working ML wheels.** System Python 3.14 had no usable
  faster-whisper/PyAV combo (even the file loader crashed); pinning
  Python 3.12 via uv and decoding audio with ffmpeg sidestepped both.
- **Small LLMs drift.** The 1B Q4 persona is cheerfully on-theme but
  hallucinates game details and sometimes ignores the 1–3 sentence cap.
  The cap + short `num_predict` keep it speakable, not smart.
- **Synthetic-voice evals flatter STT.** Transcripts were 10/10 on Piper
  "speech"; a real mic in a noisy room will be worse, Fortnite terms
  included despite the Whisper `initial_prompt` bias.
- Cold first turn pays ~5 s of LLM load. Warm-up is a real design choice,
  not an implementation detail.

## What these numbers exclude

Push-to-talk removes endpointing/VAD delay entirely — hands-free would add
whatever silence-wait the endpointer needs (commonly 0.5–1.5 s) before STT
even starts. The measurements also used a headless WebSocket client, so
browser upload/playback-start jitter (tens of ms on localhost) is in the
page's "time to first audio" but not in the log's TTFA proxy.

## Demo

The 60-second screen+mic recording is a manual step (this VM has no
browser): run the app per `README.md`, grant mic permission, hold the
button through a few turns with the latency table on screen. Everything
the recording needs — spoken turns and the per-stage breakdown — is
verified working over the WebSocket protocol (`scripts/smoke.py` +
`GET /api/health`).

## Next step

Hands-free mode with real VAD endpointing + barge-in, measured the same
way — that's where the remaining latency (and the hard problems: echo,
interruptions, endpointing trade-offs) actually live. After that: a
bigger LLM, kept honest by the same log.
