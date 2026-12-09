"""Real-time bidirectional voice streaming for Gemini Live, OpenAI Realtime, and Universal Live."""

from __future__ import annotations

import asyncio
import base64
import contextlib
import json
import sqlite3
import time
from collections import deque
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any, Protocol
from urllib.parse import quote

import aiohttp
import httpx
import numpy as np
from faster_whisper import vad as whisper_vad  # type: ignore[import-untyped]

from dot.config.secrets import CredentialUnavailable, Secrets
from dot.config.settings import Settings, VoiceSettings
from dot.platform.desktop import ShellCommandError
from dot.providers.client import (
    ProviderError,
    _gemini_declaration,
    runtime_system_prompt,
)
from dot.providers.profiles import Profile
from dot.security.permissions import Blocked
from dot.voice.audio import (
    BLOCK_SAMPLES,
    SAMPLE_RATE,
    AudioUnavailable,
    DeviceLost,
    MicCapture,
    StreamingAudioPlayer,
    UtteranceTracker,
    activation_chime,
    chunk_amplitude,
    float32_to_pcm16,
    pcm16_to_float32,
    play_pcm,
    resample_pcm,
)
from dot.voice.stt import (
    ModelNotInstalled,
    extract_wake_command,
    is_model_cached,
    transcribe,
)

LIVE_OUTPUT_RATE = 24000
BLOCK_DURATION_MS = 32  # 512 samples at 16 kHz = 32 ms

GEMINI_LIVE_WS_URL = (
    "wss://generativelanguage.googleapis.com/ws/"
    "google.ai.generativelanguage.v1beta.GenerativeService.BidiGenerateContent"
)
OPENAI_REALTIME_WS_URL = "wss://api.openai.com/v1/realtime"

GEMINI_LIVE_MODELS: tuple[str, ...] = (
    "gemini-2.5-flash-native-audio-preview-12-2025",
    "gemini-2.5-flash-native-audio-preview-09-2025",
    "gemini-2.0-flash-live-001",
)
OPENAI_REALTIME_MODELS: tuple[str, ...] = (
    "gpt-realtime",
    "gpt-4o-realtime-preview",
    "gpt-4o-mini-realtime-preview",
)
GEMINI_VOICES: tuple[str, ...] = (
    "Puck",
    "Charon",
    "Kore",
    "Fenrir",
    "Aoede",
    "Zephyr",
    "Leda",
    "Orus",
)
OPENAI_VOICES: tuple[str, ...] = (
    "marin",
    "cedar",
    "alloy",
    "ash",
    "ballad",
    "coral",
    "echo",
    "sage",
    "shimmer",
    "verse",
)


class LiveVoiceError(RuntimeError):
    """Raised when a live voice WebSocket session cannot start or fails."""


@dataclass(frozen=True)
class LiveTarget:
    engine: str  # "gemini_live" | "openai_realtime" | "universal"
    profile: Profile | None
    model: str
    voice: str
    api_key: str = ""
    label: str = ""


@dataclass(frozen=True)
class LiveServerEvent:
    kind: str  # ready | audio | input_transcript | output_transcript | tool_calls | tool_cancel | interrupted | turn_complete | error
    audio: np.ndarray | None = None
    text: str = ""
    final: bool = False
    replace: bool = False
    calls: list[tuple[str, str, dict[str, Any]]] = field(default_factory=list)
    call_ids: list[str] = field(default_factory=list)


def _read_profile_api_key(profile: Profile) -> str:
    secret = Secrets().read(profile.vault_slot)
    if not secret:
        return ""
    try:
        fields = json.loads(secret.get_secret_value())
    except ValueError:
        return ""
    key = fields.get("key", "")
    return key.strip() if isinstance(key, str) else ""


def resolve_live_target(settings: Settings) -> LiveTarget:
    """Choose the best live voice backend based on user preference and saved keys."""
    cfg = settings.voice
    wanted = cfg.live_engine
    by_id = {p.id: p for p in settings.providers}
    active = by_id.get(settings.active)

    def _find_native(provider_id: str) -> tuple[Profile | None, str]:
        p = by_id.get(provider_id)
        if p is None:
            return None, ""
        return p, _read_profile_api_key(p)

    if wanted == "gemini_live":
        p, key = _find_native("gemini")
        if not key:
            raise LiveVoiceError(
                "Gemini Live requires a Google Gemini API key in Settings → Providers."
            )
        model = cfg.live_model.strip() or GEMINI_LIVE_MODELS[0]
        voice = cfg.live_voice.strip() or GEMINI_VOICES[0]
        return LiveTarget("gemini_live", p, model, voice, key, f"Gemini Live · {model}")

    if wanted == "openai_realtime":
        p, key = _find_native("openai")
        if not key:
            raise LiveVoiceError(
                "OpenAI Realtime requires an OpenAI API key in Settings → Providers."
            )
        model = cfg.live_model.strip() or OPENAI_REALTIME_MODELS[0]
        voice = cfg.live_voice.strip() or OPENAI_VOICES[0]
        return LiveTarget("openai_realtime", p, model, voice, key, f"OpenAI Realtime · {model}")

    if wanted == "auto":
        # Prefer the active provider if it natively supports real-time speech-to-speech.
        if active is not None and active.enabled and active.id in {"gemini", "openai"}:
            key = _read_profile_api_key(active)
            if key:
                if active.id == "gemini":
                    model = cfg.live_model.strip() or GEMINI_LIVE_MODELS[0]
                    voice = cfg.live_voice.strip() or GEMINI_VOICES[0]
                    return LiveTarget(
                        "gemini_live", active, model, voice, key, f"Gemini Live · {model}"
                    )
                model = cfg.live_model.strip() or OPENAI_REALTIME_MODELS[0]
                voice = cfg.live_voice.strip() or OPENAI_VOICES[0]
                return LiveTarget(
                    "openai_realtime", active, model, voice, key, f"OpenAI Realtime · {model}"
                )
        # Otherwise use any enabled native live provider with a saved API key.
        for pid in ("gemini", "openai"):
            p, key = _find_native(pid)
            if p is not None and p.enabled and key:
                if pid == "gemini":
                    model = cfg.live_model.strip() or GEMINI_LIVE_MODELS[0]
                    voice = cfg.live_voice.strip() or GEMINI_VOICES[0]
                    return LiveTarget(
                        "gemini_live", p, model, voice, key, f"Gemini Live · {model}"
                    )
                model = cfg.live_model.strip() or OPENAI_REALTIME_MODELS[0]
                voice = cfg.live_voice.strip() or OPENAI_VOICES[0]
                return LiveTarget(
                    "openai_realtime", p, model, voice, key, f"OpenAI Realtime · {model}"
                )

    model_label = f"{active.name} / {active.model}" if active and active.enabled else "Local tools"
    return LiveTarget(
        "universal",
        active if active and active.enabled else None,
        active.model if active and active.enabled else "",
        cfg.tts_voice,
        "",
        f"Live Hybrid · {model_label}",
    )


