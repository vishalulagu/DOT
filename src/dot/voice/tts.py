from __future__ import annotations

import asyncio
import io
import json
import re
import tempfile
from collections.abc import AsyncIterator
from dataclasses import dataclass
from pathlib import Path
from typing import cast

import aiohttp
import av  # type: ignore[import-untyped]
import edge_tts
import httpx
import numpy as np
import pythoncom
import pyttsx3  # type: ignore[import-untyped]
import pywintypes
import win32com.client
from piper_tts import PiperVoice, SynthesisConfig  # type: ignore[import-untyped]
from platformdirs import user_config_path
from pydantic import SecretStr

from dot.config.secrets import CredentialUnavailable, Secrets
from dot.config.settings import VoiceSettings

ELEVENLABS_VAULT_SLOT = "tts-elevenlabs"
ELEVENLABS_BASE = "https://api.elevenlabs.io/v1"
ELEVENLABS_RATE = 24000


class TtsUnavailable(RuntimeError):
    """Raised when no requested TTS engine or voice can synthesize speech."""


@dataclass(frozen=True)
class VoiceOption:
    id: str
    label: str
    engine: str
    language: str
    local: bool


EDGE_VOICES: list[VoiceOption] = [
    VoiceOption("ta-IN-PallaviNeural", "Pallavi · Tamil (India)", "edge", "ta", False),
    VoiceOption("ta-IN-ValluvarNeural", "Valluvar · Tamil (India)", "edge", "ta", False),
    VoiceOption("ta-MY-KaniNeural", "Kani · Tamil (Malaysia)", "edge", "ta", False),
    VoiceOption("ta-SG-VenbaNeural", "Venba · Tamil (Singapore)", "edge", "ta", False),
    VoiceOption("ta-LK-SaranyaNeural", "Saranya · Tamil (Sri Lanka)", "edge", "ta", False),
    VoiceOption("en-IN-NeerjaNeural", "Neerja · English (India)", "edge", "en", False),
    VoiceOption("en-IN-PrabhatNeural", "Prabhat · English (India)", "edge", "en", False),
    VoiceOption("en-US-AriaNeural", "Aria · English (US)", "edge", "en", False),
    VoiceOption("en-GB-SoniaNeural", "Sonia · English (UK)", "edge", "en", False),
]

ELEVENLABS_DEFAULT_VOICES: list[VoiceOption] = [
    VoiceOption("JBFqnCBsd6RMkjVDRZzb", "George · ElevenLabs (Warm)", "elevenlabs", "en", False),
    VoiceOption("21m00Tcm4TlvDq8ikWAM", "Rachel · ElevenLabs (Clear)", "elevenlabs", "en", False),
    VoiceOption("EXAVITQu4vr4xnSDxMaL", "Sarah · ElevenLabs (Natural)", "elevenlabs", "en", False),
    VoiceOption("pNInz6obpgDQGcFmaJgB", "Adam · ElevenLabs (Deep)", "elevenlabs", "en", False),
    VoiceOption("XB0fDUnXU5powFXDhCwa", "Charlotte · ElevenLabs (Multilingual)", "elevenlabs", "ta", False),
    VoiceOption("nPczCjzI2devNBz1zQrb", "Brian · ElevenLabs (Narration)", "elevenlabs", "en", False),
]

ELEVENLABS_DEFAULT_MODELS: list[tuple[str, str]] = [
    ("eleven_v4_turbo", "Eleven v4 Turbo (low latency · 129 langs)"),
    ("eleven_v4", "Eleven v4 (flagship expressive · 129 langs)"),
    ("eleven_v3_conversational", "Eleven v3 Conversational (real-time · 74 langs)"),
    ("eleven_v3", "Eleven v3 (expressive · 74 langs)"),
    ("eleven_flash_v2_5", "Flash v2.5 (~75 ms · 32 langs)"),
    ("eleven_turbo_v2_5", "Turbo v2.5 (balanced · 32 langs)"),
    ("eleven_multilingual_v2", "Multilingual v2 (29 langs)"),
]


def save_elevenlabs_key(api_key: str) -> None:
    """Save or clear the ElevenLabs API key in Windows Credential Manager."""
    cleaned = api_key.strip()
    vault = Secrets()
    if not cleaned:
        vault.remove(ELEVENLABS_VAULT_SLOT)
        return
    if not cleaned.isascii() or not cleaned.isprintable():
        raise ValueError("Invalid ElevenLabs API key format.")
    vault.write(ELEVENLABS_VAULT_SLOT, SecretStr(cleaned))


