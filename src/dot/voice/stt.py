from __future__ import annotations

import asyncio
import re
from dataclasses import dataclass

import numpy as np
from faster_whisper import WhisperModel  # type: ignore[import-untyped]
from huggingface_hub import try_to_load_from_cache  # type: ignore[import-untyped]

MODEL_REPOS: dict[str, str] = {
    "tiny": "Systran/faster-whisper-tiny",
    "base": "Systran/faster-whisper-base",
    "small": "Systran/faster-whisper-small",
    "medium": "Systran/faster-whisper-medium",
    "large-v3-turbo": "mobiuslabsgmbh/faster-whisper-large-v3-turbo",
}

_WAKE_PATTERN = re.compile(
    r"^(?:(?:hey|he|ok|okay|hi|yo)[\s,]+dot|dot)\b[\s,.:!?-]*",
    re.IGNORECASE,
)
_WAKE_INLINE_PATTERN = re.compile(
    r"\b(?:hey|he|ok|okay|hi|yo)[\s,]+dot\b[\s,.:!?-]*",
    re.IGNORECASE,
)


class ModelNotInstalled(RuntimeError):
    """Raised when the selected Whisper model is not cached locally."""


@dataclass(frozen=True)
class TranscriptResult:
    text: str
    language: str
    probability: float


_MODELS: dict[str, WhisperModel] = {}


def is_model_cached(model_size: str) -> bool:
    """Return True if the faster-whisper model weights exist in the local HF cache."""
    repo = MODEL_REPOS.get(model_size)
    if not repo:
        return False
    try:
        found = try_to_load_from_cache(repo_id=repo, filename="model.bin")
        return isinstance(found, str)
    except OSError:
        return False


def available_models() -> dict[str, bool]:
    """Return a map of supported Whisper model sizes to local cache readiness."""
    return {size: is_model_cached(size) for size in MODEL_REPOS}


def _load_model(model_size: str, *, allow_download: bool) -> WhisperModel:
    if model_size not in MODEL_REPOS:
        raise ValueError(f"Unsupported Whisper model: {model_size}")
    if model_size in _MODELS:
        return _MODELS[model_size]
    if not allow_download and not is_model_cached(model_size):
        raise ModelNotInstalled(
            f"Whisper '{model_size}' is not downloaded locally. Use Download model in Settings -> Voice."
        )
    model = WhisperModel(
        model_size,
        device="cpu",
        compute_type="int8",
        local_files_only=not allow_download,
    )
    _MODELS[model_size] = model
    return model


async def download_model(model_size: str) -> None:
    """Download and cache the selected faster-whisper model for offline use."""
    await asyncio.to_thread(_load_model, model_size, allow_download=True)


def _transcribe_sync(
    audio: np.ndarray, model_size: str, language: str, allow_download: bool
) -> TranscriptResult:
    model = _load_model(model_size, allow_download=allow_download)
    lang = None if language == "auto" else language
    segments, info = model.transcribe(
        np.asarray(audio, dtype=np.float32),
        language=lang,
        vad_filter=True,
    )
    text = " ".join(seg.text.strip() for seg in segments if seg.text.strip()).strip()
    return TranscriptResult(
        text=text,
        language=str(getattr(info, "language", "") or ""),
        probability=float(getattr(info, "language_probability", 0.0) or 0.0),
    )


async def transcribe(
    audio: np.ndarray,
    *,
    model_size: str = "small",
    language: str = "auto",
    allow_download: bool = False,
) -> TranscriptResult:
    """Transcribe 16kHz float32 mono audio locally using faster-whisper."""
    return await asyncio.to_thread(
        _transcribe_sync, audio, model_size, language, allow_download
    )


def extract_wake_command(text: str) -> tuple[bool, str]:
    """Check if text contains the 'Hey DOT' wake phrase and return remainder."""
    cleaned = text.strip()
    if not cleaned:
        return False, ""
    match = _WAKE_PATTERN.match(cleaned)
    if match:
        return True, cleaned[match.end() :].strip()
    inline = _WAKE_INLINE_PATTERN.search(cleaned)
    if inline and inline.start() <= 16:
        return True, cleaned[inline.end() :].strip()
    return False, ""