DELEGATE_TASK_SCHEMA: dict[str, Any] = {
    "type": "function",
    "function": {
        "name": "delegate_task",
        "description": (
            "Delegate ANY desktop action, computer-use GUI task, app launch, file/folder operation, "
            "shell command, web search, Gmail action, note/reminder, or memory task to DOT's Main Agent. "
            "The Main Agent has live vision screenshots, mouse/keyboard control, and full tool execution, "
            "and returns a verified report once done."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "goal": {
                    "type": "string",
                    "description": (
                        "Clear, complete description of the user's goal and what result or confirmation "
                        "to report back (e.g., 'Open WhatsApp, check Mr.HIT chat for replies, and summarize them.')."
                    ),
                },
                "context": {
                    "type": "string",
                    "description": (
                        "Optional extra context from the voice conversation (recipient, message text, paths, preferences)."
                    ),
                },
            },
            "required": ["goal"],
        },
    },
}


def live_system_instruction(language: str = "auto") -> str:
    """Build DOT's system instruction tailored for natural real-time voice chat."""
    lang_hint = ""
    if language == "ta":
        lang_hint = "- User prefers Tamil / Tanglish. Respond naturally in Tamil or Tanglish matching how they speak.\n"
    elif language == "en":
        lang_hint = "- User prefers English.\n"
    return (
        runtime_system_prompt()
        + "\n\nLIVE VOICE MODE INSTRUCTIONS:\n"
        + "- You are the real-time voice interface for Vishal ('Sir').\n"
        + "- Keep spoken responses natural, warm, concise, and conversational — avoid markdown tables, raw URLs, or code blocks unless requested.\n"
        + "- Never read punctuation, asterisks, or emojis aloud.\n"
        + lang_hint
        + "- For general conversation, explanations, or follow-up chat, reply directly in voice.\n"
        + "- For ANY task requiring computer use (GUI clicking/typing, checking the screen, WhatsApp/browser/apps), files/folders, shell commands, web search/live facts, Gmail, notes/reminders, or memory, ALWAYS call `delegate_task` with a clear, complete `goal` (and `context` if helpful). Never guess screen state or pretend an action ran without calling `delegate_task`. Once `delegate_task` returns the Main Agent's report, summarize that verified report concisely in speech."
    )


def _tool_schemas(*, allow_gui: bool, enabled: bool) -> list[dict[str, Any]]:
    del allow_gui
    if not enabled:
        return []
    return [DELEGATE_TASK_SCHEMA]


class LiveVadGate:
    """Streaming Silero VAD gate supporting 1.5-second silence turn end and echo-aware barge-in."""

    def __init__(
        self,
        *,
        silence_ms: int = 1500,
        speech_threshold: float = 0.45,
        barge_in_threshold: float = 0.55,
        start_blocks: int = 2,
        barge_in_blocks: int = 5,
        preroll_blocks: int = 12,
        max_blocks: int = 1800,
        model: Any | None = None,
    ) -> None:
        self.silence_blocks = max(1, round(silence_ms / BLOCK_DURATION_MS))
        self.speech_threshold = speech_threshold
        self.barge_in_threshold = barge_in_threshold
        self.start_blocks = max(1, start_blocks)
        self.barge_in_blocks = max(1, barge_in_blocks)
        self.max_blocks = max_blocks
        self.model = model or whisper_vad.get_vad_model()

        self.preroll: deque[np.ndarray] = deque(maxlen=preroll_blocks)
        self.barge_preroll: deque[np.ndarray] = deque(maxlen=preroll_blocks)
        self.window: deque[np.ndarray] = deque(maxlen=8)

        self.speaking = False
        self.speech_hits = 0
        self.silent_count = 0
        self.turn_blocks = 0
        self.barge_hits = 0
        self.step = 0

    def reset_turn(self) -> None:
        self.preroll.clear()
        self.barge_preroll.clear()
        self.speaking = False
        self.speech_hits = 0
        self.silent_count = 0
        self.turn_blocks = 0
        self.barge_hits = 0

    def reset_barge_in(self) -> None:
        self.barge_preroll.clear()
        self.barge_hits = 0

    def probe(self, chunk: np.ndarray, threshold: float) -> tuple[bool, float]:
        mono = np.asarray(chunk, dtype=np.float32).reshape(-1)
        rms = float(np.sqrt(np.mean(np.square(mono, dtype=np.float32)))) if len(mono) else 0.0
        self.window.append(mono)
        self.step += 1
        if self.step % 2 != 0 and len(self.window) < 4:
            return rms > 0.025, rms
        audio = np.concatenate(list(self.window))
        probs = self.model(audio, num_samples=BLOCK_SAMPLES)
        prob = float(probs[-1]) if len(probs) else 0.0
        return prob >= threshold, rms

    def feed_listening(self, chunk: np.ndarray) -> dict[str, Any]:
        """Process one 32ms chunk while listening.

        Returns dict with keys:
        - started: True on the chunk that starts a speech turn (includes `preroll` ndarray)
        - active: True while inside an active turn (chunk should stream to model)
        - ended: True when silence reached `silence_blocks` (1.5s default) or max length
        - silence_progress: float in [0.0, 1.0] showing countdown toward auto-send
        - rms: float chunk RMS
        """
        is_speech, rms = self.probe(chunk, self.speech_threshold)
        if not self.speaking:
            self.preroll.append(chunk)
            if is_speech and rms >= 0.008:
                self.speech_hits += 1
                if self.speech_hits >= self.start_blocks:
                    self.speaking = True
                    self.silent_count = 0
                    self.turn_blocks = len(self.preroll)
                    preroll_audio = np.concatenate(list(self.preroll))
                    self.preroll.clear()
                    return {
                        "started": True,
                        "preroll": preroll_audio,
                        "active": True,
                        "ended": False,
                        "silence_progress": 0.0,
                        "rms": rms,
                    }
            else:
                self.speech_hits = 0
            return {
                "started": False,
                "preroll": None,
                "active": False,
                "ended": False,
                "silence_progress": 0.0,
                "rms": rms,
            }

        self.turn_blocks += 1
        if is_speech and rms >= 0.007:
            self.silent_count = 0
        else:
            self.silent_count += 1

        progress = min(1.0, self.silent_count / self.silence_blocks)
        if self.silent_count >= self.silence_blocks or self.turn_blocks >= self.max_blocks:
            self.reset_turn()
            return {
                "started": False,
                "preroll": None,
                "active": True,
                "ended": True,
                "silence_progress": 1.0,
                "rms": rms,
            }
        return {
            "started": False,
            "preroll": None,
            "active": True,
            "ended": False,
            "silence_progress": progress,
            "rms": rms,
        }

    def feed_barge_in(self, chunk: np.ndarray, playback_amp: float) -> np.ndarray | None:
        """Detect intentional user speech while AI audio is playing."""
        self.barge_preroll.append(chunk)
        is_speech, rms = self.probe(chunk, self.barge_in_threshold)
        # Adaptive energy gate avoids false interrupts from mild speaker bleed.
        min_rms = max(0.022, playback_amp * 0.045)
        if is_speech and rms >= min_rms:
            self.barge_hits += 1
            if self.barge_hits >= self.barge_in_blocks:
                audio = np.concatenate(list(self.barge_preroll))
                self.reset_turn()
                self.speaking = True
                self.turn_blocks = len(audio) // max(1, BLOCK_SAMPLES)
                return audio
        else:
            self.barge_hits = max(0, self.barge_hits - 1)
        return None