def read_elevenlabs_key() -> str | None:
    try:
        secret = Secrets().read(ELEVENLABS_VAULT_SLOT)
        return secret.get_secret_value() if secret else None
    except CredentialUnavailable:
        return None


def has_elevenlabs_key() -> bool:
    return bool(read_elevenlabs_key())


async def fetch_elevenlabs_voices(api_key: str | None = None) -> list[VoiceOption]:
    """Fetch user-accessible voices from ElevenLabs REST API v1."""
    key = (api_key or "").strip() or read_elevenlabs_key()
    if not key:
        raise TtsUnavailable("Save your ElevenLabs API key in Voice settings first.")
    try:
        async with httpx.AsyncClient(
            base_url=ELEVENLABS_BASE,
            headers={"xi-api-key": key, "Accept": "application/json"},
            timeout=httpx.Timeout(15, connect=8),
            follow_redirects=False,
            trust_env=False,
        ) as client:
            resp = await client.get("/voices")
            if resp.status_code in {401, 403}:
                raise TtsUnavailable("ElevenLabs API key rejected. Check your key.")
            if resp.status_code != 200:
                raise TtsUnavailable(f"ElevenLabs voice fetch failed (HTTP {resp.status_code}).")
            data = resp.json()
    except TtsUnavailable:
        raise
    except (httpx.HTTPError, ValueError, OSError) as exc:
        raise TtsUnavailable("Could not reach ElevenLabs API.") from exc

    found: list[VoiceOption] = []
    for item in data.get("voices", []):
        vid = str(item.get("voice_id", "")).strip()
        name = str(item.get("name", "")).strip()
        if not vid or not name:
            continue
        labels = item.get("labels") or {}
        accent = str(labels.get("accent", "")).strip()
        lang = str(labels.get("language", "en")).lower() or "en"
        suffix = f" ({accent})" if accent else ""
        found.append(
            VoiceOption(
                id=vid,
                label=f"{name}{suffix} · ElevenLabs",
                engine="elevenlabs",
                language="ta" if "tamil" in lang else lang[:2],
                local=False,
            )
        )
    return found or list(ELEVENLABS_DEFAULT_VOICES)


async def fetch_elevenlabs_models(api_key: str | None = None) -> list[tuple[str, str]]:
    """Fetch TTS-capable model IDs from ElevenLabs REST API v1."""
    key = (api_key or "").strip() or read_elevenlabs_key()
    if not key:
        return list(ELEVENLABS_DEFAULT_MODELS)
    try:
        async with httpx.AsyncClient(
            base_url=ELEVENLABS_BASE,
            headers={"xi-api-key": key, "Accept": "application/json"},
            timeout=httpx.Timeout(12, connect=6),
            follow_redirects=False,
            trust_env=False,
        ) as client:
            resp = await client.get("/models")
            if resp.status_code != 200:
                return list(ELEVENLABS_DEFAULT_MODELS)
            data = resp.json()
    except (httpx.HTTPError, ValueError, OSError):
        return list(ELEVENLABS_DEFAULT_MODELS)
    if not isinstance(data, list):
        return list(ELEVENLABS_DEFAULT_MODELS)
    found: list[tuple[str, str]] = []
    for item in data:
        if not isinstance(item, dict) or not item.get("can_do_text_to_speech"):
            continue
        mid = str(item.get("model_id", "")).strip()
        name = str(item.get("name", mid)).strip()
        if not mid:
            continue
        langs = item.get("languages")
        suffix = f" · {len(langs)} langs" if isinstance(langs, list) and langs else ""
        found.append((mid, f"{name} ({mid}{suffix})"))
    return found or list(ELEVENLABS_DEFAULT_MODELS)


