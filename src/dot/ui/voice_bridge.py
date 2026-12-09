from __future__ import annotations

import asyncio
import json
import re
import sqlite3
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

import numpy as np
from PySide6.QtCore import QObject, Signal, Slot

from dot.config.secrets import CredentialUnavailable
from dot.config.settings import VoiceSettings
from dot.ui.provider_bridge import ProviderBridge
from dot.voice.audio import (
    AudioUnavailable,
    DeviceLost,
    MicCapture,
    StreamingAudioPlayer,
    UtteranceTracker,
    chunk_amplitude,
    default_device_name,
    list_devices,
    play_pcm,
    resample_pcm,
)
from dot.voice.live import (
    GEMINI_LIVE_MODELS,
    GEMINI_VOICES,
    OPENAI_REALTIME_MODELS,
    OPENAI_VOICES,
    LiveCallbacks,
    LiveVoiceError,
    LiveVoiceSession,
    resolve_live_target,
)
from dot.voice.stt import (
    ModelNotInstalled,
    available_models,
    download_model,
    extract_wake_command,
    is_model_cached,
    transcribe,
)
from dot.voice.tts import (
    ELEVENLABS_RATE,
    TtsUnavailable,
    VoiceOption,
    available_voices,
    clean_speech_text,
    fetch_elevenlabs_voices,
    has_elevenlabs_key,
    has_tamil,
    list_piper_voices,
    read_elevenlabs_key,
    resolve_elevenlabs_voice,
    save_elevenlabs_key,
    stream_elevenlabs_pcm,
    synthesize,
)

if TYPE_CHECKING:
    from dot.ui.desktop_bridge import DesktopBridge


@dataclass
class NarratedLine:
    text: str
    ready: asyncio.Future[None]

    def playback_started(self) -> None:
        if not self.ready.done():
            self.ready.set_result(None)