class LiveRealtimeClient(Protocol):
    async def connect(self) -> None: ...
    async def send_activity_start(self) -> None: ...
    async def send_audio_chunk(self, chunk_16k: np.ndarray) -> None: ...
    async def send_activity_end(self) -> None: ...
    async def send_text(self, text: str) -> None: ...
    async def send_interrupt(self) -> None: ...
    async def send_tool_responses(self, responses: list[tuple[str, str, str]]) -> None: ...
    def events(self) -> AsyncIterator[LiveServerEvent]: ...
    async def close(self) -> None: ...


class GeminiLiveClient:
    """Direct WebSocket client for Gemini Multimodal Live API (`BidiGenerateContent`)."""

    def __init__(
        self,
        api_key: str,
        model: str,
        voice: str,
        tools: list[dict[str, Any]],
        system_instruction: str,
        *,
        ws_url: str = GEMINI_LIVE_WS_URL,
    ) -> None:
        self.api_key = api_key
        self.model = model if model.startswith("models/") else f"models/{model}"
        self.voice = voice or GEMINI_VOICES[0]
        self.tools = tools
        self.system_instruction = system_instruction
        self.ws_url = ws_url
        self._session: aiohttp.ClientSession | None = None
        self._ws: aiohttp.ClientWebSocketResponse | None = None

    async def connect(self) -> None:
        self._session = aiohttp.ClientSession(trust_env=False)
        try:
            self._ws = await self._session.ws_connect(
                self.ws_url,
                headers={"x-goog-api-key": self.api_key},
                heartbeat=20.0,
                timeout=aiohttp.ClientWSTimeout(ws_close=5.0),
            )
        except (aiohttp.ClientError, OSError, TimeoutError) as exc:
            await self.close()
            raise LiveVoiceError(f"Could not connect to Gemini Live: {exc}") from exc

        setup: dict[str, Any] = {
            "model": self.model,
            "generationConfig": {
                "responseModalities": ["AUDIO"],
                "speechConfig": {
                    "voiceConfig": {
                        "prebuiltVoiceConfig": {"voiceName": self.voice}
                    }
                },
            },
            "systemInstruction": {"parts": [{"text": self.system_instruction}]},
            "inputAudioTranscription": {},
            "outputAudioTranscription": {},
            "realtimeInputConfig": {
                "automaticActivityDetection": {"disabled": True}
            },
        }
        if self.tools:
            setup["tools"] = [
                {
                    "functionDeclarations": [
                        _gemini_declaration(t["function"]) for t in self.tools
                    ]
                }
            ]
        await self._send_json({"setup": setup})

    async def _send_json(self, payload: dict[str, Any]) -> None:
        if self._ws is None or self._ws.closed:
            return
        await self._ws.send_str(json.dumps(payload, ensure_ascii=False))

    async def send_activity_start(self) -> None:
        await self._send_json({"realtimeInput": {"activityStart": {}}})

    async def send_audio_chunk(self, chunk_16k: np.ndarray) -> None:
        pcm = float32_to_pcm16(chunk_16k)
        if not pcm:
            return
        await self._send_json(
            {
                "realtimeInput": {
                    "audio": {
                        "mimeType": f"audio/pcm;rate={SAMPLE_RATE}",
                        "data": base64.b64encode(pcm).decode("ascii"),
                    }
                }
            }
        )

    async def send_activity_end(self) -> None:
        await self._send_json({"realtimeInput": {"activityEnd": {}}})

    async def send_text(self, text: str) -> None:
        cleaned = text.strip()
        if not cleaned:
            return
        await self._send_json(
            {
                "clientContent": {
                    "turns": [{"role": "user", "parts": [{"text": cleaned}]}],
                    "turnComplete": True,
                }
            }
        )

    async def send_interrupt(self) -> None:
        await self.send_activity_start()

    async def send_tool_responses(self, responses: list[tuple[str, str, str]]) -> None:
        if not responses:
            return
        await self._send_json(
            {
                "toolResponse": {
                    "functionResponses": [
                        {
                            "id": call_id,
                            "name": name,
                            "response": {"output": output},
                        }
                        for call_id, name, output in responses
                    ]
                }
            }
        )

    @staticmethod
    def parse_message(data: dict[str, Any]) -> list[LiveServerEvent]:
        events: list[LiveServerEvent] = []
        if "error" in data:
            err = data["error"]
            msg = err.get("message") if isinstance(err, dict) else str(err)
            events.append(LiveServerEvent("error", text=str(msg or "Gemini Live error.")))
            return events
        if "setupComplete" in data:
            events.append(LiveServerEvent("ready"))
        if server := data.get("serverContent"):
            if server.get("interrupted"):
                events.append(LiveServerEvent("interrupted"))
            if inp := server.get("inputTranscription"):
                txt = str(inp.get("text", ""))
                if txt:
                    events.append(
                        LiveServerEvent(
                            "input_transcript",
                            text=txt,
                            final=bool(inp.get("finished", False)),
                        )
                    )
            if outp := server.get("outputTranscription"):
                txt = str(outp.get("text", ""))
                if txt:
                    events.append(
                        LiveServerEvent(
                            "output_transcript",
                            text=txt,
                            final=bool(outp.get("finished", False)),
                        )
                    )
            if turn := server.get("modelTurn"):
                for part in turn.get("parts", []):
                    inline = part.get("inlineData") or {}
                    mime = str(inline.get("mimeType", "")).lower()
                    b64 = inline.get("data", "")
                    if mime.startswith("audio/pcm") and b64:
                        raw = base64.b64decode(b64)
                        samples = pcm16_to_float32(raw)
                        if "rate=" in mime:
                            try:
                                src_rate = int(mime.split("rate=")[1].split(";")[0])
                                if src_rate > 0 and src_rate != LIVE_OUTPUT_RATE:
                                    samples = resample_pcm(samples, src_rate, LIVE_OUTPUT_RATE)
                            except ValueError:
                                pass
                        if len(samples):
                            events.append(LiveServerEvent("audio", audio=samples))
            if server.get("turnComplete"):
                events.append(LiveServerEvent("turn_complete"))
        if tc := data.get("toolCall"):
            calls: list[tuple[str, str, dict[str, Any]]] = []
            for idx, fn in enumerate(tc.get("functionCalls", [])):
                name = str(fn.get("name", ""))
                cid = str(fn.get("id", f"gemini-call-{idx}"))
                args = fn.get("args") or {}
                if name and isinstance(args, dict):
                    calls.append((cid, name, args))
            if calls:
                events.append(LiveServerEvent("tool_calls", calls=calls))
        if cancel := data.get("toolCallCancellation"):
            ids = [str(x) for x in cancel.get("ids", [])]
            if ids:
                events.append(LiveServerEvent("tool_cancel", call_ids=ids))
        return events

    async def events(self) -> AsyncIterator[LiveServerEvent]:
        if self._ws is None:
            return
        async for msg in self._ws:
            if msg.type in (aiohttp.WSMsgType.TEXT, aiohttp.WSMsgType.BINARY):
                raw = msg.data.decode("utf-8", errors="replace") if isinstance(msg.data, bytes) else msg.data
                try:
                    data = json.loads(raw)
                except ValueError:
                    continue
                if isinstance(data, dict):
                    for ev in self.parse_message(data):
                        yield ev
            elif msg.type == aiohttp.WSMsgType.ERROR:
                yield LiveServerEvent("error", text="Gemini Live WebSocket error.")
                return
            elif msg.type in (aiohttp.WSMsgType.CLOSE, aiohttp.WSMsgType.CLOSED):
                code = self._ws.close_code
                reason = msg.extra or ""
                if code and code != 1000:
                    yield LiveServerEvent(
                        "error",
                        text=f"Gemini Live closed ({code}{': ' + reason if reason else ''}).",
                    )
                return

    async def close(self) -> None:
        if self._ws is not None and not self._ws.closed:
            with contextlib.suppress(aiohttp.ClientError, OSError):
                await self._ws.close()
        self._ws = None
        if self._session is not None and not self._session.closed:
            with contextlib.suppress(aiohttp.ClientError, OSError):
                await self._session.close()
        self._session = None


