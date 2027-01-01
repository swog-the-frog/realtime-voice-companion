# Realtime Voice Companion — Plan

## Goal

Build a small push-to-talk web page that holds a spoken conversation with an
LLM persona — mic → speech-to-text → LLM → spoken reply — and **measure
where the time goes**. The deliverable is not a polished voice app; it is a
working end-to-end loop plus a latency breakdown you can quote, so you
actually learn streaming audio, turn-taking, and latency budgeting.

This is Idea #2 from `ai-weekend-sampler-outside-agentic-coding.md` (the
AI weekend sampler), extracted as a standalone plan for its own project
directory. Personal weekend project, learning-first: depth + evals over
polish. You are an experienced SWE (>10 yrs) who already does agentic
coding/review at work, so this deliberately skips "chatbot that calls an
LLM" and focuses on the novel part — audio framing, streaming, interruption,
and latency.

Suggested personas (pick one for v1, swap freely): Spanish sparring partner,
journal-that-asks-hard-questions, or mock interviewer.

## Your choices (basis for this plan)

From the sampler plan's choices table:

| Decision | Choice |
|---|---|
| Interest | Mix of everything (not just coding agents) |
| Time | Weekend sprint (1–2 days, done-or-cut) |
| Stack | No preference — right tool per idea |
| Success | Learn a new concept deeply (depth + evals over polish) |

Idea #2 defaults from the sampler's stack table: **Browser Web Audio +
realtime/STT/TTS API (or local Whisper)**. Needs mic permission + a small
API spend if using hosted APIs; latency is the lesson.

## How it works (weekend cut)

```
mic ──► push-to-talk ──► STT (streaming) ──► LLM persona ──► TTS (streaming) ──► speakers
           │                                                        ▲
           └────────────── latency stamps shown on screen ──────────┘
           (time-to-first-audio = VAD + STT-final + LLM-first-token + TTS-first-chunk)
```

- **Push-to-talk first.** Hold a button (or tap/hold key) to talk; release to
  send the turn. This deliberately avoids the hardest weekend problems
  (always-on VAD, echo handling, barge-in) while still teaching the pipeline.
  Streaming STT/TTS underneath keeps it honest — you are still measuring a
  real streaming budget, not fake turn latency.
- **Two stacks to compare in the spike (pick one to build, note the other):**
  1. *Hosted realtime API* (e.g. OpenAI Realtime, or Deepgram STT + LLM API +
     TTS): fastest to a working demo, lowest latency, small API cost.
  2. *Local pipeline* (Whisper for STT, e.g. Piper for TTS, local or API LLM):
     free/private/offline, teaches model download + inference cost, but more
     setup risk and higher latency.
- **Latency on screen:** timestamp each stage (mic release → VAD/final
  transcript → LLM first token → TTS first audio chunk → audible playback)
  and display end-to-end + per-stage numbers per turn. That readout *is*
  the project.

### Learn deeply (the point of the weekend)

- **Latency budget:** where the milliseconds go — endpointing/VAD delay,
  STT finalisation, LLM time-to-first-token, TTS time-to-first-chunk,
  network vs local inference. Learn to quote a breakdown, not a vibe.
- **Turn-taking:** push-to-talk vs hands-free VAD; endpointing trade-offs
  (cut off mid-thought vs wait forever); streaming partial transcripts.
- **Streaming STT/TTS mechanics:** chunked audio, partial vs final results,
  first-audio latency vs total synthesis time.
- **Interruption/barge-in (stretch):** stopping playback when the user
  talks over the assistant — needs VAD + playback control.
- **Persona/state (stretch):** carrying conversation state and persona
  instructions across turns so it feels like a sparring partner/journal,
  not a reset-every-turn toy.

### Demo

- A **60-second recorded conversation** (screen + mic capture) with one
  chosen persona, plus the **latency breakdown** visible on screen that you
  can quote stage by stage.

### Stretch (only after the demo works)

- Barge-in handling (interrupt spoken replies).
- Emotion/state carried across turns (e.g. journal persona remembers what
  you said last turn and follows up).
- Hands-free mode with VAD instead of push-to-talk.

## Proposed structure (suggested starting point — adapt in the spike)