class VoiceBridge(QObject):
    updated = Signal(str)
    stateChanged = Signal(str)
    amplitudeChanged = Signal(float)
    transcriptReady = Signal(str, str)
    statusChanged = Signal(str)
    liveEvent = Signal(str)

    def __init__(
        self,
        providers: ProviderBridge,
        parent: QObject,
        *,
        desktop: DesktopBridge | None = None,
    ) -> None:
        super().__init__(parent)
        self.providers = providers
        self.desktop = desktop
        self.ptt_hotkey = False
        self.mic_task: asyncio.Task[None] | None = None
        self.speak_task: asyncio.Task[None] | None = None
        self.download_task: asyncio.Task[None] | None = None
        self.live_task: asyncio.Task[None] | None = None
        self.live_session: LiveVoiceSession | None = None
        self.speak_cancel = asyncio.Event()
        self.capture: MicCapture | None = None
        self.mic_enabled = False
        self._mic_unpaused = asyncio.Event()
        self._mic_unpaused.set()
        self.ptt_active = False
        self.mic_stopping = False
        self.state = "Idle"
        self.echo_until = 0.0
        self.elevenlabs_voices: list[VoiceOption] = []
        self.speak_queue: asyncio.Queue[str | NarratedLine | None] | None = None
        self.narrating = False

    def is_live_active(self) -> bool:
        return bool(
            self.live_session is not None and not self.live_session.stopped.is_set()
        )

    def _emit_live(self, kind: str, **payload: Any) -> None:
        self.liveEvent.emit(json.dumps({"type": kind, **payload}, ensure_ascii=False))

    @property
    def voice_settings(self) -> VoiceSettings:
        return self.providers.settings.voice

    def _emit_state(self, value: str) -> None:
        self.state = value
        self.stateChanged.emit(value)

    def _idle_or_listening(self) -> str:
        return (
            "Listening"
            if self.mic_enabled or (self.mic_task is not None and not self.mic_task.done())
            else "Idle"
        )

    def _turn_busy(self) -> bool:
        turn = getattr(self.providers, "turn", None)
        return self.narrating or (turn is not None and not turn.done())

    def _mic_conflicts_with_output(self) -> bool:
        if not self.mic_enabled and self.capture is None:
            return False
        cfg = self.voice_settings
        in_name = (cfg.input_device or default_device_name("input")).casefold()
        out_name = (cfg.output_device or default_device_name("output")).casefold()
        if not in_name:
            return False
        bt_hfp = any(tok in in_name for tok in ("headset", "hands-free", "bth"))
        return bool(bt_hfp and out_name != in_name)

    async def _pause_mic_for_tts(self) -> None:
        if not self.mic_enabled or not self._mic_conflicts_with_output():
            return
        was_unpaused = self._mic_unpaused.is_set()
        self._mic_unpaused.clear()
        if self.capture is not None:
            self.capture.close()
        if was_unpaused:
            # Give Windows Bluetooth stack time to switch from HFP back to A2DP stereo.
            await asyncio.sleep(0.22)

    def _resume_mic_for_tts(self) -> None:
        if not self._mic_unpaused.is_set():
            self._mic_unpaused.set()

    def _wake_ready(self) -> tuple[bool, str]:
        cfg = self.voice_settings
        phrase = cfg.wake_phrase or "Hey DOT"
        if not cfg.wake_word:
            return False, "Wake word off — use Mic toggle, Live Voice, or Push-to-Talk."
        if not is_model_cached(cfg.stt_model):
            return (
                False,
                f"{phrase} unavailable until Whisper '{cfg.stt_model}' is downloaded; use Push-to-Talk.",
            )
        if not list_devices().inputs:
            return False, f"{phrase} unavailable without a microphone; use typed input."
        return True, f"{phrase} active (local '{cfg.stt_model}'); Push-to-Talk ready."

    def _live_target_summary(self) -> dict[str, str]:
        try:
            target = resolve_live_target(self.providers.settings)
            return {
                "engine": target.engine,
                "model": target.model,
                "voice": target.voice,
                "label": target.label,
            }
        except LiveVoiceError as exc:
            return {
                "engine": self.voice_settings.live_engine,
                "model": self.voice_settings.live_model,
                "voice": self.voice_settings.live_voice,
                "label": str(exc),
            }

    @Slot()
    def refresh(self) -> None:
        devices = list_devices()
        models = available_models()
        voices = available_voices(
            self.voice_settings.network_tts, self.elevenlabs_voices or None
        )
        wake_ok, wake_note = self._wake_ready()
        payload: dict[str, Any] = {
            "settings": self.voice_settings.model_dump(),
            "devices": {"inputs": devices.inputs, "outputs": devices.outputs},
            "models": models,
            "voices": [
                {
                    "id": v.id,
                    "label": v.label,
                    "engine": v.engine,
                    "language": v.language,
                    "local": v.local,
                }
                for v in voices
            ],
            "elevenlabsConfigured": has_elevenlabs_key(),
            "pttHotkey": self.ptt_hotkey,
            "pttShortcut": self.providers.settings.ptt_hotkey,
            "wakeAvailable": wake_ok,
            "wakeNote": wake_note,
            "listening": bool(
                self.mic_enabled or (self.mic_task is not None and not self.mic_task.done())
            ),
            "pttActive": self.ptt_active,
            "liveActive": self.is_live_active(),
            "liveTarget": self._live_target_summary(),
            "liveOptions": {
                "geminiModels": list(GEMINI_LIVE_MODELS),
                "openaiModels": list(OPENAI_REALTIME_MODELS),
                "geminiVoices": list(GEMINI_VOICES),
                "openaiVoices": list(OPENAI_VOICES),
            },
        }
        self.updated.emit(json.dumps(payload))

    @Slot(str, result=str)
    def configure(self, raw: str) -> str:
        try:
            updated = VoiceSettings.model_validate_json(raw)
            self.providers.persist(voice=updated)
            self.refresh()
            return "Voice settings saved."
        except (ValueError, OSError):
            return "Invalid voice settings."

    @Slot(str, str, result=str)
    def configureWithKey(self, raw: str, elevenlabs_key: str) -> str:
        try:
            updated = VoiceSettings.model_validate_json(raw)
            if elevenlabs_key.strip():
                save_elevenlabs_key(elevenlabs_key)
            self.providers.persist(voice=updated)
            self.refresh()
            return "Voice settings saved."
        except CredentialUnavailable as exc:
            return str(exc)
        except (ValueError, OSError) as exc:
            return f"Invalid voice settings: {exc}"

    @Slot(result=str)
    def clearElevenLabsKey(self) -> str:
        try:
            save_elevenlabs_key("")
            self.elevenlabs_voices = []
            self.refresh()
            return "ElevenLabs API key removed."
        except (CredentialUnavailable, OSError):
            return "Could not remove ElevenLabs API key."

    @Slot()
    def fetchElevenLabsVoices(self) -> None:
        self.statusChanged.emit("Fetching ElevenLabs voices...")
        self.providers.launch(self._fetch_elevenlabs())

    async def _fetch_elevenlabs(self) -> None:
        try:
            voices = await fetch_elevenlabs_voices()
            self.elevenlabs_voices = voices
            self.statusChanged.emit(f"Loaded {len(voices)} ElevenLabs voices.")
            self.refresh()
        except TtsUnavailable as exc:
            self.statusChanged.emit(str(exc))

    @Slot(str)
    def downloadModel(self, size: str) -> None:
        if self.download_task and not self.download_task.done():
            return
        self.statusChanged.emit(
            f"Downloading Whisper '{size}' for offline transcription..."
        )
        self.download_task = self.providers.launch(self._download(size))

    async def _download(self, size: str) -> None:
        try:
            await download_model(size)
            self.statusChanged.emit(f"Whisper '{size}' is ready for offline use.")
            self.refresh()
        except (OSError, RuntimeError, ValueError, TimeoutError):
            self.statusChanged.emit(
                f"Failed to download Whisper '{size}'. Check your connection and disk space."
            )

    def _ensure_stt_ready(self) -> bool:
        cfg = self.voice_settings
        if is_model_cached(cfg.stt_model):
            return True
        ready = [name for name, ok in available_models().items() if ok]
        hint = f" (cached: {', '.join(ready)})" if ready else ""
        self.statusChanged.emit(
            f"Whisper '{cfg.stt_model}' is not downloaded{hint}. Open Settings → Voice to switch model or click Download Whisper model."
        )
        self._emit_state("Idle")
        return False

    @Slot()
    def toggleMic(self) -> None:
        if self.mic_enabled or (self.mic_task and not self.mic_task.done()):
            self.mic_enabled = False
            self.mic_stopping = True
            self._mic_unpaused.set()
            if self.capture:
                self.capture.close()
            if self.mic_task is None or self.mic_task.done():
                self.mic_stopping = False
                if self.state == "Listening":
                    self._emit_state("Idle")
            self.refresh()
            return
        if not self._ensure_stt_ready():
            return
        self.bargeIn()
        self.ptt_active = False
        self.mic_stopping = False
        self.mic_enabled = True
        self._mic_unpaused.set()
        self.mic_task = self.providers.launch(self._listen_loop())
        self.refresh()

    @Slot()
    def startPtt(self) -> None:
        if self.ptt_active:
            return
        if not self._ensure_stt_ready():
            return
        self.stopListening(manual=False)
        self.bargeIn()
        self.ptt_active = True
        self.mic_task = self.providers.launch(self._ptt_loop())
        self.refresh()

    @Slot()
    def stopPtt(self) -> None:
        if not self.ptt_active:
            return
        self.ptt_active = False
        self.refresh()

    @Slot()
    def togglePtt(self) -> None:
        if self.ptt_active:
            self.stopPtt()
        else:
            self.startPtt()

    @Slot()
    def bargeIn(self) -> None:
        """Immediately stop TTS playback (or active live AI speech) when user speaks or types."""
        if self.live_session is not None and self.live_session.state == "Speaking":
            self.live_session.interrupt()
        self.speak_cancel.set()
        self.narrating = False
        if self.speak_queue is not None:
            try:
                self.speak_queue.put_nowait(None)
            except asyncio.QueueFull:
                pass
            self.speak_queue = None
        if self.speak_task and not self.speak_task.done():
            self.speak_task.cancel()
        self._resume_mic_for_tts()
        self.amplitudeChanged.emit(0.0)
        if self.state == "Speaking" and not self.is_live_active():
            self._emit_state(self._idle_or_listening())

    @Slot()
    def stopAll(self, *, keep_mic: bool = False) -> None:
        if not keep_mic:
            self.stopLive()
            self.stopListening(manual=True)
        self.bargeIn()
        if not self.is_live_active():
            self._emit_state(self._idle_or_listening())

    @Slot(bool)
    def startLive(self, wake_standby: bool = False) -> None:
        """Start ChatGPT-style real-time live voice conversation."""
        if self.is_live_active():
            return
        cfg = self.voice_settings
        if not list_devices().inputs:
            msg = "No microphone detected. Connect a microphone to start Live Voice."
            self._emit_live("error", text=msg)
            self.statusChanged.emit(msg)
            return
        try:
            target = resolve_live_target(self.providers.settings)
        except LiveVoiceError as exc:
            self._emit_live("error", text=str(exc))
            self.statusChanged.emit(str(exc))
            return
        if wake_standby and not is_model_cached(cfg.stt_model):
            msg = (
                f"Download Whisper '{cfg.stt_model}' in Settings → Voice to use '{cfg.wake_phrase}' wake standby, "
                "or start Live Voice directly."
            )
            self._emit_live("error", text=msg)
            self.statusChanged.emit(msg)
            return
        if target.engine == "universal" and not is_model_cached(cfg.stt_model):
            msg = (
                f"Save a Gemini/OpenAI API key for direct Live Audio, or download Whisper '{cfg.stt_model}' "
                "in Settings → Voice for Universal Live mode."
            )
            self._emit_live("error", text=msg)
            self.statusChanged.emit(msg)
            return

        self.stopListening(manual=True)
        self.bargeIn()

        in_name = (cfg.input_device or default_device_name("input")).casefold()
        out_name = (cfg.output_device or default_device_name("output")).casefold()
        bt_conflict = bool(
            in_name
            and any(tok in in_name for tok in ("headset", "hands-free", "bth"))
            and out_name != in_name
        )

        session_ref: list[LiveVoiceSession] = []

        async def execute_tool(name: str, args: dict[str, Any]) -> str:
            if self.desktop is None:
                raise RuntimeError("Desktop tool bridge is unavailable.")
            if name != "delegate_task":
                return await self.desktop.perform("live voice", name, args, False)
            goal = str(args.get("goal", "")).strip()
            context = str(args.get("context", "")).strip()
            if not goal:
                raise ValueError("delegate_task requires a non-empty 'goal'.")
            prompt = f"{goal}\n\nVoice context: {context}" if context else goal
            results: list[str] = []
            text_parts: list[str] = []
            actions_taken: list[str] = []
            self.desktop.cancel()
            self._emit_live("status", text=f"Main agent running: {goal[:60]}")

            def emit(kind: str, value: str) -> None:
                if kind == "result" and value:
                    results.append(value)
                elif kind == "text" and value:
                    text_parts.append(value)
                elif kind == "progress" and value:
                    self._emit_live("status", text=value)

            async def tracked_perform(
                request: str, tool_name: str, tool_args: dict[str, Any], direct: bool
            ) -> str:
                assert self.desktop is not None
                actions_taken.append(tool_name)
                self._emit_live("tool", phase="running", name=tool_name, detail=goal[:80])
                return await self.desktop.perform(request, tool_name, tool_args, direct)

            try:
                await self.providers.run_graph(
                    prompt, emit, tracked_perform, hwnd=self.desktop.hwnd
                )
            except asyncio.CancelledError:
                self.desktop.cancel()
                self.providers.stop()
                raise
            finally:
                self.providers.emit_stage(
                    {
                        "phase": "idle",
                        "label": "Standby",
                        "detail": "Live Voice active",
                        "icon": "idle",
                    }
                )
            report = (
                "\n".join(results).strip()
                or "".join(text_parts).strip()
                or "Completed."
            )
            self.desktop.activity.emit("result", report)
            return json.dumps(
                {
                    "status": "completed",
                    "goal": goal,
                    "actions_taken": actions_taken,
                    "report": report,
                },
                ensure_ascii=False,
            )

        async def run_universal_turn(
            text: str,
            cancel: asyncio.Event,
            _speak_piece: Any,
        ) -> str:
            reply_buf: list[str] = []
            result_buf: list[str] = []

            def emit(kind: str, val: str) -> None:
                if kind == "text":
                    reply_buf.append(val)
                elif kind == "result" and val:
                    result_buf.append(val)
                elif kind == "progress" and val:
                    self._emit_live("status", text=val)

            perform = (
                self.desktop.perform
                if self.desktop is not None and self.voice_settings.live_tools
                else None
            )
            hwnd = self.desktop.hwnd if self.desktop is not None else 0
            await self.providers.run_graph(text, emit, perform, hwnd=hwnd)
            if cancel.is_set():
                return ""
            answer = "".join(reply_buf).strip() or "\n".join(result_buf).strip()
            if not answer or not self.voice_settings.tts_enabled:
                return answer
            session = session_ref[0] if session_ref else None
            if session is None:
                return answer
            parts = [
                p.strip()
                for p in re.split(r"(?<=[.!?])\s+|\n+", answer)
                if p.strip()
            ]
            for part in parts or [answer]:
                if cancel.is_set() or session.stopped.is_set():
                    break
                if self._prefer_elevenlabs():
                    key = await asyncio.to_thread(read_elevenlabs_key)
                    if key:
                        need_tamil = has_tamil(part) or cfg.language == "ta"
                        vid = resolve_elevenlabs_voice(
                            cfg.tts_voice, need_tamil, cfg.elevenlabs_voice_id
                        )
                        model_id = (
                            "eleven_multilingual_v2"
                            if need_tamil and cfg.elevenlabs_model == "eleven_flash_v2_5"
                            else cfg.elevenlabs_model
                        )
                        async for pcm in stream_elevenlabs_pcm(
                            part, vid, model_id, cfg.tts_speed, key, cancel
                        ):
                            if cancel.is_set():
                                break
                            await session.push_universal_audio(pcm, ELEVENLABS_RATE)
                        continue
                samples, rate, _eng, _note = await synthesize(part, self.voice_settings)
                if not cancel.is_set() and len(samples):
                    await session.push_universal_audio(samples, rate)
            return answer

        def save_turn(user_text: str, author: str, assistant_text: str) -> None:
            try:
                self.providers.journal.add_messages(
                    [
                        ("user", "YOU", user_text),
                        ("assistant", author or "DOT · Live", assistant_text),
                    ]
                )
            except sqlite3.Error:
                return

        def on_ended() -> None:
            if session_ref and self.live_session is session_ref[0]:
                self.live_session = None
            self.live_task = None
            self._emit_live("ended")
            self._emit_state(self._idle_or_listening())
            self.refresh()

        def on_state(st: str) -> None:
            self._emit_state("Listening" if st == "Standby" else st)
            self._emit_live("state", state=st)

        def on_amplitude(amp: float) -> None:
            self.amplitudeChanged.emit(amp)
            self._emit_live("amplitude", value=amp)

        def on_status(msg: str) -> None:
            self.statusChanged.emit(msg)
            self._emit_live("status", text=msg)

        def on_error(msg: str) -> None:
            self._emit_live("error", text=msg)
            self.statusChanged.emit(msg)

        callbacks = LiveCallbacks(
            on_state=on_state,
            on_amplitude=on_amplitude,
            on_silence_progress=lambda p: self._emit_live("silence", progress=p),
            on_transcript=lambda role, txt, final: self._emit_live(
                "transcript", role=role, text=txt, final=final
            ),
            on_tool=lambda phase, name, detail: self._emit_live(
                "tool", phase=phase, name=name, detail=detail
            ),
            on_status=on_status,
            on_error=on_error,
            on_ended=on_ended,
            execute_tool=execute_tool,
            run_universal_turn=run_universal_turn,
            save_turn=save_turn,
        )

        session = LiveVoiceSession(
            target,
            cfg,
            callbacks,
            allow_gui=self.providers.settings.computer_use,
            full_duplex=not bt_conflict,
            wake_standby=wake_standby,
        )
        session_ref.append(session)
        self.live_session = session
        self._emit_live(
            "started",
            engine=target.engine,
            model=target.model,
            voice=target.voice,
            label=target.label,
            standby=wake_standby,
            wakePhrase=cfg.wake_phrase or "Hey DOT",
            silenceMs=cfg.silence_timeout_ms,
        )
        self.live_task = self.providers.launch(session.run())
        self.refresh()

    @Slot()
    def stopLive(self) -> None:
        session = self.live_session
        if session is not None:
            session.stopped.set()
            session.play_cancel.set()
            if session.capture is not None:
                session.capture.close()
                session.capture = None
            if session.player is not None:
                session.player.clear()
                session.player.close()
                session.player = None
            try:
                asyncio.get_running_loop()
            except RuntimeError:
                pass
            else:
                self.providers.launch(session.shutdown())
            self.live_session = None
        if self.live_task and not self.live_task.done():
            self.live_task.cancel()
        self.live_task = None
        self.refresh()

    @Slot(bool)
    def setLiveMuted(self, muted: bool) -> None:
        if self.live_session is not None:
            self.live_session.set_muted(bool(muted))
            self._emit_live("muted", value=bool(muted))

    @Slot()
    def interruptLive(self) -> None:
        if self.live_session is not None:
            self.live_session.interrupt()

    @Slot(str)
    def sendLiveText(self, text: str) -> None:
        if self.live_session is not None and text.strip():
            self.providers.launch(self.live_session.send_text(text.strip()))

    def stopListening(self, *, manual: bool = True) -> None:
        if manual:
            self.mic_enabled = False
        self.ptt_active = False
        self._mic_unpaused.set()
        if self.mic_task and not self.mic_task.done():
            self.mic_task.cancel()
        self.mic_task = None
        if self.capture:
            self.capture.close()
            self.capture = None
        self.amplitudeChanged.emit(0.0)
        if self.state == "Listening" and not self.mic_enabled:
            self._emit_state("Idle")
        self.refresh()

    def shutdown_sync(self) -> None:
        self.stopAll(keep_mic=False)

    async def _ptt_loop(self) -> None:
        cap = MicCapture(self.voice_settings.input_device)
        self.capture = cap
        chunks = []
        try:
            cap.start(asyncio.get_running_loop())
            self._emit_state("Listening")
            self.statusChanged.emit("Push-to-Talk listening...")
            while self.ptt_active:
                try:
                    chunk = await asyncio.wait_for(cap.read(), 0.1)
                except TimeoutError:
                    continue
                chunks.append(chunk)
                self.amplitudeChanged.emit(chunk_amplitude(chunk))
                if len(chunks) >= 900:
                    break
            cap.close()
            self.ptt_active = False
            if chunks:
                await self._process_utterance(np.concatenate(chunks))
            else:
                self._emit_state(self._idle_or_listening())
        except asyncio.CancelledError:
            return
        except AudioUnavailable as exc:
            self.statusChanged.emit(str(exc))
            self._emit_state(self._idle_or_listening())
            return
        finally:
            cap.close()
            if self.capture is cap:
                self.capture = None
            if self.mic_task == asyncio.current_task():
                self.ptt_active = False
                self.mic_task = None
                self.amplitudeChanged.emit(0.0)
                if self.mic_enabled and not self.mic_stopping:
                    self.mic_task = self.providers.launch(self._listen_loop())
                self.refresh()

    async def _listen_loop(self) -> None:
        cfg = self.voice_settings
        tracker = UtteranceTracker(
            silence_blocks=max(16, round(cfg.silence_timeout_ms / 32))
            if cfg.realtime_voice
            else 24
        )
        wake_ok, wake_note = self._wake_ready()
        if cfg.wake_word and not wake_ok:
            self.statusChanged.emit(wake_note)
        awake = not (cfg.wake_word and wake_ok)
        cap: MicCapture | None = None
        ever_started = False
        open_failures = 0
        try:
            while self.mic_enabled and not self.mic_stopping:
                if not self._mic_unpaused.is_set():
                    self.amplitudeChanged.emit(0.0)
                    await self._mic_unpaused.wait()
                    continue
                cfg = self.voice_settings
                wake_ok, _ = self._wake_ready()
                cap = MicCapture(cfg.input_device)
                self.capture = cap
                try:
                    cap.start(asyncio.get_running_loop())
                    ever_started = True
                    open_failures = 0
                    if self.state not in {"Speaking", "Thinking"}:
                        self._emit_state("Listening")
                    phrase = cfg.wake_phrase or "Hey DOT"
                    if cfg.wake_word and wake_ok:
                        self.statusChanged.emit(f"Listening for '{phrase}'...")
                    else:
                        self.statusChanged.emit(
                            f"Listening — speak and pause ({cfg.silence_timeout_ms / 1000:.1f}s) to auto-send."
                        )
                    self.refresh()
                    while self.mic_enabled and not self.mic_stopping:
                        if not self._mic_unpaused.is_set():
                            tracker.reset()
                            self.amplitudeChanged.emit(0.0)
                            break
                        try:
                            chunk = await asyncio.wait_for(cap.read(), 0.1)
                        except TimeoutError:
                            continue
                        if (
                            self.state == "Speaking"
                            or time.monotonic() < self.echo_until
                            or self._turn_busy()
                        ):
                            tracker.reset()
                            self.amplitudeChanged.emit(0.0)
                            continue
                        self.amplitudeChanged.emit(chunk_amplitude(chunk))
                        utterance = tracker.feed(chunk)
                        if utterance is None:
                            continue
                        if not awake:
                            result = await transcribe(
                                utterance,
                                model_size=cfg.stt_model,
                                language=cfg.language,
                                allow_download=False,
                            )
                            matched, cmd = extract_wake_command(result.text)
                            if not matched:
                                if result.text:
                                    self.statusChanged.emit(
                                        f"Waiting for '{phrase}' (heard: {result.text[:40]})"
                                    )
                                continue
                            if not cmd:
                                self.mic_enabled = False
                                self.mic_stopping = False
                                self.statusChanged.emit(
                                    f"{phrase} heard — activating Live Voice..."
                                )
                                asyncio.get_running_loop().call_soon(self.startLive, False)
                                return
                            self._emit_state("Thinking")
                            self.transcriptReady.emit(cmd, result.language)
                            awake = False
                            continue
                        sent = await self._process_utterance(utterance)
                        if cfg.wake_word and wake_ok:
                            awake = False
                        if not sent and self.state != "Speaking":
                            self._emit_state("Listening")
                except DeviceLost:
                    if not self.mic_enabled or self.mic_stopping:
                        break
                    tracker.reset()
                    self.amplitudeChanged.emit(0.0)
                    if self._mic_unpaused.is_set():
                        self.statusChanged.emit("Microphone reconnecting...")
                        await asyncio.sleep(0.5)
                except AudioUnavailable as exc:
                    if not self.mic_enabled or self.mic_stopping:
                        break
                    msg = str(exc).lower()
                    open_failures += 1
                    if (
                        "denied" in msg
                        or "permission" in msg
                        or (not ever_started and open_failures >= 1)
                        or open_failures >= 5
                    ):
                        self.mic_enabled = False
                        self.statusChanged.emit(str(exc))
                        break
                    self.statusChanged.emit("Microphone unavailable — retrying...")
                    await asyncio.sleep(0.6)
                except ModelNotInstalled as exc:
                    self.mic_enabled = False
                    self.statusChanged.emit(str(exc))
                    break
                finally:
                    if self.mic_stopping and awake:
                        flushed = tracker.flush()
                    else:
                        flushed = None
                    cap.close()
                    if self.capture is cap:
                        self.capture = None
                    cap = None
                    if flushed is not None:
                        await self._process_utterance(flushed)
        except asyncio.CancelledError:
            return
        finally:
            self.mic_stopping = False
            self._mic_unpaused.set()
            if cap is not None:
                cap.close()
                if self.capture is cap:
                    self.capture = None
            self.amplitudeChanged.emit(0.0)
            if self.mic_task == asyncio.current_task():
                self.mic_task = None
                if not self.mic_enabled and self.state not in {"Thinking", "Speaking"}:
                    self._emit_state("Idle")
                self.refresh()

    async def _process_utterance(self, audio: np.ndarray) -> bool:
        if len(audio) < 3200:
            self.statusChanged.emit("Speech too short.")
            self._emit_state(self._idle_or_listening())
            return False
        cfg = self.voice_settings
        self._emit_state("Thinking")
        self.amplitudeChanged.emit(0.0)
        try:
            result = await transcribe(
                audio,
                model_size=cfg.stt_model,
                language=cfg.language,
                allow_download=False,
            )
            if not result.text:
                self.statusChanged.emit("No speech recognized.")
                self._emit_state(self._idle_or_listening())
                return False
            self.statusChanged.emit(
                f"Heard ({result.language or cfg.language}): {result.text[:60]}"
            )
            self.transcriptReady.emit(result.text, result.language)
            return True
        except ModelNotInstalled as exc:
            self.statusChanged.emit(str(exc))
            self._emit_state(self._idle_or_listening())
            return False
        except (OSError, RuntimeError, ValueError):
            self.statusChanged.emit("Local transcription failed.")
            self._emit_state(self._idle_or_listening())
            return False

    @Slot(str)
    def speak(self, text: str) -> None:
        cleaned = text.strip()
        if not cleaned or not self.voice_settings.tts_enabled:
            return
        if self._prefer_elevenlabs():
            self.bargeIn()
            self.speak_cancel = asyncio.Event()
            queue: asyncio.Queue[str | NarratedLine | None] = asyncio.Queue()
            for part in re.split(r"(?<=[.!?])\s+|\n+", cleaned):
                if part.strip():
                    queue.put_nowait(part.strip())
            queue.put_nowait(None)
            self.speak_queue = queue
            self.speak_task = self.providers.launch(
                self._speech_stream_loop(queue, self.speak_cancel)
            )
            return
        self.bargeIn()
        self.speak_cancel = asyncio.Event()
        self.speak_task = self.providers.launch(self._speak_async(cleaned))

    @Slot()
    def startSpeechStream(self) -> None:
        if not self.voice_settings.tts_enabled or not self.voice_settings.realtime_voice:
            return
        self._start_queue()

    def _start_queue(self, *, narration: bool = False) -> None:
        self.bargeIn()
        self.speak_cancel = asyncio.Event()
        self.speak_queue = asyncio.Queue()
        self.speak_task = self.providers.launch(
            self._speech_stream_loop(
                self.speak_queue, self.speak_cancel, narration=narration
            )
        )

    async def announce_action(self, text: str) -> None:
        if (
            self.is_live_active()
            or not self.voice_settings.tts_enabled
            or not clean_speech_text(text)
        ):
            return
        if (
            not self.narrating
            or self.speak_queue is None
            or self.speak_task is None
            or self.speak_task.done()
            or self.speak_cancel.is_set()
        ):
            self._start_queue(narration=True)
            self.narrating = True
        assert self.speak_queue is not None and self.speak_task is not None
        ready = asyncio.get_running_loop().create_future()
        self.speak_queue.put_nowait(NarratedLine(text, ready))
        try:
            # Start the action as audio reaches the player. A slow or missing
            # voice engine must leave the visible progress cue usable on its own.
            await asyncio.wait(
                (ready, self.speak_task),
                timeout=3,
                return_when=asyncio.FIRST_COMPLETED,
            )
        finally:
            ready.cancel()

    def say_result(self, text: str) -> None:
        cleaned = text.strip()
        if not cleaned or not self.voice_settings.tts_enabled:
            return
        if len(cleaned) > 3800:
            cleaned = cleaned[:3800]
        if (
            self.narrating
            and self.speak_queue is not None
            and self.speak_task is not None
            and not self.speak_task.done()
            and not self.speak_cancel.is_set()
        ):
            parts = [
                p.strip()
                for p in re.split(r"(?<=[.!?])\s+|\n+", cleaned)
                if p.strip()
            ]
            for part in parts or [cleaned]:
                self.pushSpeechChunk(part)
        else:
            self.narrating = False
            self.speak(cleaned)

    def finish_narration(self) -> None:
        if self.narrating:
            self.endSpeechStream()
            self.narrating = False

    @Slot(str)
    def pushSpeechChunk(self, text: str) -> None:
        cleaned = text.strip()
        if cleaned and self.speak_queue is not None and not self.speak_cancel.is_set():
            self.speak_queue.put_nowait(cleaned)

    @Slot()
    def endSpeechStream(self) -> None:
        if self.speak_queue is not None:
            self.speak_queue.put_nowait(None)

    def _prefer_elevenlabs(self) -> bool:
        cfg = self.voice_settings
        if not cfg.network_tts or not has_elevenlabs_key():
            return False
        if cfg.tts_engine == "elevenlabs":
            return True
        return cfg.tts_engine == "auto" and not list_piper_voices()

    async def _speech_stream_loop(
        self,
        queue: asyncio.Queue[str | NarratedLine | None],
        cancel: asyncio.Event,
        *,
        narration: bool = False,
    ) -> None:
        cfg = self.voice_settings
        player: StreamingAudioPlayer | None = None

        async def ensure_player() -> StreamingAudioPlayer:
            nonlocal player
            if player is None:
                await self._pause_mic_for_tts()
                p = StreamingAudioPlayer(
                    ELEVENLABS_RATE,
                    cfg.output_device,
                    cancel,
                    self.amplitudeChanged.emit,
                )
                p.start(loop)
                player = p
                self._emit_state("Speaking")
            return player

        try:
            loop = asyncio.get_running_loop()
            while not cancel.is_set():
                item = await queue.get()
                if item is None:
                    break
                sentence = item.text if isinstance(item, NarratedLine) else item
                on_started = (
                    item.playback_started if isinstance(item, NarratedLine) else None
                )
                if not clean_speech_text(sentence):
                    if on_started is not None:
                        on_started()
                    continue
                try:
                    if self._prefer_elevenlabs():
                        key = await asyncio.to_thread(read_elevenlabs_key)
                        if not key:
                            raise TtsUnavailable("ElevenLabs API key missing.")
                        need_tamil = has_tamil(sentence) or cfg.language == "ta"
                        vid = resolve_elevenlabs_voice(
                            cfg.tts_voice, need_tamil, cfg.elevenlabs_voice_id
                        )
                        model_id = (
                            "eleven_multilingual_v2"
                            if need_tamil and cfg.elevenlabs_model == "eleven_flash_v2_5"
                            else cfg.elevenlabs_model
                        )
                        pushed_any = False
                        async for pcm in stream_elevenlabs_pcm(
                            sentence, vid, model_id, cfg.tts_speed, key, cancel
                        ):
                            if cancel.is_set():
                                break
                            if len(pcm):
                                active_player = await ensure_player()
                                active_player.push(pcm, on_started)
                                on_started = None
                                pushed_any = True
                        if not pushed_any and on_started is not None:
                            on_started()
                    else:
                        samples, rate, _eng, note = await synthesize(sentence, cfg)
                        if note:
                            self.statusChanged.emit(note)
                        if len(samples) and not cancel.is_set():
                            active_player = await ensure_player()
                            active_player.push(
                                resample_pcm(samples, rate, ELEVENLABS_RATE),
                                on_started,
                            )
                            on_started = None
                        elif on_started is not None:
                            on_started()
                except (TtsUnavailable, AudioUnavailable) as exc:
                    if cancel.is_set():
                        break
                    if isinstance(exc, TtsUnavailable):
                        # Retry once on local offline fallback so narration/replies remain audible.
                        try:
                            offline_cfg = cfg.model_copy(
                                update={"tts_engine": "auto", "network_tts": False}
                            )
                            samples, rate, _eng, note = await synthesize(
                                sentence, offline_cfg
                            )
                            if len(samples) and not cancel.is_set():
                                active_player = await ensure_player()
                                active_player.push(
                                    resample_pcm(samples, rate, ELEVENLABS_RATE),
                                    on_started,
                                )
                                on_started = None
                                continue
                        except (TtsUnavailable, AudioUnavailable):
                            pass
                    self.statusChanged.emit(str(exc))
                    if on_started is not None:
                        on_started()
                    continue
                if isinstance(item, NarratedLine) and player is not None:
                    # A long tool or approval can leave minutes between cues;
                    # release the device cleanly after each narrated tool step,
                    # while keeping final reply sentences gapless on one stream.
                    player.finish()
                    await player.wait_finished()
                    player = None
                    self.echo_until = time.monotonic() + 0.35
                    if queue.empty() and not cancel.is_set():
                        turn = getattr(self.providers, "turn", None)
                        if turn is not None and not turn.done():
                            self._emit_state("Thinking")
                        else:
                            self._emit_state(self._idle_or_listening())
            if player is not None and not cancel.is_set():
                player.finish()
                await player.wait_finished()
        except asyncio.CancelledError:
            return
        except (TtsUnavailable, AudioUnavailable) as exc:
            self.statusChanged.emit(str(exc))
        finally:
            if player is not None:
                player.close()
            self.echo_until = time.monotonic() + 0.35
            self.amplitudeChanged.emit(0.0)
            self._resume_mic_for_tts()
            if self.speak_queue is queue:
                self.speak_queue = None
                self.narrating = False
            if self.speak_task == asyncio.current_task():
                self.speak_task = None
                self._emit_state(self._idle_or_listening())

    async def _speak_async(self, text: str) -> None:
        cancel = self.speak_cancel
        try:
            samples, rate, _engine, note = await synthesize(text, self.voice_settings)
            if note:
                self.statusChanged.emit(note)
            if cancel.is_set() or len(samples) == 0:
                return
            await self._pause_mic_for_tts()
            if cancel.is_set():
                return
            self._emit_state("Speaking")
            await play_pcm(
                samples,
                rate,
                self.voice_settings.output_device,
                cancel,
                lambda amp: self.amplitudeChanged.emit(amp),
            )
        except asyncio.CancelledError:
            return
        except (TtsUnavailable, AudioUnavailable) as exc:
            self.statusChanged.emit(str(exc))
        finally:
            self.echo_until = time.monotonic() + 0.35
            self.amplitudeChanged.emit(0.0)
            self._resume_mic_for_tts()
            if self.speak_task == asyncio.current_task():
                self.speak_task = None
                self._emit_state(self._idle_or_listening())