async def stream_elevenlabs_pcm(
    text: str,
    voice_id: str,
    model_id: str,
    speed: float,
    api_key: str,
    cancel: asyncio.Event,
) -> AsyncIterator[np.ndarray]:
    """Stream raw 24 kHz float32 PCM chunks directly from ElevenLabs."""
    spoken = clean_speech_text(text)
    if not spoken or cancel.is_set():
        return
    vid = voice_id or ELEVENLABS_DEFAULT_VOICES[0].id
    clamped_speed = max(0.7, min(1.2, speed))
    payload = {
        "text": spoken,
        "model_id": model_id,
        "voice_settings": {
            "stability": 0.5,
            "similarity_boost": 0.75,
            "speed": clamped_speed,
        },
    }
    rem = b""
    try:
        async with (
            httpx.AsyncClient(
                base_url=ELEVENLABS_BASE,
                headers={"xi-api-key": api_key, "Content-Type": "application/json"},
                timeout=httpx.Timeout(12.0, connect=6.0, read=10.0),
                follow_redirects=False,
                trust_env=False,
            ) as client,
            client.stream(
                "POST",
                f"/text-to-speech/{vid}/stream",
                params={"output_format": "pcm_24000"},
                json=payload,
            ) as resp,
        ):
            if resp.status_code in {401, 403}:
                raise TtsUnavailable("ElevenLabs API key rejected. Check your key.")
            if resp.status_code != 200:
                raise TtsUnavailable(
                    f"ElevenLabs stream failed (HTTP {resp.status_code})."
                )
            async for raw in resp.aiter_bytes(4096):
                if cancel.is_set():
                    return
                buf = rem + raw
                even = len(buf) - (len(buf) % 2)
                rem = buf[even:]
                if even >= 2:
                    yield (
                        np.frombuffer(buf[:even], dtype="<i2").astype(np.float32)
                        / 32768.0
                    )
    except TtsUnavailable:
        raise
    except (httpx.HTTPError, OSError, ValueError) as exc:
        raise TtsUnavailable("ElevenLabs streaming request failed.") from exc


def resolve_elevenlabs_voice(
    requested: str, need_tamil: bool, explicit_id: str = ""
) -> str:
    custom = explicit_id.strip()
    if custom:
        return custom
    if (
        requested
        and not requested.endswith(".onnx")
        and not requested.startswith("HKEY_")
        and "\\" not in requested
        and not any(v.id == requested for v in EDGE_VOICES)
    ):
        return requested
    return "XB0fDUnXU5powFXDhCwa" if need_tamil else ELEVENLABS_DEFAULT_VOICES[0].id


def has_tamil(text: str) -> bool:
    return any("\u0b80" <= ch <= "\u0bff" for ch in text)


def clean_speech_text(text: str) -> str:
    """Strip markdown markers, code fences, and emojis so TTS reads clean prose."""
    cleaned = re.sub(r"```[\s\S]*?```", " code block ", text)
    cleaned = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", cleaned)
    cleaned = re.sub(r"[`*_~#>|]+", " ", cleaned)
    cleaned = re.sub(r"[\U0001F300-\U0001FAFF\u2600-\u27BF\uFE0F]", " ", cleaned)
    return re.sub(r"\s+", " ", cleaned).strip()


def piper_directory() -> Path:
    return user_config_path("DOT", appauthor=False) / "voices" / "piper"


def list_piper_voices(directory: Path | None = None) -> list[VoiceOption]:
    """Scan local Piper .onnx voice models accompanied by .onnx.json metadata."""
    root = directory or piper_directory()
    if not root.is_dir():
        return []
    found: list[VoiceOption] = []
    for model_path in sorted(root.glob("*.onnx")):
        config_path = Path(str(model_path) + ".json")
        if not config_path.is_file():
            continue
        lang = "en"
        try:
            meta = json.loads(config_path.read_text(encoding="utf-8"))
            code = str(meta.get("language", {}).get("code", "")).lower()
            if code.startswith("ta"):
                lang = "ta"
            elif code:
                lang = code.split("_")[0].split("-")[0]
        except (OSError, ValueError):
            if "ta_" in model_path.stem.lower() or "tamil" in model_path.stem.lower():
                lang = "ta"
        found.append(
            VoiceOption(
                id=str(model_path),
                label=f"{model_path.stem} · Piper ({lang})",
                engine="piper",
                language=lang,
                local=True,
            )
        )
    return found


def list_sapi_voices() -> list[VoiceOption]:
    """List installed offline Windows SAPI5 / pyttsx3 voices."""
    found: list[VoiceOption] = []
    try:
        speaker = win32com.client.Dispatch("SAPI.SpVoice")
        for voice in speaker.GetVoices():
            desc = str(voice.GetDescription())
            lang = "ta" if "tamil" in desc.lower() else "en"
            found.append(
                VoiceOption(
                    id=str(voice.Id),
                    label=f"{desc} · Windows SAPI ({lang})",
                    engine="pyttsx3",
                    language=lang,
                    local=True,
                )
            )
        return found
    except (pywintypes.com_error, OSError, RuntimeError, ValueError):
        found.clear()
    try:
        engine = pyttsx3.init()
        for voice in engine.getProperty("voices") or []:
            name = str(getattr(voice, "name", voice.id))
            lang = "ta" if "tamil" in name.lower() else "en"
            found.append(
                VoiceOption(
                    id=str(voice.id),
                    label=f"{name} · pyttsx3 ({lang})",
                    engine="pyttsx3",
                    language=lang,
                    local=True,
                )
            )
    except (OSError, RuntimeError, ValueError, TypeError):
        return []
    return found