class OpenAIRealtimeClient:
    """Direct WebSocket client for OpenAI Realtime API (`wss://api.openai.com/v1/realtime`)."""

    def __init__(
        self,
        api_key: str,
        model: str,
        voice: str,
        tools: list[dict[str, Any]],
        system_instruction: str,
        *,
        ws_url: str = OPENAI_REALTIME_WS_URL,
    ) -> None:
        self.api_key = api_key
        self.model = model or OPENAI_REALTIME_MODELS[0]
        self.voice = voice or OPENAI_VOICES[0]
        self.tools = tools
        self.system_instruction = system_instruction
        self.ws_url = ws_url
        self.is_beta = "preview" in self.model.lower()
        self._session: aiohttp.ClientSession | None = None
        self._ws: aiohttp.ClientWebSocketResponse | None = None
        self._pending_calls: list[tuple[str, str, dict[str, Any]]] = []

    async def connect(self) -> None:
        self._session = aiohttp.ClientSession(trust_env=False)
        headers = {"Authorization": f"Bearer {self.api_key}"}
        if self.is_beta:
            headers["OpenAI-Beta"] = "realtime=v1"
        url = f"{self.ws_url}?model={quote(self.model, safe='')}"
        try:
            self._ws = await self._session.ws_connect(
                url,
                headers=headers,
                heartbeat=20.0,
                timeout=aiohttp.ClientWSTimeout(ws_close=5.0),
            )
        except (aiohttp.ClientError, OSError, TimeoutError) as exc:
            await self.close()
            raise LiveVoiceError(f"Could not connect to OpenAI Realtime: {exc}") from exc

        rt_tools = [
            {
                "type": "function",
                "name": t["function"]["name"],
                "description": t["function"].get("description", ""),
                "parameters": t["function"]["parameters"],
            }
            for t in self.tools
        ]
        if self.is_beta:
            session_cfg: dict[str, Any] = {
                "modalities": ["audio", "text"],
                "instructions": self.system_instruction,
                "voice": self.voice,
                "input_audio_format": "pcm16",
                "output_audio_format": "pcm16",
                "input_audio_transcription": {"model": "gpt-4o-mini-transcribe"},
                "turn_detection": None,
                "tool_choice": "auto",
            }
        else:
            session_cfg = {
                "type": "realtime",
                "output_modalities": ["audio"],
                "instructions": self.system_instruction,
                "audio": {
                    "input": {
                        "format": {"type": "audio/pcm", "rate": LIVE_OUTPUT_RATE},
                        "transcription": {"model": "gpt-4o-mini-transcribe"},
                        "turn_detection": None,
                    },
                    "output": {
                        "format": {"type": "audio/pcm", "rate": LIVE_OUTPUT_RATE},
                        "voice": self.voice,
                    },
                },
                "tool_choice": "auto",
            }
        if rt_tools:
            session_cfg["tools"] = rt_tools
        await self._send_json({"type": "session.update", "session": session_cfg})

    async def _send_json(self, payload: dict[str, Any]) -> None:
        if self._ws is None or self._ws.closed:
            return
        await self._ws.send_str(json.dumps(payload, ensure_ascii=False))

    async def send_activity_start(self) -> None:
        await self._send_json({"type": "input_audio_buffer.clear"})

    async def send_audio_chunk(self, chunk_16k: np.ndarray) -> None:
        resampled = resample_pcm(chunk_16k, SAMPLE_RATE, LIVE_OUTPUT_RATE)
        pcm = float32_to_pcm16(resampled)
        if not pcm:
            return
        await self._send_json(
            {
                "type": "input_audio_buffer.append",
                "audio": base64.b64encode(pcm).decode("ascii"),
            }
        )

    async def send_activity_end(self) -> None:
        await self._send_json({"type": "input_audio_buffer.commit"})
        await self._send_json({"type": "response.create"})

    async def send_text(self, text: str) -> None:
        cleaned = text.strip()
        if not cleaned:
            return
        await self._send_json(
            {
                "type": "conversation.item.create",
                "item": {
                    "type": "message",
                    "role": "user",
                    "content": [{"type": "input_text", "text": cleaned}],
                },
            }
        )
        await self._send_json({"type": "response.create"})

    async def send_interrupt(self) -> None:
        await self._send_json({"type": "response.cancel"})
        if not self.is_beta:
            await self._send_json({"type": "output_audio_buffer.clear"})
        await self._send_json({"type": "input_audio_buffer.clear"})

    async def send_tool_responses(self, responses: list[tuple[str, str, str]]) -> None:
        if not responses:
            return
        for call_id, _name, output in responses:
            await self._send_json(
                {
                    "type": "conversation.item.create",
                    "item": {
                        "type": "function_call_output",
                        "call_id": call_id,
                        "output": output,
                    },
                }
            )
        await self._send_json({"type": "response.create"})

    def parse_message(self, data: dict[str, Any]) -> list[LiveServerEvent]:
        events: list[LiveServerEvent] = []
        typ = str(data.get("type", ""))
        if typ == "error":
            err = data.get("error") or {}
            msg = err.get("message") if isinstance(err, dict) else str(err)
            code = err.get("code") if isinstance(err, dict) else ""
            # Cancellation when no response is active is benign during rapid barge-in.
            if code == "response_cancel_not_active":
                return []
            events.append(LiveServerEvent("error", text=str(msg or "OpenAI Realtime error.")))
            return events
        if typ in {"session.updated", "session.created"}:
            if typ == "session.updated":
                events.append(LiveServerEvent("ready"))
            return events
        if typ in {"response.output_audio.delta", "response.audio.delta"}:
            b64 = data.get("delta", "")
            if isinstance(b64, str) and b64:
                samples = pcm16_to_float32(base64.b64decode(b64))
                if len(samples):
                    events.append(LiveServerEvent("audio", audio=samples))
            return events
        if typ in {"response.output_audio_transcript.delta", "response.audio_transcript.delta"}:
            delta = str(data.get("delta", ""))
            if delta:
                events.append(LiveServerEvent("output_transcript", text=delta, final=False))
            return events
        if typ in {"response.output_audio_transcript.done", "response.audio_transcript.done"}:
            events.append(LiveServerEvent("output_transcript", text="", final=True))
            return events
        if typ == "conversation.item.input_audio_transcription.delta":
            delta = str(data.get("delta", ""))
            if delta:
                events.append(LiveServerEvent("input_transcript", text=delta, final=False))
            return events
        if typ == "conversation.item.input_audio_transcription.completed":
            transcript = str(data.get("transcript", ""))
            if transcript:
                events.append(
                    LiveServerEvent(
                        "input_transcript", text=transcript, final=True, replace=True
                    )
                )
            return events
        if typ == "response.function_call_arguments.done":
            name = str(data.get("name", ""))
            cid = str(data.get("call_id", ""))
            raw_args = str(data.get("arguments", "") or "{}")
            try:
                args = json.loads(raw_args)
            except ValueError:
                args = {}
            if name and cid and isinstance(args, dict):
                self._pending_calls.append((cid, name, args))
            return events
        if typ == "response.done":
            if self._pending_calls:
                batch = list(self._pending_calls)
                self._pending_calls.clear()
                events.append(LiveServerEvent("tool_calls", calls=batch))
            else:
                resp = data.get("response") or {}
                if resp.get("status") == "cancelled":
                    events.append(LiveServerEvent("interrupted"))
                else:
                    events.append(LiveServerEvent("turn_complete"))
            return events
        return events

    async def events(self) -> AsyncIterator[LiveServerEvent]:
        if self._ws is None:
            return
        async for msg in self._ws:
            if msg.type in (aiohttp.WSMsgType.TEXT, aiohttp.WSMsgType.BINARY):
                raw = msg.data.decode("utf-8", errors="replace") if isinstance(msg.data, bytes) else msg.data
                try:
                    data = json.loads(raw)
                except ValueError:
                    continue
                if isinstance(data, dict):
                    for ev in self.parse_message(data):
                        yield ev
            elif msg.type == aiohttp.WSMsgType.ERROR:
                yield LiveServerEvent("error", text="OpenAI Realtime WebSocket error.")
                return
            elif msg.type in (aiohttp.WSMsgType.CLOSE, aiohttp.WSMsgType.CLOSED):
                code = self._ws.close_code
                reason = msg.extra or ""
                if code and code != 1000:
                    yield LiveServerEvent(
                        "error",
                        text=f"OpenAI Realtime closed ({code}{': ' + reason if reason else ''}).",
                    )
                return

    async def close(self) -> None:
        if self._ws is not None and not self._ws.closed:
            with contextlib.suppress(aiohttp.ClientError, OSError):
                await self._ws.close()
        self._ws = None
        if self._session is not None and not self._session.closed:
            with contextlib.suppress(aiohttp.ClientError, OSError):
                await self._session.close()
        self._session = None


