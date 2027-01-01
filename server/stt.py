"""Speech-to-text: ffmpeg decode -> faster-whisper (int8, CPU).

Audio is decoded to a float32 array with ffmpeg and passed to Whisper
as an array. That bypasses faster-whisper's PyAV file loader, whose
installed version is incompatible with faster-whisper 1.2.x here.
"""

from __future__ import annotations

import subprocess
import threading

import numpy as np

from server.config import Config, get_config

SAMPLE_RATE = 16000


def decode_audio(data: bytes) -> np.ndarray:
    """Decode arbitrary compressed audio bytes to mono 16 kHz float32."""
    proc = subprocess.run(
        [
            "ffmpeg", "-v", "error", "-i", "pipe:0",
            "-f", "f32le", "-ac", "1", "-ar", str(SAMPLE_RATE), "-",
        ],
        input=data,
        capture_output=True,
        check=False,
    )
    if proc.returncode != 0 or not proc.stdout:
        raise ValueError(
            "ffmpeg could not decode the audio "
            f"(exit {proc.returncode}): {proc.stderr.decode(errors='replace')[:200]}"
        )
    return np.frombuffer(proc.stdout, dtype=np.float32).copy()


class WhisperSTT:
    def __init__(self, config: Config | None = None) -> None:
        cfg = config or get_config()
        self.model_name = cfg.whisper_model
        self.language = cfg.whisper_language
        self.download_root = cfg.whisper_download_root
        self._model = None
        self._lock = threading.Lock()
        self.load_error: str | None = None

    @property
    def loaded(self) -> bool:
        return self._model is not None

    def load(self) -> None:
        with self._lock:
            if self._model is not None:
                return
            from faster_whisper import WhisperModel

            try:
                self._model = WhisperModel(
                    self.model_name,
                    device="cpu",
                    compute_type="int8",
                    download_root=self.download_root,
                )
                self.load_error = None
            except Exception as exc:  # surfaced via /api/health + turn errors
                self.load_error = f"{type(exc).__name__}: {exc}"
                raise

    def transcribe(self, audio: np.ndarray, initial_prompt: str = "") -> str:
        self.load()
        assert self._model is not None
        segments, _info = self._model.transcribe(
            audio,
            beam_size=1,
            vad_filter=True,
            language=self.language,
            initial_prompt=initial_prompt or None,
            condition_on_previous_text=False,
        )
        return "".join(seg.text for seg in segments).strip()
