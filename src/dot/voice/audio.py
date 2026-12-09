from __future__ import annotations

import asyncio
import threading
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Literal

import numpy as np
import sounddevice as sd  # type: ignore[import-untyped]
from faster_whisper import vad as whisper_vad  # type: ignore[import-untyped]

SAMPLE_RATE = 16000
BLOCK_SAMPLES = 512  # 32 ms at 16 kHz


class AudioUnavailable(RuntimeError):
    """Raised when an audio input or output device cannot be opened."""


class DeviceLost(AudioUnavailable):
    """Raised when an active audio stream is disconnected or errors mid-stream."""


@dataclass(frozen=True)
class DeviceList:
    inputs: list[str]
    outputs: list[str]


def list_devices() -> DeviceList:
    """Enumerate available Windows audio input and output device names."""
    inputs: list[str] = []
    outputs: list[str] = []
    try:
        hostapis = sd.query_hostapis()
        default_api = int(sd.default.hostapi) if hostapis else 0
        for dev in sd.query_devices():
            if dev.get("hostapi") != default_api:
                continue
            name = str(dev.get("name", "")).strip()
            if not name:
                continue
            if int(dev.get("max_input_channels", 0)) > 0 and name not in inputs:
                inputs.append(name)
            if int(dev.get("max_output_channels", 0)) > 0 and name not in outputs:
                outputs.append(name)
    except (sd.PortAudioError, OSError, ValueError):
        return DeviceList([], [])
    return DeviceList(inputs, outputs)


def default_device_name(kind: Literal["input", "output"]) -> str:
    """Return the system default input or output device name, if known."""
    slot = 0 if kind == "input" else 1
    try:
        idx = int(sd.default.device[slot])
        if idx >= 0:
            return str(sd.query_devices(idx).get("name", "")).strip()
    except (sd.PortAudioError, OSError, ValueError, TypeError, IndexError):
        pass
    return ""


def resolve_device(name: str, kind: Literal["input", "output"]) -> int | None:
    """Resolve a configured device name to a sounddevice index or None for default."""
    if not name:
        return None
    channel_key = "max_input_channels" if kind == "input" else "max_output_channels"
    try:
        hostapis = sd.query_hostapis()
        default_api = int(sd.default.hostapi) if hostapis else 0
        for idx, dev in enumerate(sd.query_devices()):
            if (
                dev.get("hostapi") == default_api
                and str(dev.get("name", "")).strip() == name
                and int(dev.get(channel_key, 0)) > 0
            ):
                return idx
    except (sd.PortAudioError, OSError, ValueError) as exc:
        raise AudioUnavailable(f"Audio {kind} devices are unavailable.") from exc
    raise DeviceLost(f"Selected {kind} device '{name}' is disconnected.")


class UtteranceTracker:
    """Detect speech onset and end-of-utterance boundaries using Silero VAD."""

    def __init__(
        self,
        *,
        threshold: float = 0.45,
        silence_blocks: int = 24,
        min_speech_blocks: int = 6,
        max_blocks: int = 750,
        model: Any | None = None,
    ) -> None:
        self.threshold = threshold
        self.silence_blocks = silence_blocks
        self.min_speech_blocks = min_speech_blocks
        self.max_blocks = max_blocks
        self.model = model or whisper_vad.get_vad_model()
        self.preroll: deque[np.ndarray] = deque(maxlen=10)
        self.window: deque[np.ndarray] = deque(maxlen=8)
        self.captured: list[np.ndarray] = []
        self.speaking = False
        self.speech_count = 0
        self.silent_count = 0
        self.step = 0

    def reset(self) -> None:
        self.preroll.clear()
        self.window.clear()
        self.captured.clear()
        self.speaking = False
        self.speech_count = 0
        self.silent_count = 0
        self.step = 0

    def is_speech(self, chunk: np.ndarray) -> bool:
        self.window.append(chunk)
        self.step += 1
        if self.step % 2 != 0 and len(self.window) < 4:
            return float(np.sqrt(np.mean(chunk * chunk))) > 0.03
        audio = np.concatenate(list(self.window))
        probs = self.model(audio, num_samples=BLOCK_SAMPLES)
        return bool(len(probs) and float(probs[-1]) >= self.threshold)

    def feed(self, chunk: np.ndarray) -> np.ndarray | None:
        """Process one 512-sample chunk; return finalized utterance audio if complete."""
        speech = self.is_speech(chunk)
        if not self.speaking:
            self.preroll.append(chunk)
            if speech:
                self.speaking = True
                self.captured = list(self.preroll)
                self.speech_count = 1
                self.silent_count = 0
            return None

        self.captured.append(chunk)
        if speech:
            self.speech_count += 1
            self.silent_count = 0
        else:
            self.silent_count += 1

        if (
            self.silent_count >= self.silence_blocks
            or len(self.captured) >= self.max_blocks
        ):
            audio = (
                np.concatenate(self.captured)
                if self.speech_count >= self.min_speech_blocks
                else None
            )
            self.reset()
            return audio
        return None

    def flush(self) -> np.ndarray | None:
        """Return any buffered speech if Mic is turned off before silence timeout."""
        audio = (
            np.concatenate(self.captured)
            if self.speaking and self.speech_count >= self.min_speech_blocks
            else None
        )
        self.reset()
        return audio