```
realtime-voice-companion/
  realtime-voice-companion-plan.md   # this file
  README.md                          # how to run: permissions, keys, persona
  server/  (only if your chosen stack needs a local bridge for API keys)
    # e.g. tiny proxy that holds API keys server-side; browser never sees them
  web/
    index.html        # push-to-talk button, transcript, latency readout
    app.js            # mic capture (Web Audio), STT/TTS streaming, turn state
    styles.css
  notes/
    latency-log.md    # per-turn stage timings + Saturday vs Sunday comparison
    retro.md          # half-page retro: concept learned, failure modes, next step
```

Notes:

- If you pick a hosted realtime API with client-side WebRTC/WebSocket and
  ephemeral tokens, the `server/` bridge may be just a token-minting
  endpoint. If you pick the local Whisper + Piper pipeline, it becomes the
  local STT/TTS service instead. Spike decides; keep keys out of the browser.
- **Mic permission requires a secure context:** `localhost` / `127.0.0.1`
  counts. Serve the page from your machine as usual; expect the browser
  permission prompt on first push-to-talk.

## Build phases (weekend)

1. **Saturday spike — riskiest bit first (timebox ~2h, no UI yet):**
   - Browser mic permission on localhost + capture 5 seconds of audio.
   - One hosted-API round trip *or* one local Whisper transcription:
     measure time-to-first-result. Timebox both briefly if undecided, then
     commit to one stack.
   - Decision gate: if neither stack produces a transcript within the
     timebox, switch stack/idea while the weekend is young (sampler rule).
2. **Saturday PM — ugly end-to-end:** push-to-talk → transcript → LLM persona
   reply (text first, then spoken) → spoken reply played back. Hardcode the
   persona prompt; no settings UI. Get 3–5 turns working on ~10 examples.
3. **Sunday AM — eval, not polish (latency is the test set):**
   - Record a baseline: per-turn stage timings for ~10 turns, same persona,
     same network/machine. Write them in `notes/latency-log.md`.
   - Make **one** deliberate change (e.g. endpointing threshold, streaming
     vs batch STT, shorter persona/context, faster TTS voice) and re-measure
     the same turns.
   - Quote the before/after numbers — never ship on vibes.
4. **Sunday PM — demo + retro:** 60-second recording + half-page retro
   (`notes/retro.md`): what concept did you learn, what are its failure
   modes, what would you need to make this actually good? Then stop.

## Verification

- Latency baseline recorded Saturday, second measurement Sunday after one
  deliberate change (same turns, same setup).
- Demo runs from a clean checkout/start command — no "works because of state".
- 60-second recording exists and the on-screen latency breakdown parses
  (each turn shows VAD/STT-final, LLM first token, TTS first chunk,
  end-to-end) — even if the persona is boring.
- Audio failures are visible failures: no transcript / no audio should
  surface as an error on the page, not a silent hang.

## Stack (weekend default — swap freely)

| Layer | Weekend default | Local alternative |
|---|---|---|
| Capture/UI | Browser Web Audio (`getUserMedia`, `AudioContext`) on localhost | — |
| Speech-to-text | Hosted streaming STT (e.g. Deepgram) or realtime API turn | Local Whisper (download + inference cost is a lesson in itself) |
| Brain | Any LLM API with a persona system prompt | Local model via Ollama |
| Text-to-speech | Hosted streaming TTS | Local Piper |
| Bridge | Tiny local server for API keys / tokens (keys never in browser JS) | Local services only |

## Risks / open points

- **Setup risk is the weekend killer:** model downloads, API key wiring,
  mic permissions, audio devices. Hence Saturday morning is a spike, not
  scaffolding, with a hard 2h timebox and a switch-stack/idea exit.
- **API spend:** real but small at weekend scale; cap it with a short
  session + fixed turn count in the spike so a runaway loop can't bill you.
  The local pipeline avoids spend entirely.
- **Latency illusions:** push-to-talk hides endpointing cost — note in the
  retro which stages your measurement *excludes* (e.g. hands-free VAD delay)
  before quoting the numbers elsewhere.
- **Scope creep:** barge-in, hands-free VAD, multi-persona UI, and voice
  cloning are all stretch. Weekend cut is push-to-talk + one persona +
  latency readout.

## Next step

Start with Phase 1 (the Saturday spike) in this directory:

1. Serve a throwaway page on localhost, grant mic permission, record audio.
2. Get one transcript back (hosted streaming STT *or* local Whisper) and
   time it.
3. Commit to a stack, then build the ugly end-to-end loop (Phase 2).

If the spike fails twice, fall back to another sampler idea — the sprint
structure above is identical for every idea.
