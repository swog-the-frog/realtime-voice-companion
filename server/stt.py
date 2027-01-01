"""Speech-to-text: ffmpeg decode -> faster-whisper (int8, CPU).

Audio is decoded to a float32 array with ffmpeg and passed to Whisper
as an array. That bypasses faster-whisper's PyAV file loader, whose
installed version is incompatible with faster-whisper 1.2.x here.
"""

from __future__ import annotations

import os
import subprocess
import threading
from pathlib import Path

import numpy as np

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DOWNLOAD_ROOT = PROJECT_ROOT / "models" / "whisper"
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
    def __init__(self) -> None:
        self.model_name = os.environ.get("WHISPER_MODEL", "base")
        self.language = os.environ.get("WHISPER_LANGUAGE", "en") or None
        self.download_root = os.environ.get(
            "WHISPER_DOWNLOAD_ROOT", str(DEFAULT_DOWNLOAD_ROOT)
        )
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