def chunk_amplitude(chunk: np.ndarray) -> float:
    """Return normalized RMS amplitude in [0.0, 1.0]."""
    if len(chunk) == 0:
        return 0.0
    rms = float(np.sqrt(np.mean(np.square(chunk, dtype=np.float32))))
    return min(1.0, max(0.0, rms * 7.5))


class MicCapture:
    """Async microphone stream feeding 32ms mono 16kHz float32 chunks."""

    def __init__(self, device_name: str = "") -> None:
        self.device_name = device_name
        self.stream: Any | None = None
        self.queue: asyncio.Queue[np.ndarray | BaseException | None] = asyncio.Queue(
            maxsize=128
        )
        self.loop: asyncio.AbstractEventLoop | None = None

    def start(self, loop: asyncio.AbstractEventLoop) -> None:
        self.loop = loop
        dev_idx = resolve_device(self.device_name, "input")

        def callback(
            indata: np.ndarray, frames: int, time_info: Any, status: Any
        ) -> None:
            if not self.loop or self.loop.is_closed():
                return
            if status and getattr(status, "input_underflow", False):
                pass
            sample = np.array(indata[:, 0], dtype=np.float32, copy=True)
            self.loop.call_soon_threadsafe(self._push, sample)

        def finished() -> None:
            if self.loop and not self.loop.is_closed():
                self.loop.call_soon_threadsafe(self._push, None)

        try:
            self.stream = sd.InputStream(
                samplerate=SAMPLE_RATE,
                channels=1,
                dtype="float32",
                blocksize=BLOCK_SAMPLES,
                device=dev_idx,
                callback=callback,
                finished_callback=finished,
            )
            self.stream.start()
        except (sd.PortAudioError, OSError, ValueError) as exc:
            self.close()
            message = str(exc).lower()
            if "permission" in message or "access" in message or "denied" in message:
                raise AudioUnavailable(
                    "Microphone access denied. Enable microphone permission in Windows Settings."
                ) from exc
            raise AudioUnavailable(
                "Microphone unavailable or disconnected. Check your input device."
            ) from exc

    def _push(self, item: np.ndarray | BaseException | None) -> None:
        if self.queue.full():
            try:
                self.queue.get_nowait()
            except asyncio.QueueEmpty:
                pass
        try:
            self.queue.put_nowait(item)
        except asyncio.QueueFull:
            pass

    async def read(self) -> np.ndarray:
        item = await self.queue.get()
        if item is None:
            raise DeviceLost("Microphone disconnected.")
        if isinstance(item, BaseException):
            raise item
        return item

    def close(self) -> None:
        if self.stream is not None:
            try:
                self.stream.stop()
                self.stream.close()
            except (sd.PortAudioError, OSError):
                pass
            self.stream = None


