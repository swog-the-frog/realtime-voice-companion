"use strict";

const $ = (id) => document.getElementById(id);
const pttBtn = $("ptt");
const statusEl = $("status");
const transcriptEl = $("transcript");
const errorBanner = $("error-banner");
const latencyBody = document.querySelector("#latency-table tbody");

let mediaStream = null;
let recorder = null;
let recordedChunks = [];
let busy = false;       // a turn is in flight or audio is playing (no barge-in, v1)
let spaceHeld = false;
let turnCount = 0;
const latencyTurns = [];

function setStatus(text) { statusEl.textContent = text; }
function showError(text) {
  errorBanner.textContent = text;
  errorBanner.classList.remove("hidden");
}
function clearError() { errorBanner.classList.add("hidden"); errorBanner.textContent = ""; }

function addMessage(who, text) {
  const div = document.createElement("div");
  div.className = `msg ${who}`;
  const label = document.createElement("span");
  label.className = "who";
  label.textContent = who === "user" ? "You" : "Companion";
  const body = document.createElement("span");
  body.textContent = text;
  div.append(label, body);
  transcriptEl.appendChild(div);
  div.scrollIntoView({ block: "nearest" });
  return body;
}

function fmt(ms) { return ms == null ? "—" : `${Math.round(ms)} ms`; }

function renderLatency() {
  latencyBody.innerHTML = "";
  if (!latencyTurns.length) {
    latencyBody.innerHTML = `<tr><td colspan="7" class="empty">No turns yet.</td></tr>`;
    return;
  }
  for (const t of latencyTurns) {
    const row = document.createElement("tr");
    const cells = [
      `#${t.turn}`,
      fmt(t.decode_ms), fmt(t.stt_ms), fmt(t.llm_ttft_ms),
      fmt(t.llm_total_ms), fmt(t.tts_first_ms), fmt(t.time_to_first_audio_ms),
    ];
    for (const c of cells) {
      const td = document.createElement("td");
      td.textContent = c;
      row.appendChild(td);
    }
    latencyBody.appendChild(row);
  }
}

async function checkHealth() {
  try {
    const res = await fetch("/api/health");
    const h = await res.json();
    const parts = [];
    parts.push(`STT ${h.stt.model}${h.stt.loaded ? "" : " (not loaded)"}`);
    if (h.stt.error) parts.push(`<span class="bad">STT error: ${h.stt.error}</span>`);
    parts.push(`TTS${h.tts.loaded ? "" : " (not loaded)"}`);
    if (!h.tts.voice_present) parts.push(`<span class="bad">voice file missing</span>`);
    if (h.tts.error) parts.push(`<span class="bad">TTS error: ${h.tts.error}</span>`);
    if (!h.llm.reachable) parts.push(`<span class="bad">Ollama unreachable at ${h.llm.model} — run ollama serve</span>`);
    else if (!h.llm.model_present) parts.push(`<span class="bad">model ${h.llm.model} not pulled</span>`);
    else parts.push(`LLM ${h.llm.model}`);
    if (h.persona) parts.push(`Persona ${h.persona.active}`);
    $("health").innerHTML = parts.join(" · ");
    pttBtn.disabled = false;
    if (!h.llm.reachable || h.stt.error || h.tts.error) {
      showError("A local stage is not ready (see status line above). Turns will fail until it is fixed.");
    }
    setStatus("Ready — hold the button and talk.");
  } catch (err) {
    $("health").innerHTML = `<span class="bad">server unreachable</span>`;
    setStatus("Server unreachable — is the app server running?");
  }
}

async function ensureStream() {
  if (mediaStream) return mediaStream;
  mediaStream = await navigator.mediaDevices.getUserMedia({ audio: true });
  return mediaStream;
}

function pickMimeType() {
  const candidates = ["audio/webm;codecs=opus", "audio/webm", "audio/mp4", "audio/ogg"];
  for (const c of candidates) {
    if (window.MediaRecorder && MediaRecorder.isTypeSupported(c)) return c;
  }
  return "";
}

async function startRecording() {
  if (busy || recorder) return;
  clearError();
  try {
    const stream = await ensureStream();
    recordedChunks = [];
    recorder = new MediaRecorder(stream, pickMimeType() ? { mimeType: pickMimeType() } : undefined);
    recorder.ondataavailable = (e) => { if (e.data.size) recordedChunks.push(e.data); };
    recorder.onstop = () => { void sendTurn(); };
    recorder.start();
    pttBtn.classList.add("recording");
    pttBtn.textContent = "🎤 Listening… release to send";
    setStatus("Recording…");
  } catch (err) {
    recorder = null;
    showError(`Microphone unavailable (${err.name}: ${err.message}). Grant mic permission in Chrome and reload.`);
    setStatus("Microphone error.");
  }
}

function stopRecording() {
  if (!recorder) return;
  const rec = recorder;
  recorder = null;
  pttBtn.classList.remove("recording");
  pttBtn.textContent = "Hold to talk";
  try { rec.stop(); } catch { /* already stopped */ }
}