@dataclass
class LiveCallbacks:
    on_state: Callable[[str], None]
    on_amplitude: Callable[[float], None]
    on_silence_progress: Callable[[float], None]
    on_transcript: Callable[[str, str, bool], None]  # role, text, final
    on_tool: Callable[[str, str, str], None]  # phase, name, detail
    on_status: Callable[[str], None]
    on_error: Callable[[str], None]
    on_ended: Callable[[], None]
    execute_tool: Callable[[str, dict[str, Any]], Awaitable[str]]
    run_universal_turn: Callable[[str, asyncio.Event, Callable[[str], Awaitable[None]]], Awaitable[str]] | None = None
    save_turn: Callable[[str, str, str], None] | None = None


class LiveVoiceSession:
    """Manages an active ChatGPT-like live voice call with wake word, 1.5s silence, barge-in, and tools."""

    def __init__(
        self,
        target: LiveTarget,
        voice_settings: VoiceSettings,
        callbacks: LiveCallbacks,
        *,
        allow_gui: bool = False,
        full_duplex: bool = True,
        wake_standby: bool = False,
    ) -> None:
        self.target = target
        self.voice_settings = voice_settings
        self.cb = callbacks
        self.allow_gui = allow_gui
        self.full_duplex = full_duplex
        self.wake_standby = wake_standby

        self.state = "Standby" if wake_standby else "Listening"
        self.muted = False
        self.stopped = asyncio.Event()
        self._mic_unpaused = asyncio.Event()
        self._mic_unpaused.set()
        self.client: LiveRealtimeClient | None = None
        self.capture: MicCapture | None = None
        self.player: StreamingAudioPlayer | None = None
        self.play_cancel = asyncio.Event()
        self.playback_grace_until = 0.0
        self._thinking_since = 0.0
        self.vad_gate: LiveVadGate | None = None
        self.tool_running = False
        self._delegated_turn = False
        self.user_turn_buf = ""
        self.assistant_turn_buf = ""
        self._client_ready = asyncio.Event()
        self._receive_task: asyncio.Task[None] | None = None
        self._tool_task: asyncio.Task[None] | None = None
        self._cancelled_tool_ids: set[str] = set()
        self._playback_wait_task: asyncio.Task[None] | None = None
        self._universal_turn_task: asyncio.Task[None] | None = None
        self._bg_tasks: set[asyncio.Task[None]] = set()

    def _set_state(self, state: str) -> None:
        if state == "Thinking":
            self._thinking_since = time.monotonic()
        if self.state != state:
            self.state = state
            self.cb.on_state(state)

    async def _pause_mic_for_output(self) -> None:
        """Close Bluetooth HFP mic briefly before speaker output so Windows enables A2DP."""
        if self.full_duplex:
            return
        was_unpaused = self._mic_unpaused.is_set()
        self._mic_unpaused.clear()
        if self.capture is not None:
            self.capture.close()
            self.capture = None
        if was_unpaused:
            await asyncio.sleep(0.22)

    def _resume_mic_after_output(self) -> None:
        if not self._mic_unpaused.is_set():
            self._mic_unpaused.set()

    def set_muted(self, muted: bool) -> None:
        self.muted = muted
        if muted:
            if self.vad_gate is not None:
                self.vad_gate.reset_turn()
            self.cb.on_silence_progress(0.0)
            self.cb.on_amplitude(0.0)
            self.cb.on_status("Microphone muted.")
        else:
            self.cb.on_status(
                "Listening..." if self.state == "Listening" else "Microphone unmuted."
            )

    def interrupt(self) -> None:
        """Stop current AI speech immediately and resume listening."""
        self.play_cancel.set()
        if self.player is not None:
            self.player.clear()
            self.player.close()
            self.player = None
        if self._playback_wait_task and not self._playback_wait_task.done():
            self._playback_wait_task.cancel()
        if self._tool_task and not self._tool_task.done():
            self._tool_task.cancel()
        for bg in list(self._bg_tasks):
            bg.cancel()
        if self._universal_turn_task and not self._universal_turn_task.done():
            self._universal_turn_task.cancel()
        self.cb.on_amplitude(0.0)
        self._resume_mic_after_output()
        if self.client is not None:
            task = asyncio.create_task(self.client.send_interrupt())
            self._bg_tasks.add(task)
            task.add_done_callback(self._bg_tasks.discard)
        if self.vad_gate is not None:
            self.vad_gate.reset_turn()
        self._set_state("Listening")
        self.cb.on_status("Interrupted — listening...")

    async def send_text(self, text: str) -> None:
        cleaned = text.strip()
        if not cleaned or self.stopped.is_set():
            return
        if self.state == "Standby":
            await self._activate_from_standby(cleaned)
            return
        if self.state == "Speaking":
            self.interrupt()
        self.user_turn_buf = cleaned
        self.cb.on_transcript("user", cleaned, True)
        self._set_state("Thinking")
        if self.client is not None:
            await self._client_ready.wait()
            await self.client.send_text(cleaned)
        elif self.target.engine == "universal":
            await self._launch_universal_turn(cleaned)

    def _build_client(self) -> LiveRealtimeClient:
        tools = _tool_schemas(
            allow_gui=self.allow_gui, enabled=self.voice_settings.live_tools
        )
        sys_inst = live_system_instruction(self.voice_settings.language)
        if self.target.engine == "gemini_live":
            return GeminiLiveClient(
                self.target.api_key,
                self.target.model,
                self.target.voice,
                tools,
                sys_inst,
            )
        if self.target.engine == "openai_realtime":
            return OpenAIRealtimeClient(
                self.target.api_key,
                self.target.model,
                self.target.voice,
                tools,
                sys_inst,
            )
        raise LiveVoiceError("No native realtime client for universal mode.")

    async def _ensure_connected(self) -> None:
        if self.target.engine == "universal" or self.client is not None:
            self._client_ready.set()
            return
        self._client_ready.clear()
        client = self._build_client()
        self.cb.on_status(f"Connecting to {self.target.label}...")
        await client.connect()
        self.client = client
        self._receive_task = asyncio.create_task(self._receive_loop(client))
        try:
            await asyncio.wait_for(self._client_ready.wait(), timeout=12.0)
        except TimeoutError as exc:
            await client.close()
            self.client = None
            raise LiveVoiceError(
                f"{self.target.label} did not respond to session setup."
            ) from exc

    async def _play_wake_chime(self) -> None:
        try:
            await self._pause_mic_for_output()
            chime = activation_chime(LIVE_OUTPUT_RATE)
            await play_pcm(
                chime,
                LIVE_OUTPUT_RATE,
                self.voice_settings.output_device,
                asyncio.Event(),
                lambda _amp: None,
            )
        except (AudioUnavailable, DeviceLost):
            pass
        finally:
            self._resume_mic_after_output()

    async def _activate_from_standby(self, inline_command: str = "") -> None:
        await self._play_wake_chime()
        self.wake_standby = False
        await self._ensure_connected()
        if inline_command:
            self.user_turn_buf = inline_command
            self.cb.on_transcript("user", inline_command, True)
            self._set_state("Thinking")
            self.cb.on_status(f"Activated — heard: {inline_command[:50]}")
            if self.client is not None:
                await self.client.send_text(inline_command)
            elif self.target.engine == "universal":
                await self._launch_universal_turn(inline_command)
        else:
            self._set_state("Listening")
            self.cb.on_status("Activated — listening...")

    async def run(self) -> None:
        cfg = self.voice_settings
        self.vad_gate = LiveVadGate(silence_ms=cfg.silence_timeout_ms)
        wake_tracker = UtteranceTracker(silence_blocks=16)

        try:
            if not self.wake_standby:
                await self._ensure_connected()
                self._set_state("Listening")
                self.cb.on_status(f"Live ready ({self.target.label}) — speak anytime.")
            else:
                self._set_state("Standby")
                self.cb.on_status(f"Standby — say '{cfg.wake_phrase}' to activate.")

            loop = asyncio.get_running_loop()
            cap = MicCapture(cfg.input_device)
            self.capture = cap
            cap.start(loop)

            in_active_speech = False
            universal_audio: list[np.ndarray] = []

            while not self.stopped.is_set():
                if not self._mic_unpaused.is_set():
                    if cap is not None:
                        cap.close()
                        if self.capture is cap:
                            self.capture = None
                    self.cb.on_amplitude(0.0)
                    await self._mic_unpaused.wait()
                    if self.stopped.is_set():
                        break
                    cap = MicCapture(cfg.input_device)
                    self.capture = cap
                    cap.start(loop)
                    continue
                try:
                    chunk = await asyncio.wait_for(cap.read(), 0.1)
                except TimeoutError:
                    if (
                        self.state == "Thinking"
                        and not self.tool_running
                        and self._thinking_since
                        and time.monotonic() - self._thinking_since > 20.0
                    ):
                        if self.vad_gate is not None:
                            self.vad_gate.reset_turn()
                        self._set_state("Listening")
                        self.cb.on_status("Listening...")
                    continue
                except DeviceLost:
                    if self.stopped.is_set():
                        break
                    if not self._mic_unpaused.is_set():
                        continue
                    self.cb.on_status("Microphone reconnecting...")
                    cap.close()
                    await asyncio.sleep(0.4)
                    cap = MicCapture(cfg.input_device)
                    self.capture = cap
                    cap.start(loop)
                    continue

                if self.muted:
                    continue

                if self.state == "Standby":
                    self.cb.on_amplitude(chunk_amplitude(chunk))
                    utterance = wake_tracker.feed(chunk)
                    if utterance is None:
                        continue
                    if not is_model_cached(cfg.stt_model):
                        self.cb.on_error(
                            f"Whisper '{cfg.stt_model}' is required for '{cfg.wake_phrase}' wake standby."
                        )
                        return
                    try:
                        res = await transcribe(
                            utterance,
                            model_size=cfg.stt_model,
                            language=cfg.language,
                            allow_download=False,
                        )
                    except (ModelNotInstalled, OSError, RuntimeError, ValueError):
                        continue
                    matched, cmd = extract_wake_command(res.text)
                    if matched:
                        await self._activate_from_standby(cmd)
                    elif res.text:
                        self.cb.on_status(
                            f"Waiting for '{cfg.wake_phrase}' (heard: {res.text[:35]})"
                        )
                    continue

                if self.state == "Speaking":
                    if (
                        cfg.barge_in
                        and self.full_duplex
                        and time.monotonic() >= self.playback_grace_until
                    ):
                        playback_amp = self.player.current_amplitude if self.player else 0.0
                        interrupt_audio = self.vad_gate.feed_barge_in(chunk, playback_amp)
                        if interrupt_audio is not None:
                            self.interrupt()
                            in_active_speech = True
                            if self.client is not None:
                                await self.client.send_activity_start()
                                await self.client.send_audio_chunk(interrupt_audio)
                            else:
                                universal_audio = [interrupt_audio]
                    continue

                if self.state != "Listening" or self.tool_running:
                    continue

                res_vad = self.vad_gate.feed_listening(chunk)
                self.cb.on_amplitude(chunk_amplitude(chunk))
                self.cb.on_silence_progress(float(res_vad["silence_progress"]))

                if res_vad["started"]:
                    in_active_speech = True
                    self.cb.on_status("Listening...")
                    preroll = res_vad["preroll"]
                    if self.client is not None:
                        await self.client.send_activity_start()
                        if preroll is not None and len(preroll):
                            await self.client.send_audio_chunk(preroll)
                    elif preroll is not None and len(preroll):
                        universal_audio = [preroll]
                elif in_active_speech and res_vad["active"]:
                    if res_vad["silence_progress"] > 0.25 and not res_vad["ended"]:
                        rem = max(0.0, (1.0 - res_vad["silence_progress"]) * (cfg.silence_timeout_ms / 1000.0))
                        self.cb.on_status(f"Pause detected · sending in {rem:.1f}s")
                    elif res_vad["silence_progress"] == 0.0 and not res_vad["ended"]:
                        self.cb.on_status("Listening...")

                    if self.client is not None:
                        await self.client.send_audio_chunk(chunk)
                    else:
                        universal_audio.append(chunk)

                if res_vad["ended"] and in_active_speech:
                    in_active_speech = False
                    self.cb.on_silence_progress(0.0)
                    self.cb.on_amplitude(0.0)
                    self._set_state("Thinking")
                    self.cb.on_status("Sending turn to model...")
                    if self.client is not None:
                        await self.client.send_activity_end()
                    else:
                        audio_buf = (
                            np.concatenate(universal_audio)
                            if universal_audio
                            else np.empty(0, dtype=np.float32)
                        )
                        universal_audio.clear()
                        await self._handle_universal_audio(audio_buf)

        except asyncio.CancelledError:
            return
        except (LiveVoiceError, AudioUnavailable) as exc:
            self.cb.on_error(str(exc))
        finally:
            await self.shutdown()

    async def _handle_universal_audio(self, audio: np.ndarray) -> None:
        if len(audio) < 3200:
            self._set_state("Listening")
            self.cb.on_status("Listening...")
            return
        cfg = self.voice_settings
        if not is_model_cached(cfg.stt_model):
            self.cb.on_error(
                f"Whisper '{cfg.stt_model}' is not downloaded for Universal Live mode."
            )
            return
        try:
            res = await transcribe(
                audio,
                model_size=cfg.stt_model,
                language=cfg.language,
                allow_download=False,
            )
        except (ModelNotInstalled, OSError, RuntimeError, ValueError):
            self._set_state("Listening")
            return
        text = res.text.strip()
        if not text:
            self._set_state("Listening")
            self.cb.on_status("Listening...")
            return
        self.user_turn_buf = text
        self.cb.on_transcript("user", text, True)
        await self._launch_universal_turn(text)

    async def _launch_universal_turn(self, text: str) -> None:
        if not self.cb.run_universal_turn:
            self._set_state("Listening")
            return
        if self._universal_turn_task and not self._universal_turn_task.done():
            self._universal_turn_task.cancel()
        self.play_cancel = asyncio.Event()
        cancel = self.play_cancel

        async def speak_piece(piece: str) -> None:
            if cancel.is_set() or self.stopped.is_set():
                return
            self._set_state("Speaking")
            self.playback_grace_until = time.monotonic() + 0.25
            self.cb.on_status("Speaking — talk anytime to interrupt")

        self._universal_turn_task = asyncio.create_task(
            self._run_universal_worker(text, cancel, speak_piece)
        )

    async def push_universal_audio(self, samples: np.ndarray, sample_rate: int = LIVE_OUTPUT_RATE) -> None:
        """Push synthesized 24kHz (or resampled) PCM into the shared live player."""
        if self.stopped.is_set() or self.play_cancel.is_set() or len(samples) == 0:
            return
        pcm = (
            resample_pcm(samples, sample_rate, LIVE_OUTPUT_RATE)
            if sample_rate != LIVE_OUTPUT_RATE
            else samples
        )
        player = await self._ensure_player()
        if self.state != "Speaking":
            self._set_state("Speaking")
            self.cb.on_status("Speaking — talk anytime to interrupt")
        player.push(pcm)

    async def finish_universal_audio(self) -> None:
        if self.player is not None and not self.play_cancel.is_set():
            await self._finish_playback_and_listen()

    async def _run_universal_worker(
        self,
        text: str,
        cancel: asyncio.Event,
        speak_piece: Callable[[str], Awaitable[None]],
    ) -> None:
        assert self.cb.run_universal_turn is not None
        try:
            reply = await self.cb.run_universal_turn(text, cancel, speak_piece)
            if reply and not cancel.is_set():
                self.assistant_turn_buf = reply
                self.cb.on_transcript("assistant", reply, True)
                self._flush_saved_turn()
            await self.finish_universal_audio()
        except asyncio.CancelledError:
            return
        finally:
            if not self.stopped.is_set() and not cancel.is_set() and self.player is None:
                if self.vad_gate is not None:
                    self.vad_gate.reset_turn()
                self._set_state("Listening")
                self.cb.on_status("Listening...")

    async def _ensure_player(self) -> StreamingAudioPlayer:
        if self.player is None or self.play_cancel.is_set() or self.player.finished:
            if self.player is not None:
                self.player.close()
                self.player = None
            await self._pause_mic_for_output()
            self.play_cancel = asyncio.Event()
            p = StreamingAudioPlayer(
                LIVE_OUTPUT_RATE,
                self.voice_settings.output_device,
                self.play_cancel,
                self.cb.on_amplitude,
                latency="high" if not self.full_duplex else "low",
            )
            p.start(asyncio.get_running_loop())
            self.player = p
            self.playback_grace_until = time.monotonic() + 0.25
            if self.vad_gate is not None:
                self.vad_gate.reset_barge_in()
        return self.player

    async def _finish_playback_and_listen(self) -> None:
        p = self.player
        if p is not None:
            p.finish()
            await p.wait_finished()
            if self.player is p:
                self.player = None
        self.cb.on_amplitude(0.0)
        self._resume_mic_after_output()
        if not self.stopped.is_set() and not self.play_cancel.is_set() and not self.tool_running:
            if self.vad_gate is not None:
                self.vad_gate.reset_turn()
            self._set_state("Listening")
            self.cb.on_status("Listening...")

    async def _receive_loop(self, client: LiveRealtimeClient) -> None:
        try:
            async for ev in client.events():
                if self.stopped.is_set():
                    break
                if ev.kind == "ready":
                    self._client_ready.set()
                elif ev.kind == "audio" and ev.audio is not None:
                    if self._playback_wait_task and not self._playback_wait_task.done():
                        self._playback_wait_task.cancel()
                    try:
                        player = await self._ensure_player()
                        if self.state != "Speaking":
                            self._set_state("Speaking")
                            self.cb.on_status("Speaking — talk anytime to interrupt")
                        player.push(ev.audio)
                    except (AudioUnavailable, DeviceLost) as exc:
                        self.cb.on_error(str(exc))
                        break
                elif ev.kind == "input_transcript":
                    if ev.replace:
                        self.user_turn_buf = ev.text
                    else:
                        self.user_turn_buf += ev.text
                    self.cb.on_transcript("user", self.user_turn_buf, ev.final)
                elif ev.kind == "output_transcript":
                    if ev.text:
                        self.assistant_turn_buf += ev.text
                        self.cb.on_transcript("assistant", self.assistant_turn_buf, ev.final)
                    elif ev.final and self.assistant_turn_buf:
                        self.cb.on_transcript("assistant", self.assistant_turn_buf, True)
                elif ev.kind == "tool_calls":
                    if self.user_turn_buf.strip():
                        self.cb.on_transcript("user", self.user_turn_buf.strip(), True)
                    self._tool_task = asyncio.create_task(
                        self._handle_tool_calls(client, ev.calls)
                    )
                elif ev.kind == "tool_cancel":
                    self._cancelled_tool_ids.update(ev.call_ids)
                    if self._tool_task and not self._tool_task.done():
                        self._tool_task.cancel()
                elif ev.kind == "interrupted":
                    self.play_cancel.set()
                    if self.player is not None:
                        self.player.clear()
                        self.player.close()
                        self.player = None
                    self._resume_mic_after_output()
                    self._flush_saved_turn()
                    if self.vad_gate is not None:
                        self.vad_gate.reset_turn()
                    self._set_state("Listening")
                    self.cb.on_status("Listening...")
                elif ev.kind == "turn_complete":
                    self._flush_saved_turn()
                    if self.player is not None:
                        self._playback_wait_task = asyncio.create_task(
                            self._finish_playback_and_listen()
                        )
                    elif not self.tool_running:
                        if self.vad_gate is not None:
                            self.vad_gate.reset_turn()
                        self._set_state("Listening")
                        self.cb.on_status("Listening...")
                elif ev.kind == "error":
                    self.cb.on_error(ev.text)
                    break
        except asyncio.CancelledError:
            return
        except (aiohttp.ClientError, OSError, ValueError) as exc:
            if not self.stopped.is_set():
                self.cb.on_error(f"Live connection lost: {exc}")

    def _flush_saved_turn(self) -> None:
        user_txt = self.user_turn_buf.strip()
        assistant_txt = self.assistant_turn_buf.strip()
        if user_txt:
            self.cb.on_transcript("user", user_txt, True)
        if assistant_txt:
            self.cb.on_transcript("assistant", assistant_txt, True)
        if (
            self.cb.save_turn is not None
            and not self._delegated_turn
            and user_txt
            and assistant_txt
        ):
            self.cb.save_turn(user_txt, self.target.label, assistant_txt)
        self._delegated_turn = False
        self.user_turn_buf = ""
        self.assistant_turn_buf = ""

    async def _handle_tool_calls(
        self,
        client: LiveRealtimeClient,
        calls: list[tuple[str, str, dict[str, Any]]],
    ) -> None:
        self.tool_running = True
        self._set_state("Thinking")
        responses: list[tuple[str, str, str]] = []
        try:
            for call_id, name, args in calls:
                if self.stopped.is_set() or call_id in self._cancelled_tool_ids:
                    continue
                self.cb.on_tool("running", name, json.dumps(args, ensure_ascii=False)[:140])
                self.cb.on_status(f"Running tool: {name}...")
                try:
                    output = await self.cb.execute_tool(name, args)
                    if call_id in self._cancelled_tool_ids:
                        continue
                    if name == "delegate_task":
                        self._delegated_turn = True
                    self.cb.on_tool("done", name, output[:140])
                    responses.append((call_id, name, output[:8000]))
                except (
                    Blocked,
                    CredentialUnavailable,
                    ShellCommandError,
                    ProviderError,
                    httpx.HTTPError,
                    sqlite3.Error,
                    OSError,
                    ValueError,
                    RuntimeError,
                    TimeoutError,
                    LookupError,
                    TypeError,
                ) as exc:
                    err_msg = str(exc) or f"{name} failed."
                    self.cb.on_tool("error", name, err_msg[:140])
                    responses.append((call_id, name, json.dumps({"error": err_msg})))
            if responses and not self.stopped.is_set():
                await client.send_tool_responses(responses)
        except asyncio.CancelledError:
            return
        finally:
            self.tool_running = False

    async def shutdown(self) -> None:
        if self.stopped.is_set() and self.capture is None and self.client is None:
            return
        self.stopped.set()
        self.play_cancel.set()
        self._resume_mic_after_output()
        if self._playback_wait_task and not self._playback_wait_task.done():
            self._playback_wait_task.cancel()
        if self._tool_task and not self._tool_task.done():
            self._tool_task.cancel()
        for bg in list(self._bg_tasks):
            bg.cancel()
        if self._universal_turn_task and not self._universal_turn_task.done():
            self._universal_turn_task.cancel()
        if self._receive_task and not self._receive_task.done():
            self._receive_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._receive_task
        if self.capture is not None:
            self.capture.close()
            self.capture = None
        if self.player is not None:
            self.player.clear()
            self.player.close()
            self.player = None
        if self.client is not None:
            await self.client.close()
            self.client = None
        self._flush_saved_turn()
        self.cb.on_amplitude(0.0)
        self.cb.on_silence_progress(0.0)
        self.cb.on_ended()