async def play_pcm(
    samples: np.ndarray,
    sample_rate: int,
    device_name: str,
    cancel: asyncio.Event,
    on_amplitude: Callable[[float], None],
) -> bool:
    """Play mono float32 PCM audio with a callback buffer, amplitude updates, and barge-in."""
    if len(samples) == 0 or cancel.is_set():
        return False
    lead = np.zeros(int(sample_rate * 0.06), dtype=np.float32)
    tail = np.zeros(int(sample_rate * 0.14), dtype=np.float32)
    mono = np.concatenate(
        [lead, np.asarray(samples, dtype=np.float32).reshape(-1), tail]
    )
    dev_idx = resolve_device(device_name, "output")
    loop = asyncio.get_running_loop()

    def _worker() -> bool:
        pos = 0
        done = threading.Event()
        amp_lock = threading.Lock()
        latest_amp = 0.0

        def callback(
            outdata: np.ndarray, frames: int, time_info: Any, status: Any
        ) -> None:
            nonlocal pos, latest_amp
            if cancel.is_set() or pos >= len(mono):
                outdata.fill(0)
                raise sd.CallbackStop()
            end = min(pos + frames, len(mono))
            chunk = mono[pos:end]
            outdata[: len(chunk), 0] = chunk
            if len(chunk) < frames:
                outdata[len(chunk) :, 0] = 0
            pos = end
            with amp_lock:
                latest_amp = chunk_amplitude(chunk)
            if pos >= len(mono):
                raise sd.CallbackStop()

        try:
            with sd.OutputStream(
                samplerate=sample_rate,
                channels=1,
                dtype="float32",
                device=dev_idx,
                latency="high",
                callback=callback,
                finished_callback=done.set,
            ):
                while not done.wait(0.035):
                    if cancel.is_set():
                        return False
                    with amp_lock:
                        amp = latest_amp
                    loop.call_soon_threadsafe(on_amplitude, amp)
                return not cancel.is_set()
        except (sd.PortAudioError, OSError, ValueError) as exc:
            raise DeviceLost(
                "Audio output device unavailable or disconnected."
            ) from exc
        finally:
            loop.call_soon_threadsafe(on_amplitude, 0.0)

    return await asyncio.to_thread(_worker)


def resample_pcm(samples: np.ndarray, src_rate: int, dst_rate: int) -> np.ndarray:
    """Resample mono float32 PCM samples cleanly when sample rates differ."""
    mono = np.asarray(samples, dtype=np.float32).reshape(-1)
    if src_rate == dst_rate or len(mono) == 0:
        return mono
    dst_len = max(1, round(len(mono) * dst_rate / src_rate))
    return np.interp(
        np.linspace(0, len(mono) - 1, dst_len, dtype=np.float32),
        np.arange(len(mono), dtype=np.float32),
        mono,
    ).astype(np.float32)


def float32_to_pcm16(samples: np.ndarray) -> bytes:
    """Convert mono float32 [-1.0, 1.0] samples to little-endian signed 16-bit PCM bytes."""
    mono = np.asarray(samples, dtype=np.float32).reshape(-1)
    if len(mono) == 0:
        return b""
    clipped = np.clip(mono, -1.0, 1.0)
    return (clipped * 32767.0).astype("<i2").tobytes()


def pcm16_to_float32(raw: bytes) -> np.ndarray:
    """Convert little-endian signed 16-bit PCM bytes to mono float32 samples."""
    even = len(raw) - (len(raw) % 2)
    if even < 2:
        return np.empty(0, dtype=np.float32)
    return np.frombuffer(raw[:even], dtype="<i2").astype(np.float32) / 32768.0


def activation_chime(sample_rate: int = 24000) -> np.ndarray:
    """Generate a subtle two-note activation chime for wake-word feedback."""
    n1 = int(sample_rate * 0.055)
    n2 = int(sample_rate * 0.085)
    t1 = np.arange(n1, dtype=np.float32) / sample_rate
    t2 = np.arange(n2, dtype=np.float32) / sample_rate
    env1 = np.sin(np.pi * t1 / (n1 / sample_rate)) ** 1.5
    env2 = np.sin(np.pi * t2 / (n2 / sample_rate)) ** 1.5
    tone1 = 0.14 * env1 * np.sin(2 * np.pi * 587.33 * t1)
    tone2 = 0.16 * env2 * np.sin(2 * np.pi * 880.0 * t2)
    return np.concatenate([tone1, tone2]).astype(np.float32)


