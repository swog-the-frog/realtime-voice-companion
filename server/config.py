"""Startup configuration: defaults < config.toml < environment variables.

Loaded once at process start (no hot reload — restart to apply changes;
in-memory conversation history resets with the restart, which is usually
what a persona switch wants anyway).

Config file resolution:
  1. $CONFIG_PATH if set (must exist, else ConfigError)
  2. ./config.toml at the project root if present
  3. built-in defaults only

Malformed TOML, wrong types, or an unknown persona profile raise
ConfigError so the server fails loudly at startup instead of silently
running with the wrong persona/model.
"""

from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass
from pathlib import Path

from server.persona import (
    BUILTIN_PROFILES,
    DEFAULT_PROFILE_NAME,
    HISTORY_MESSAGE_LIMIT,
)

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CONFIG_FILENAME = "config.toml"

# Built-in defaults (used when config.toml omits a key).
DEFAULT_LLM_MODEL = "llama3.2:1b-instruct-q4_K_M"
DEFAULT_LLM_TEMPERATURE = 0.75
DEFAULT_LLM_NUM_CTX = 2048
DEFAULT_LLM_NUM_PREDICT = 120
DEFAULT_LLM_KEEP_ALIVE = "10m"
DEFAULT_OLLAMA_HOST = "127.0.0.1:11434"
DEFAULT_WHISPER_MODEL = "base"
DEFAULT_WHISPER_LANGUAGE = "en"
DEFAULT_PIPER_VOICE = "models/piper/en_US-ryan-medium.onnx"


class ConfigError(RuntimeError):
    """Raised when configuration is missing/invalid; fatal at startup."""


@dataclass(frozen=True)
class Config:
    persona_name: str
    system_prompt: str
    whisper_prompt: str
    history_limit: int
    llm_model: str
    llm_temperature: float
    llm_num_ctx: int
    llm_num_predict: int
    llm_keep_alive: str
    ollama_base_url: str
    whisper_model: str
    whisper_language: str | None
    whisper_download_root: str
    piper_voice: str


def _get_str(table: dict, key: str, label: str, default: str) -> str:
    value = table.get(key, default)
    if not isinstance(value, str):
        raise ConfigError(f"{label} must be a string, got {type(value).__name__}")
    return value


def _get_int(table: dict, key: str, label: str, default: int) -> int:
    value = table.get(key, default)
    if isinstance(value, bool):
        raise ConfigError(f"{label} must be an integer, got bool")
    try:
        return int(value)
    except (TypeError, ValueError) as exc:
        raise ConfigError(f"{label} must be an integer, got {value!r}") from exc


def _get_float(table: dict, key: str, label: str, default: float) -> float:
    value = table.get(key, default)
    if isinstance(value, bool):
        raise ConfigError(f"{label} must be a number, got bool")
    try:
        return float(value)
    except (TypeError, ValueError) as exc:
        raise ConfigError(f"{label} must be a number, got {value!r}") from exc


def _env_int(name: str, current: int) -> int:
    raw = os.environ.get(name)
    if raw is None or raw == "":
        return current
    try:
        return int(raw)
    except ValueError as exc:
        raise ConfigError(f"env {name} must be an integer, got {raw!r}") from exc


def _env_float(name: str, current: float) -> float:
    raw = os.environ.get(name)
    if raw is None or raw == "":
        return current
    try:
        return float(raw)
    except ValueError as exc:
        raise ConfigError(f"env {name} must be a number, got {raw!r}") from exc


def _env_str(name: str, current: str) -> str:
    raw = os.environ.get(name)
    return raw if raw else current


def _resolve_under_root(value: str) -> str:
    path = Path(value)
    return str(path if path.is_absolute() else PROJECT_ROOT / path)


def _base_url_from_host(raw: str) -> str:
    if raw.startswith("http://") or raw.startswith("https://"):
        return raw.rstrip("/")
    return f"http://{raw}".rstrip("/")


def _load_toml(path: Path) -> dict:
    try:
        with path.open("rb") as fh:
            return tomllib.load(fh)
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(f"invalid TOML in {path}: {exc}") from exc
    except OSError as exc:
        raise ConfigError(f"cannot read config file {path}: {exc}") from exc