def available_voices(
    network_tts: bool, elevenlabs_voices: list[VoiceOption] | None = None
) -> list[VoiceOption]:
    """Return all surfaced TTS voices across Piper, ElevenLabs, Edge TTS, and SAPI/pyttsx3."""
    voices = list_piper_voices()
    if network_tts:
        if has_elevenlabs_key():
            voices.extend(elevenlabs_voices or ELEVENLABS_DEFAULT_VOICES)
        voices.extend(EDGE_VOICES)
    voices.extend(list_sapi_voices())
    return voices


def _synthesize_piper_sync(
    text: str, model_path: str, speed: float
) -> tuple[np.ndarray, int]:
    voice = PiperVoice.load(model_path)
    cfg = SynthesisConfig(length_scale=max(0.5, min(2.0, 1.0 / speed)))
    chunks = [chunk for chunk in voice.synthesize(text, cfg)]
    if not chunks:
        raise TtsUnavailable("Piper generated empty audio.")
    audio = np.concatenate([c.audio_float_array for c in chunks]).astype(np.float32)
    return audio, int(chunks[0].sample_rate)


def _decode_mp3_pcm(mp3_bytes: bytes) -> tuple[np.ndarray, int]:
    resampler = av.AudioResampler(format="flt", layout="mono", rate=24000)
    parts: list[np.ndarray] = []
    with av.open(io.BytesIO(mp3_bytes), format="mp3", mode="r") as container:
        reader = cast(av.container.InputContainer, container)
        for frame in reader.decode(audio=0):
            for out_frame in resampler.resample(frame):
                parts.append(out_frame.to_ndarray().reshape(-1).astype(np.float32))
    for out_frame in resampler.resample(None):
        parts.append(out_frame.to_ndarray().reshape(-1).astype(np.float32))
    if not parts:
        raise TtsUnavailable("Edge TTS returned no audio frames.")
    return np.concatenate(parts), 24000


async def _synthesize_edge(
    text: str, voice_id: str, speed: float
) -> tuple[np.ndarray, int]:
    pct = round((speed - 1.0) * 100)
    rate = f"{pct:+d}%"
    comm = edge_tts.Communicate(text, voice_id, rate=rate)
    audio_bytes = bytearray()
    async for chunk in comm.stream():
        if chunk.get("type") == "audio":
            audio_bytes.extend(chunk["data"])
    if not audio_bytes:
        raise TtsUnavailable("Edge TTS returned empty audio.")
    return await asyncio.to_thread(_decode_mp3_pcm, bytes(audio_bytes))


def _synthesize_sapi_sync(
    text: str, voice_id: str, speed: float
) -> tuple[np.ndarray, int]:
    pythoncom.CoInitialize()
    try:
        stream = win32com.client.Dispatch("SAPI.SpMemoryStream")
        speaker = win32com.client.Dispatch("SAPI.SpVoice")
        if voice_id:
            for item in speaker.GetVoices():
                if str(item.Id) == voice_id or str(item.GetDescription()) == voice_id:
                    speaker.Voice = item
                    break
        speaker.Rate = max(-10, min(10, round((speed - 1.0) * 5)))
        speaker.AudioOutputStream = stream
        speaker.Speak(text)
        raw = bytes(stream.GetData())
        rate = int(stream.Format.GetWaveFormatEx().SamplesPerSec)
        if not raw:
            raise TtsUnavailable("Windows SAPI generated empty audio.")
        samples = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
        return samples, rate
    except TtsUnavailable:
        raise
    except (pywintypes.com_error, OSError, RuntimeError, ValueError):
        # Fallback to pyttsx3 file synthesis if COM SpMemoryStream is unavailable.
        with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tmp:
            wav_path = Path(tmp.name)
        try:
            engine = pyttsx3.init()
            if voice_id:
                engine.setProperty("voice", voice_id)
            engine.setProperty("rate", max(80, min(360, round(180 * speed))))
            engine.save_to_file(text, str(wav_path))
            engine.runAndWait()
            with av.open(str(wav_path), mode="r") as container:
                reader = cast(av.container.InputContainer, container)
                resampler = av.AudioResampler(format="flt", layout="mono", rate=22050)
                parts: list[np.ndarray] = []
                for frame in reader.decode(audio=0):
                    for out in resampler.resample(frame):
                        parts.append(out.to_ndarray().reshape(-1).astype(np.float32))
                for out in resampler.resample(None):
                    parts.append(out.to_ndarray().reshape(-1).astype(np.float32))
                if not parts:
                    raise TtsUnavailable("pyttsx3 generated empty audio.")
                return np.concatenate(parts), 22050
        except (OSError, RuntimeError, ValueError, TypeError) as exc:
            raise TtsUnavailable("Offline Windows TTS engine is unavailable.") from exc
        finally:
            wav_path.unlink(missing_ok=True)
    finally:
        pythoncom.CoUninitialize()