function b64ToBlob(b64) {
  const bin = atob(b64);
  const bytes = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
  return new Blob([bytes], { type: "audio/wav" });
}

async function sendTurn() {
  const blob = new Blob(recordedChunks, { type: recordedChunks[0]?.type || "audio/webm" });
  recordedChunks = [];
  if (blob.size < 1000) { setStatus("That was very short — hold longer."); return; }

  busy = true;
  pttBtn.disabled = true;
  const tRelease = performance.now();
  const record = { turn: ++turnCount, time_to_first_audio_ms: null };
  latencyTurns.push(record);
  renderLatency();
  setStatus("Sending audio to local pipeline…");

  const queue = [];           // {url} audio chunks to play in order
  let assistantBody = null;
  let playing = false;
  let firstAudioAt = null;
  let finished = false;

  function finishTurn() {
    if (finished) return;
    finished = true;
    busy = false;
    pttBtn.disabled = false;
    if (!playing && !queue.length) setStatus("Ready — hold the button and talk.");
    renderLatency();
  }

  function playNext() {
    const next = queue.shift();
    if (!next) { playing = false; finishTurn(); return; }
    playing = true;
    const audio = new Audio(next.url);
    audio.onplaying = () => {
      if (firstAudioAt === null) {
        firstAudioAt = performance.now();
        record.time_to_first_audio_ms = firstAudioAt - tRelease;
        renderLatency();
      }
      setStatus("🔊 Companion is speaking…");
    };
    audio.onended = () => { URL.revokeObjectURL(next.url); playNext(); };
    audio.onerror = () => { URL.revokeObjectURL(next.url); playNext(); };
    audio.play().catch(() => playNext());
  }

  const proto = location.protocol === "https:" ? "wss" : "ws";
  const ws = new WebSocket(`${proto}://${location.host}/api/turn`);
  const failTimeout = setTimeout(() => {
    if (!finished) { showError("Turn timed out (120 s). Check the server/Ollama."); ws.close(); finishTurn(); }
  }, 120000);

  ws.onopen = async () => {
    setStatus("Transcribing…");
    ws.send(await blob.arrayBuffer());
  };
  ws.onmessage = (event) => {
    let msg;
    try { msg = JSON.parse(event.data); } catch { return; }
    if (msg.type === "transcript") {
      addMessage("user", msg.text);
      Object.assign(record, msg.durations);
      renderLatency();
      setStatus("Thinking…");
    } else if (msg.type === "assistant_delta") {
      if (!assistantBody) assistantBody = addMessage("assistant", "");
      assistantBody.textContent += msg.text;
    } else if (msg.type === "audio_chunk") {
      queue.push({ url: URL.createObjectURL(b64ToBlob(msg.audio_b64)) });
      if (!playing) playNext();
      setStatus("Generating reply…");
    } else if (msg.type === "turn_done") {
      Object.assign(record, msg.durations);
      // Normalize to the table's column names (tts_first_ms is from LLM start server-side)
      record.tts_first_ms = msg.durations.tts_first_ms;
      renderLatency();
      if (!assistantBody && msg.text) addMessage("assistant", msg.text);
      if (!playing && !queue.length) finishTurn();
    } else if (msg.type === "error") {
      showError(`${msg.stage}: ${msg.message}`);
      setStatus("Turn failed — fix the issue above and try again.");
      clearTimeout(failTimeout);
      finishTurn();
    }
  };
  ws.onerror = () => {
    clearTimeout(failTimeout);
    showError("Connection to the local server failed. Is the app server still running?");
    finishTurn();
  };
  ws.onclose = () => {
    clearTimeout(failTimeout);
    if (!finished && !playing) finishTurn();
  };
}

pttBtn.addEventListener("pointerdown", (e) => { e.preventDefault(); void startRecording(); });
pttBtn.addEventListener("pointerup", stopRecording);
pttBtn.addEventListener("pointercancel", stopRecording);
pttBtn.addEventListener("lostpointercapture", stopRecording);

window.addEventListener("keydown", (e) => {
  if (e.code === "Space" && !e.repeat && !spaceHeld) {
    e.preventDefault(); spaceHeld = true; void startRecording();
  }
});
window.addEventListener("keyup", (e) => {
  if (e.code === "Space") { e.preventDefault(); spaceHeld = false; stopRecording(); }
});

$("copy-latency").addEventListener("click", async () => {
  const payload = JSON.stringify(latencyTurns, null, 2);
  try { await navigator.clipboard.writeText(payload); setStatus("Latency JSON copied to clipboard."); }
  catch { setStatus("Clipboard blocked — open devtools console to read latencyTurns."); console.log(payload); }
});

$("reset-chat").addEventListener("click", async () => {
  try { await fetch("/api/reset", { method: "POST" }); } catch { /* ignore */ }
  transcriptEl.innerHTML = "";
  latencyTurns.length = 0; turnCount = 0;
  renderLatency();
  setStatus("Conversation reset.");
});

checkHealth();
renderLatency();