def load_config(path: str | Path | None = None) -> Config:
    """Load and resolve configuration. Raises ConfigError on any problem."""
    if path is None:
        env_path = os.environ.get("CONFIG_PATH")
        if env_path:
            path = Path(env_path)
        else:
            candidate = PROJECT_ROOT / DEFAULT_CONFIG_FILENAME
            path = candidate if candidate.is_file() else None

    data: dict = {}
    if path is not None:
        cfg_path = Path(path)
        if not cfg_path.is_file():
            raise ConfigError(f"config file not found: {cfg_path}")
        data = _load_toml(cfg_path)

    for section in ("persona", "llm", "stt", "tts"):
        if section in data and not isinstance(data[section], dict):
            raise ConfigError(f"[{section}] must be a table")

    # ---- persona ------------------------------------------------------
    persona = data.get("persona", {})
    profiles: dict[str, dict] = {
        name: dict(values) for name, values in BUILTIN_PROFILES.items()
    }
    file_profiles = persona.get("profiles", {})
    if not isinstance(file_profiles, dict):
        raise ConfigError("[persona.profiles] must be a table of profiles")
    for name, values in file_profiles.items():
        if not isinstance(values, dict):
            raise ConfigError(f"[persona.profiles.{name}] must be a table")
        profiles.setdefault(name, {}).update(values)

    active = _get_str(persona, "active", "persona.active", DEFAULT_PROFILE_NAME)
    if active not in profiles:
        available = ", ".join(sorted(profiles))
        raise ConfigError(
            f"persona profile {active!r} is not defined; available: {available}"
        )
    profile = profiles[active]
    builtin = BUILTIN_PROFILES.get(active, {})
    system_prompt = _get_str(
        profile, "system_prompt", f"persona.profiles.{active}.system_prompt",
        builtin.get("system_prompt", ""),
    )
    if not system_prompt.strip():
        raise ConfigError(
            f"persona profile {active!r} has an empty system_prompt"
        )
    whisper_prompt = _get_str(
        profile, "whisper_prompt", f"persona.profiles.{active}.whisper_prompt",
        builtin.get("whisper_prompt", ""),
    )
    history_limit = _get_int(
        persona, "history_limit", "persona.history_limit", HISTORY_MESSAGE_LIMIT
    )
    if history_limit < 1:
        raise ConfigError("persona.history_limit must be >= 1")

    # ---- llm ----------------------------------------------------------
    llm = data.get("llm", {})
    llm_model = _get_str(llm, "model", "llm.model", DEFAULT_LLM_MODEL)
    llm_temperature = _get_float(
        llm, "temperature", "llm.temperature", DEFAULT_LLM_TEMPERATURE
    )
    llm_num_ctx = _get_int(llm, "num_ctx", "llm.num_ctx", DEFAULT_LLM_NUM_CTX)
    llm_num_predict = _get_int(
        llm, "num_predict", "llm.num_predict", DEFAULT_LLM_NUM_PREDICT
    )
    llm_keep_alive = _get_str(
        llm, "keep_alive", "llm.keep_alive", DEFAULT_LLM_KEEP_ALIVE
    )
    ollama_host = _env_str("OLLAMA_HOST", DEFAULT_OLLAMA_HOST)

    # ---- stt ----------------------------------------------------------
    stt = data.get("stt", {})
    whisper_model = _get_str(stt, "model", "stt.model", DEFAULT_WHISPER_MODEL)
    whisper_language_raw = _get_str(
        stt, "language", "stt.language", DEFAULT_WHISPER_LANGUAGE
    )
    whisper_download_root = _resolve_under_root(
        _env_str(
            "WHISPER_DOWNLOAD_ROOT", str(PROJECT_ROOT / "models" / "whisper")
        )
    )

    # ---- tts ----------------------------------------------------------
    tts = data.get("tts", {})
    piper_voice = _get_str(tts, "voice", "tts.voice", DEFAULT_PIPER_VOICE)

    # ---- environment overrides (highest precedence) -------------------
    llm_model = _env_str("LLM_MODEL", llm_model)
    llm_temperature = _env_float("LLM_TEMPERATURE", llm_temperature)
    llm_num_ctx = _env_int("LLM_NUM_CTX", llm_num_ctx)
    llm_num_predict = _env_int("LLM_NUM_PREDICT", llm_num_predict)
    llm_keep_alive = _env_str("OLLAMA_KEEP_ALIVE", llm_keep_alive)
    whisper_model = _env_str("WHISPER_MODEL", whisper_model)
    if "WHISPER_LANGUAGE" in os.environ:
        whisper_language_raw = os.environ["WHISPER_LANGUAGE"]
    piper_voice = _env_str("PIPER_VOICE", piper_voice)

    return Config(
        persona_name=active,
        system_prompt=system_prompt,
        whisper_prompt=whisper_prompt,
        history_limit=history_limit,
        llm_model=llm_model,
        llm_temperature=llm_temperature,
        llm_num_ctx=llm_num_ctx,
        llm_num_predict=llm_num_predict,
        llm_keep_alive=llm_keep_alive,
        ollama_base_url=_base_url_from_host(ollama_host),
        whisper_model=whisper_model,
        whisper_language=whisper_language_raw or None,
        whisper_download_root=whisper_download_root,
        piper_voice=_resolve_under_root(piper_voice),
    )


_CACHE: Config | None = None


def get_config() -> Config:
    """Process-wide config, loaded once at startup."""
    global _CACHE
    if _CACHE is None:
        _CACHE = load_config()
    return _CACHE