def _pick_voice(
    candidates: list[VoiceOption], requested_id: str, need_tamil: bool
) -> VoiceOption | None:
    if requested_id:
        for item in candidates:
            if item.id == requested_id:
                return item
    if need_tamil:
        for item in candidates:
            if item.language == "ta":
                return item
        return None
    return candidates[0] if candidates else None


async def synthesize(
    text: str, settings: VoiceSettings
) -> tuple[np.ndarray, int, str, str]:
    """Synthesize speech preferring Piper, then enabled Edge TTS, then pyttsx3/SAPI."""
    spoken = clean_speech_text(text) or text
    need_tamil = has_tamil(spoken) or settings.language == "ta"
    piper_voices = list_piper_voices()
    sapi_voices = list_sapi_voices()
    engine = settings.tts_engine
    requested = settings.tts_voice
    notes: list[str] = []

    def want(kind: str) -> bool:
        return engine in {"auto", kind}

    if want("piper"):
        choice = _pick_voice(piper_voices, requested, need_tamil)
        if choice:
            samples, rate = await asyncio.to_thread(
                _synthesize_piper_sync, spoken, choice.id, settings.tts_speed
            )
            return samples, rate, "piper", ""
        if engine == "piper":
            raise TtsUnavailable(
                f"No matching local Piper voice found in {piper_directory()}."
            )

    if want("elevenlabs"):
        key = await asyncio.to_thread(read_elevenlabs_key)
        if key and settings.network_tts:
            vid = resolve_elevenlabs_voice(
                requested, need_tamil, settings.elevenlabs_voice_id
            )
            model_id = (
                "eleven_multilingual_v2"
                if need_tamil and settings.elevenlabs_model == "eleven_flash_v2_5"
                else settings.elevenlabs_model
            )
            chunks: list[np.ndarray] = []
            try:
                async for pcm in stream_elevenlabs_pcm(
                    spoken,
                    vid,
                    model_id,
                    settings.tts_speed,
                    key,
                    asyncio.Event(),
                ):
                    chunks.append(pcm)
                if chunks:
                    return np.concatenate(chunks), ELEVENLABS_RATE, "elevenlabs", ""
            except TtsUnavailable:
                if engine == "elevenlabs":
                    raise
                notes.append("ElevenLabs failed; falling back.")
        elif engine == "elevenlabs":
            if not key:
                raise TtsUnavailable(
                    "Save your ElevenLabs API key in Settings -> Voice first."
                )
            raise TtsUnavailable(
                "ElevenLabs requires network speech. Enable 'Allow network speech (ElevenLabs / Edge TTS)' in Voice settings."
            )

    if want("edge"):
        if settings.network_tts:
            choice = _pick_voice(EDGE_VOICES, requested, need_tamil)
            if choice:
                try:
                    samples, rate = await _synthesize_edge(
                        spoken, choice.id, settings.tts_speed
                    )
                    return samples, rate, "edge", choice.label
                except (
                    aiohttp.ClientError,
                    OSError,
                    ValueError,
                    RuntimeError,
                    TimeoutError,
                ) as exc:
                    if engine == "edge":
                        raise TtsUnavailable(
                            "Edge TTS network request failed."
                        ) from exc
                    notes.append("Edge TTS failed; fell back to Windows SAPI.")
        elif engine == "edge":
            raise TtsUnavailable(
                "Edge TTS is a network service. Enable 'Allow network Edge TTS' in Voice settings."
            )

    if want("pyttsx3"):
        choice = _pick_voice(sapi_voices, requested, need_tamil)
        if need_tamil and not choice and sapi_voices:
            choice = sapi_voices[0]
            notes.append(
                "No offline Tamil voice installed; speaking with English SAPI fallback."
            )
        if choice or sapi_voices:
            vid = choice.id if choice else ""
            samples, rate = await asyncio.to_thread(
                _synthesize_sapi_sync, spoken, vid, settings.tts_speed
            )
            return samples, rate, "pyttsx3", " ".join(notes)

    raise TtsUnavailable(
        "No usable TTS engine or voice found. Install a Piper voice or enable Edge TTS."
    )