class StreamingAudioPlayer:
    """Gapless callback-driven audio player for real-time streaming PCM chunks."""

    def __init__(
        self,
        sample_rate: int,
        device_name: str,
        cancel: asyncio.Event,
        on_amplitude: Callable[[float], None],
        *,
        latency: str = "high",
        lead_ms: int = 120,
    ) -> None:
        self.sample_rate = sample_rate
        self.device_name = device_name
        self.cancel = cancel
        self.on_amplitude = on_amplitude
        self.latency = latency
        self.lead_ms = max(20, lead_ms)
        self._chunks: deque[tuple[np.ndarray, Callable[[], None] | None]] = deque()
        self._offset = 0
        self._ended = False
        self._lock = threading.Lock()
        self._done = threading.Event()
        self._stream: Any | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._latest_amp = 0.0
        self._has_pushed = False

    @property
    def current_amplitude(self) -> float:
        return self._latest_amp

    @property
    def finished(self) -> bool:
        return self._ended or self._done.is_set() or self._stream is None

    def start(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop
        dev_idx = resolve_device(self.device_name, "output")

        def callback(
            outdata: np.ndarray, frames: int, time_info: Any, status: Any
        ) -> None:
            if self.cancel.is_set():
                outdata.fill(0)
                self._latest_amp = 0.0
                raise sd.CallbackStop()
            written = 0
            amp_acc: list[np.ndarray] = []
            with self._lock:
                while written < frames and self._chunks:
                    head, on_started = self._chunks[0]
                    if self._offset == 0 and on_started is not None:
                        loop.call_soon_threadsafe(on_started)
                    avail = len(head) - self._offset
                    take = min(avail, frames - written)
                    part = head[self._offset : self._offset + take]
                    outdata[written : written + take, 0] = part
                    amp_acc.append(part)
                    written += take
                    self._offset += take
                    if self._offset >= len(head):
                        self._chunks.popleft()
                        self._offset = 0
                ended = self._ended and not self._chunks
            if written < frames:
                outdata[written:, 0] = 0
            self._latest_amp = (
                chunk_amplitude(np.concatenate(amp_acc)) if amp_acc else 0.0
            )
            if self._loop and not self._loop.is_closed():
                self._loop.call_soon_threadsafe(self.on_amplitude, self._latest_amp)
            if ended:
                raise sd.CallbackStop()

        try:
            self._stream = sd.OutputStream(
                samplerate=self.sample_rate,
                channels=1,
                dtype="float32",
                device=dev_idx,
                latency=self.latency,
                callback=callback,
                finished_callback=self._done.set,
            )
            self._stream.start()
        except (sd.PortAudioError, OSError, ValueError) as exc:
            self.close()
            raise DeviceLost(
                "Audio output device unavailable or disconnected."
            ) from exc

    def clear(self) -> None:
        """Drop any queued unplayed audio immediately (e.g., on barge-in)."""
        with self._lock:
            self._chunks.clear()
            self._offset = 0
            self._latest_amp = 0.0

    def push(self, samples: np.ndarray, on_started: Callable[[], None] | None = None) -> None:
        mono = np.asarray(samples, dtype=np.float32).reshape(-1)
        if len(mono) == 0 or self.cancel.is_set():
            return
        with self._lock:
            if not self._has_pushed:
                self._has_pushed = True
                lead = np.zeros(
                    int(self.sample_rate * (self.lead_ms / 1000.0)),
                    dtype=np.float32,
                )
                self._chunks.append((lead, on_started))
                self._chunks.append((mono, None))
            else:
                self._chunks.append((mono, on_started))

    def finish(self) -> None:
        with self._lock:
            self._chunks.append((np.zeros(int(self.sample_rate * 0.22), dtype=np.float32), None))
            self._ended = True

    async def wait_finished(self) -> bool:
        ended_empty_since = 0.0
        try:
            while not self._done.is_set():
                if self.cancel.is_set():
                    return False
                with self._lock:
                    empty = self._ended and not self._chunks
                if empty:
                    if not ended_empty_since:
                        ended_empty_since = time.monotonic()
                    elif time.monotonic() - ended_empty_since > 2.5:
                        break
                else:
                    ended_empty_since = 0.0
                await asyncio.sleep(0.03)
            return not self.cancel.is_set()
        finally:
            self.close()

    def close(self) -> None:
        with self._lock:
            self._chunks.clear()
            self._ended = True
        self._done.set()
        if self._stream is not None:
            try:
                self._stream.stop()
                self._stream.close()
            except (sd.PortAudioError, OSError):
                pass
            self._stream = None
        if self._loop and not self._loop.is_closed():
            self._loop.call_soon_threadsafe(self.on_amplitude, 0.0)
