from __future__ import annotations

import asyncio
import json
import re
import time
from dataclasses import dataclass
from typing import Any

import numpy as np
from PySide6.QtCore import QObject, Signal, Slot

from dot.config.secrets import CredentialUnavailable
from dot.config.settings import VoiceSettings
from dot.ui.provider_bridge import ProviderBridge
from dot.voice.audio import (
    AudioUnavailable,
    MicCapture,
    StreamingAudioPlayer,
    UtteranceTracker,
    chunk_amplitude,
    list_devices,
    play_pcm,
    resample_pcm,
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

    def __init__(self, providers: ProviderBridge, parent: QObject) -> None:
        super().__init__(parent)
        self.providers = providers
        self.ptt_hotkey = False
        self.mic_task: asyncio.Task[None] | None = None
        self.speak_task: asyncio.Task[None] | None = None
        self.download_task: asyncio.Task[None] | None = None
        self.speak_cancel = asyncio.Event()
        self.capture: MicCapture | None = None
        self.ptt_active = False
        self.mic_stopping = False
        self.state = "Idle"
        self.echo_until = 0.0
        self.elevenlabs_voices: list[VoiceOption] = []
        self.speak_queue: asyncio.Queue[str | NarratedLine | None] | None = None
        self.narrating = False

    @property
    def voice_settings(self) -> VoiceSettings:
        return self.providers.settings.voice

    def _emit_state(self, value: str) -> None:
        self.state = value
        self.stateChanged.emit(value)

    def _wake_ready(self) -> tuple[bool, str]:
        cfg = self.voice_settings
        if not cfg.wake_word:
            return False, "Wake word off — use Mic toggle or Push-to-Talk."
        if not is_model_cached(cfg.stt_model):
            return (
                False,
                f"Hey DOT unavailable until Whisper '{cfg.stt_model}' is downloaded; use Push-to-Talk.",
            )
        if not list_devices().inputs:
            return False, "Hey DOT unavailable without a microphone; use typed input."
        return True, f"Hey DOT active (local '{cfg.stt_model}'); Push-to-Talk ready."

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
            "listening": self.mic_task is not None and not self.mic_task.done(),
            "pttActive": self.ptt_active,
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
        hint = (
            f" (cached: {', '.join(ready)})"
            if ready
            else ""
        )
        self.statusChanged.emit(
            f"Whisper '{cfg.stt_model}' is not downloaded{hint}. Open Settings → Voice to switch model or click Download Whisper model."
        )
        self._emit_state("Idle")
        return False

    @Slot()
    def toggleMic(self) -> None:
        if self.mic_task and not self.mic_task.done():
            self.mic_stopping = True
            if self.capture:
                self.capture.close()
            return
        if not self._ensure_stt_ready():
            return
        self.bargeIn()
        self.ptt_active = False
        self.mic_stopping = False
        self.mic_task = self.providers.launch(self._listen_loop())

    @Slot()
    def startPtt(self) -> None:
        if self.ptt_active:
            return
        if not self._ensure_stt_ready():
            return
        self.stopListening()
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
        """Immediately stop TTS playback when user speaks or types."""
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
        self.amplitudeChanged.emit(0.0)
        if self.state == "Speaking":
            self._emit_state(
                "Listening"
                if self.mic_task and not self.mic_task.done()
                else "Idle"
            )

    @Slot()
    def stopAll(self) -> None:
        self.stopListening()
        self.bargeIn()
        self._emit_state("Idle")

    def stopListening(self) -> None:
        self.ptt_active = False
        if self.mic_task and not self.mic_task.done():
            self.mic_task.cancel()
        self.mic_task = None
        if self.capture:
            self.capture.close()
            self.capture = None
        self.amplitudeChanged.emit(0.0)
        if self.state == "Listening":
            self._emit_state("Idle")
        self.refresh()

    def shutdown_sync(self) -> None:
        self.stopAll()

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
                self._emit_state("Idle")
        except asyncio.CancelledError:
            return
        except AudioUnavailable as exc:
            self.statusChanged.emit(str(exc))
            self._emit_state("Idle")
            return
        finally:
            cap.close()
            if self.capture is cap:
                self.capture = None
            if self.mic_task == asyncio.current_task():
                self.ptt_active = False
                self.mic_task = None
                self.amplitudeChanged.emit(0.0)
                self.refresh()

    async def _listen_loop(self) -> None:
        cap = MicCapture(self.voice_settings.input_device)
        self.capture = cap
        cfg = self.voice_settings
        tracker = UtteranceTracker(silence_blocks=16 if cfg.realtime_voice else 24)
        wake_ok, wake_note = self._wake_ready()
        if cfg.wake_word and not wake_ok:
            self.statusChanged.emit(wake_note)
        awake = not (cfg.wake_word and wake_ok)
        try:
            cap.start(asyncio.get_running_loop())
            self._emit_state("Listening")
            if cfg.wake_word and wake_ok:
                self.statusChanged.emit("Listening for 'Hey DOT'...")
            else:
                self.statusChanged.emit("Listening — speak and pause to auto-send.")
            self.refresh()
            while not self.mic_stopping:
                try:
                    chunk = await asyncio.wait_for(cap.read(), 0.1)
                except TimeoutError:
                    continue
                if self.state == "Speaking" or time.monotonic() < self.echo_until:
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
                                f"Waiting for 'Hey DOT' (heard: {result.text[:40]})"
                            )
                        continue
                    if not cmd:
                        awake = True
                        self.statusChanged.emit("Hey DOT heard — speak your command.")
                        continue
                    self._emit_state("Thinking")
                    self.transcriptReady.emit(cmd, result.language)
                    awake = False
                    continue
                sent = await self._process_utterance(utterance)
                if cfg.wake_word and wake_ok:
                    awake = False
                if not sent and self.state != "Speaking":
                    self._emit_state("Listening")
        except asyncio.CancelledError:
            return
        except (AudioUnavailable, ModelNotInstalled) as exc:
            if not self.mic_stopping:
                self.statusChanged.emit(str(exc))
        finally:
            flushed = tracker.flush() if self.mic_stopping and awake else None
            self.mic_stopping = False
            cap.close()
            if self.capture is cap:
                self.capture = None
            self.amplitudeChanged.emit(0.0)
            if flushed is not None:
                await self._process_utterance(flushed)
            if self.mic_task == asyncio.current_task():
                self.mic_task = None
                if self.state != "Thinking":
                    self._emit_state("Idle")
                self.refresh()

    async def _process_utterance(self, audio: np.ndarray) -> bool:
        if len(audio) < 3200:
            self.statusChanged.emit("Speech too short.")
            self._emit_state("Idle")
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
                self._emit_state("Idle")
                return False
            self.statusChanged.emit(
                f"Heard ({result.language or cfg.language}): {result.text[:60]}"
            )
            self.transcriptReady.emit(result.text, result.language)
            return True
        except ModelNotInstalled as exc:
            self.statusChanged.emit(str(exc))
            self._emit_state("Idle")
            return False
        except (OSError, RuntimeError, ValueError):
            self.statusChanged.emit("Local transcription failed.")
            self._emit_state("Idle")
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
            self._speech_stream_loop(self.speak_queue, self.speak_cancel, narration=narration)
        )

    async def announce_action(self, text: str) -> None:
        if not self.voice_settings.tts_enabled:
            return
        if not self.narrating or self.speak_queue is None:
            self._start_queue(narration=True)
            self.narrating = True
        assert self.speak_queue is not None and self.speak_task is not None
        ready = asyncio.get_running_loop().create_future()
        self.speak_queue.put_nowait(NarratedLine(text, ready))
        try:
            # Start the action as audio reaches the player. A slow or missing
            # voice engine must leave the visible progress cue usable on its own.
            await asyncio.wait((ready, self.speak_task), timeout=3, return_when=asyncio.FIRST_COMPLETED)
        finally:
            ready.cancel()

    def say_result(self, text: str) -> None:
        if not text or len(text) > 4000:
            return
        if self.narrating:
            self.pushSpeechChunk(text)
        else:
            self.speak(text)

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
        self, queue: asyncio.Queue[str | NarratedLine | None], cancel: asyncio.Event,
        *, narration: bool = False,
    ) -> None:
        cfg = self.voice_settings
        player: StreamingAudioPlayer | None = None
        try:
            loop = asyncio.get_running_loop()
            while not cancel.is_set():
                item = await queue.get()
                if item is None:
                    break
                sentence = item.text if isinstance(item, NarratedLine) else item
                on_started = item.playback_started if isinstance(item, NarratedLine) else None
                if player is None:
                    player = StreamingAudioPlayer(
                        ELEVENLABS_RATE, cfg.output_device, cancel, self.amplitudeChanged.emit
                    )
                    player.start(loop)
                    self._emit_state("Speaking")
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
                    async for pcm in stream_elevenlabs_pcm(
                        sentence, vid, model_id, cfg.tts_speed, key, cancel
                    ):
                        player.push(pcm, on_started)
                        if len(pcm):
                            on_started = None
                else:
                    samples, rate, _eng, note = await synthesize(sentence, cfg)
                    if note:
                        self.statusChanged.emit(note)
                    player.push(resample_pcm(samples, rate, ELEVENLABS_RATE), on_started)
                if narration:
                    # A long tool or approval can leave minutes between lines.
                    # Release the device and let the mic hear the next request.
                    player.finish()
                    await player.wait_finished()
                    player = None
                    self.echo_until = time.monotonic() + 0.35
                    if queue.empty() and not cancel.is_set():
                        self._emit_state("Listening" if self.mic_task and not self.mic_task.done() else "Thinking")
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
            if self.speak_queue is queue:
                self.speak_queue = None
                self.narrating = False
            if self.speak_task == asyncio.current_task():
                self.speak_task = None
                self._emit_state(
                    "Listening"
                    if self.mic_task and not self.mic_task.done()
                    else "Idle"
                )

    async def _speak_async(self, text: str) -> None:
        cancel = self.speak_cancel
        try:
            self._emit_state("Speaking")
            samples, rate, _engine, note = await synthesize(text, self.voice_settings)
            if note:
                self.statusChanged.emit(note)
            if cancel.is_set():
                return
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
            if self.speak_task == asyncio.current_task():
                self.speak_task = None
                self._emit_state(
                    "Listening"
                    if self.mic_task and not self.mic_task.done()
                    else "Idle"
                )
