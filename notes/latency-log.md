# Latency log

Machine: 4-core CPU VM, 3.3 GiB RAM, no swap, no GPU. Stack: faster-whisper
`base` int8 (CPU) → Ollama `llama3.2:1b-instruct-q4_K_M` → Piper
`en_US-ryan-medium`. Server eager-loads Whisper+Piper at startup; the LLM
loads on first request (cold TTFT ≈ 5.3 s, then ~0.4 s warm).

## How these numbers were measured

- **No browser/mic in the loop.** The 10 fixed "user" prompts below were
  synthesized with Piper, sent as audio over the real `/api/turn` WebSocket,
  and the server's per-stage durations were recorded. Transcripts were
  10/10 exact. Real mic audio will be noisier — treat STT as a clean-audio
  floor.
- **TTFA proxy** = decode + STT + tts_first (server-side, ms from LLM start
  until the first synthesized sentence is sent). It excludes the localhost
  upload (~10 ms) and browser playback start. The page's own
  "time to first audio" includes those.
- Replies are sampled (temperature 0.75), so wording/length varies between
  runs even with identical prompts. TTFT is the cleanest signal; TTFA is
  noisier downstream of it.
- **Excluded by design (push-to-talk):** hands-free VAD/endpointing delay.
  With VAD these numbers would grow by however long the endpointer waits
  for silence. Also excluded: cold model loads after the first turn.

## Spike numbers (Phase 0, stages in isolation)

| Stage | Result |
|---|---|
| Whisper `base` int8 load (cached) | 0.77 s, RSS 372 MiB |
| Whisper on 5.0 s clean speech | 2.3–2.5 s (≈0.5× realtime) |
| Piper voice load | 0.6–2.0 s, RSS 218 MiB |
| Piper synth, one sentence | 0.3–0.5 s (uncontended) |
| Ollama TTFT cold (Q4_K_M) / warm | 5.26 s / 0.37–0.50 s |
| Ollama `llama3.2:1b` plain tag (Q8_0) | 1.45 GiB resident — **OOM'd** next to Whisper+Piper; switched default to `llama3.2:1b-instruct-q4_K_M` (807 MB) |

A process holding both local models (Whisper+Piper) peaks at ~552 MiB RSS
in `scripts/smoke.py`.

## Baseline — history limit 8 (10 fixed turns, warm)

| # | decode | STT | LLM TTFT | LLM total | TTS first* | TTFA proxy | server total |
|---|---|---|---|---|---|---|---|
| 1 | 259 | 1259 | 358 | 4269 | 1366 | 2884 | 5794 |
| 2 | 88 | 1200 | 377 | 4716 | 1518 | 2806 | 6013 |
| 3 | 104 | 1273 | 365 | 5738 | 992 | 2369 | 7135 |
| 4 | 77 | 1320 | 424 | 3491 | 1210 | 2607 | 4900 |
| 5 | 73 | 1282 | **3443** | 7126 | 5687 | 7042 | 8490 |
| 6 | 122 | 1180 | **3268** | 7626 | 4057 | 5359 | 8937 |
| 7 | 195 | 1338 | **3333** | 7961 | 4740 | 6273 | 9500 |
| 8 | 82 | 1255 | **3027** | 7518 | 5383 | 6720 | 8868 |
| 9 | 163 | 1385 | **3310** | 7703 | 5406 | 6954 | 9258 |
| 10 | 92 | 1378 | **3335** | 6675 | 4918 | 6388 | 8149 |
| mean | 126 | 1287 | 2124 | 6282 | 3528 | 4940 | 7704 |

\* TTS first = from LLM start until the first sentence's WAV is sent
(so it includes waiting for that first sentence to finish generating).

The step at turn 5 is the story: TTFT jumps 0.4 s → 3.3 s exactly when the
8-message history trim first drops the oldest message, changing the prompt
prefix after the system prompt and busting llama.cpp's prompt cache
(full prefill instead of a cache hit).

## The one deliberate change: history limit 8 → 40 messages

Same 10 prompts, same setup, only `HISTORY_MESSAGE_LIMIT` changed
(40 messages ≈ 20 turns; the 2048-token context is the real bound).

| # | decode | STT | LLM TTFT | LLM total | TTS first | TTFA proxy | server total |
|---|---|---|---|---|---|---|---|
| 1 | 259 | 1507 | 103 | 5151 | 1150 | 2916 | 6926 |
| 2 | 106 | 1377 | 365 | 3541 | 3520 | 5003 | 5034 |
| 3 | 231 | 1368 | 392 | 4366 | 2912 | 4511 | 5974 |
| 4 | 102 | 1375 | 413 | 3988 | 3297 | 4774 | 5474 |
| 5 | 190 | 1278 | 379 | 4413 | 2235 | 3703 | 5888 |
| 6 | 155 | 1228 | 432 | 6533 | 1669 | 3052 | 7926 |
| 7 | 211 | 1301 | 376 | 4966 | 2783 | 4295 | 6491 |
| 8 | 85 | 1221 | 390 | 4368 | 3163 | 4469 | 5679 |
| 9 | 82 | 1280 | 428 | 5366 | 3557 | 4919 | 6736 |
| 10 | 83 | 1159 | 398 | 4491 | 2184 | 3426 | 5749 |
| mean | 150 | 1309 | **368** | 4718 | 2647 | **4107** | 6188 |

## Before → after (means)

| Stage | Before | After | Δ |
|---|---|---|---|
| LLM TTFT | 2124 ms | 368 ms | **−1756 ms (−83%)**, step gone |
| TTFA proxy | 4940 ms | 4107 ms | −833 ms (−17%) |
| LLM total | 6282 ms | 4718 ms | −1564 ms (noisier signal) |
| STT | 1287 ms | 1309 ms | unchanged (control stage ✓) |
| Decode | 126 ms | 150 ms | unchanged-ish (ffmpeg spawn) |

Streaming dividend (either run): first audio is sent
`llm_total − tts_first` ≈ **2.1–2.8 s before generation finishes** —
per-sentence TTS pipelining buys that much TTFA versus batch
generate-then-speak, for free.

## What dominates now

1. **STT ~1.3 s** for ~3–5 s utterances (Whisper base, CPU).
2. **Waiting for sentence 1 to finish generating** (TTS-first minus TTFT
   ≈ 2.3 s after the change): short first sentences = faster first audio.
3. Prompt-cache hygiene (fixed above); cold-cache turns cost ~3 s.
4. Decode ~0.15 s is ffmpeg process spawn — a persistent decoder would
   shave it, not worth it at weekend scope.

Next lever if continuing: Whisper `base → small` would likely *raise* STT
to ~3 s+ on this CPU for marginal clean-audio accuracy — deliberately not
chosen over the cache fix, which was worth ~10× more.
