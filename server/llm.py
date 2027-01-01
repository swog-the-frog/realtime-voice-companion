"""LLM access: streamed Ollama chat + sentence splitting for TTS.

The splitter is what makes streaming worthwhile locally: as soon as a
full sentence has streamed in, Piper can synthesize it while the LLM
is still generating the next one.
"""

from __future__ import annotations

import os
import re
from collections.abc import AsyncIterator

import httpx

DEFAULT_BASE_URL = "http://127.0.0.1:11434"


def ollama_base_url() -> str:
    raw = os.environ.get("OLLAMA_HOST", DEFAULT_BASE_URL)
    if raw.startswith("http://") or raw.startswith("https://"):
        return raw.rstrip("/")
    return f"http://{raw}".rstrip("/")


class OllamaClient:
    def __init__(self) -> None:
        self.base_url = ollama_base_url()
        # Q4_K_M on purpose: the plain llama3.2:1b tag is Q8_0 (1.45 GiB
        # resident) and OOMs alongside Whisper+Piper on a 3.3 GiB machine.
        self.model = os.environ.get("LLM_MODEL", "llama3.2:1b-instruct-q4_K_M")
        self.keep_alive = os.environ.get("OLLAMA_KEEP_ALIVE", "10m")
        self.num_ctx = int(os.environ.get("LLM_NUM_CTX", "2048"))
        self.num_predict = int(os.environ.get("LLM_NUM_PREDICT", "120"))
        self.temperature = float(os.environ.get("LLM_TEMPERATURE", "0.75"))

    async def health(self) -> dict:
        """Reachable? Is our model present? (No inference, no RAM cost.)"""
        try:
            async with httpx.AsyncClient(timeout=5) as client:
                resp = await client.get(f"{self.base_url}/api/tags")
                resp.raise_for_status()
                names = [m.get("name", "") for m in resp.json().get("models", [])]
            return {
                "reachable": True,
                "model": self.model,
                "model_present": any(
                    n == self.model or n.startswith(self.model + ":") for n in names
                ),
                "available": names,
            }
        except Exception as exc:
            return {
                "reachable": False,
                "model": self.model,
                "model_present": False,
                "error": f"{type(exc).__name__}: {exc}",
            }

    async def stream_chat(self, messages: list[dict]) -> AsyncIterator[str]:
        """Yield content chunks from Ollama's /api/chat (stream=true)."""
        payload = {
            "model": self.model,
            "messages": messages,
            "stream": True,
            "keep_alive": self.keep_alive,
            "options": {
                "num_ctx": self.num_ctx,
                "num_predict": self.num_predict,
                "temperature": self.temperature,
            },
        }
        timeout = httpx.Timeout(connect=10, read=180, write=10, pool=10)
        async with httpx.AsyncClient(timeout=timeout) as client:
            async with client.stream(
                "POST", f"{self.base_url}/api/chat", json=payload
            ) as resp:
                resp.raise_for_status()
                async for line in resp.aiter_lines():
                    if not line:
                        continue
                    import json

                    data = json.loads(line)
                    chunk = data.get("message", {}).get("content", "")
                    if chunk:
                        yield chunk
                    if data.get("done"):
                        break


class SentenceSplitter:
    """Accumulate streamed tokens; emit complete sentences for TTS."""

    _END = re.compile(r'[.!?]["\']?(?=\s|$)')

    def __init__(self, force_flush_chars: int = 180) -> None:
        self._buf = ""
        self._force = force_flush_chars

    def feed(self, text: str) -> list[str]:
        self._buf += text
        out: list[str] = []
        while True:
            m = self._END.search(self._buf)
            if m:
                sentence = self._buf[: m.end()].strip()
                self._buf = self._buf[m.end() :].lstrip()
                if sentence:
                    out.append(sentence)
                continue
            if len(self._buf) >= self._force:
                cut = self._buf.rfind(" ", 0, self._force)
                if cut > 0:
                    out.append(self._buf[:cut].strip())
                    self._buf = self._buf[cut + 1 :].lstrip()
                    continue
            break
        return [s for s in out if s]

    def flush(self) -> str:
        rest = self._buf.strip()
        self._buf = ""
        return rest
