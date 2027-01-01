"""Text-to-speech: Piper, one sentence at a time -> WAV bytes."""

from __future__ import annotations

import io
import threading
import wave
from pathlib import Path

from server.config import Config, get_config


class PiperTTS:
    def __init__(self, config: Config | None = None) -> None:
        cfg = config or get_config()
        self.voice_path = Path(cfg.piper_voice)
        self._voice = None
        self._lock = threading.Lock()
        self.load_error: str | None = None

    @property
    def loaded(self) -> bool:
        return self._voice is not None

    @property
    def voice_present(self) -> bool:
        return self.voice_path.is_file()

    def load(self) -> None:
        with self._lock:
            if self._voice is not None:
                return
            if not self.voice_present:
                self.load_error = (
                    f"Piper voice not found at {self.voice_path} "
                    "(run ./scripts/setup.sh)"
                )
                raise FileNotFoundError(self.load_error)
            from piper_tts import PiperVoice

            try:
                self._voice = PiperVoice.load(str(self.voice_path))
                self.load_error = None
            except Exception as exc:
                self.load_error = f"{type(exc).__name__}: {exc}"
                raise

    def synthesize(self, text: str) -> bytes:
        """blocking; call via asyncio.to_thread from async code."""
        self.load()
        assert self._voice is not None
        buf = io.BytesIO()
        with wave.open(buf, "wb") as wf:
            self._voice.synthesize_wav(text, wf)
        return buf.getvalue()
