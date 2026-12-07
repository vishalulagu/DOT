import asyncio
import json
from collections.abc import Iterator
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
import pytest
from PySide6.QtCore import QCoreApplication

from dot.config.settings import Settings, VoiceSettings, load, save
from dot.providers.profiles import defaults
from dot.ui.provider_bridge import ProviderBridge
from dot.ui.voice_bridge import VoiceBridge
from dot.voice import audio as voice_audio
from dot.voice import stt, tts


@pytest.fixture
def voice_bridge() -> Iterator[VoiceBridge]:
    app = QCoreApplication.instance() or QCoreApplication([])
    with TemporaryDirectory(dir=Path.cwd()) as folder:
        root = Path(folder)
        profile = defaults()[0]
        settings = Settings(providers=[profile])
        providers = ProviderBridge(root / "settings.json", settings, app)
        bridge = VoiceBridge(providers, app)
        yield bridge
        bridge.shutdown_sync()
        providers.deleteLater()


def test_voice_settings_persistence_and_validation() -> None:
    with TemporaryDirectory(dir=Path.cwd()) as folder:
        path = Path(folder) / "settings.json"
        voice = VoiceSettings(
            stt_model="base",
            language="ta",
            wake_word=True,
            tts_engine="auto",
            tts_speed=1.25,
            network_tts=True,
        )
        save(path, Settings(voice=voice))
        loaded = load(path)
        assert loaded.voice == voice
    with pytest.raises(ValueError):
        VoiceSettings(tts_speed=5.0)
    with pytest.raises(ValueError):
        VoiceSettings(language="fr")


def test_utterance_tracker_and_wake_phrase() -> None:
    class FakeVad:
        def __init__(self) -> None:
            self.calls = 0

        def __call__(self, audio: np.ndarray, num_samples: int = 512) -> np.ndarray:
            self.calls += 1
            # Speech for chunks 2..9, then silence.
            prob = 0.9 if 2 <= self.calls <= 9 else 0.05
            return np.array([prob], dtype=np.float32)

    tracker = voice_audio.UtteranceTracker(
        silence_blocks=3, min_speech_blocks=3, model=FakeVad()
    )
    chunk = np.zeros(voice_audio.BLOCK_SAMPLES, dtype=np.float32)
    finalized = None
    for _ in range(15):
        out = tracker.feed(chunk)
        if out is not None:
            finalized = out
            break
    assert finalized is not None and len(finalized) >= voice_audio.BLOCK_SAMPLES * 6

    tracker2 = voice_audio.UtteranceTracker(
        silence_blocks=24, min_speech_blocks=3, model=FakeVad()
    )
    for _ in range(6):
        assert tracker2.feed(chunk) is None
    flushed = tracker2.flush()
    assert flushed is not None and len(flushed) >= voice_audio.BLOCK_SAMPLES * 3

    assert stt.extract_wake_command("Hey DOT, open notepad") == (True, "open notepad")
    assert stt.extract_wake_command("Hey DOT") == (True, "")
    assert stt.extract_wake_command("list files") == (False, "")


@pytest.mark.asyncio
async def test_tts_priority_and_network_gate(monkeypatch: pytest.MonkeyPatch) -> None:
    with TemporaryDirectory(dir=Path.cwd()) as folder:
        root = Path(folder)
        model = root / "ta_IN-test.onnx"
        model.write_bytes(b"fake")
        Path(str(model) + ".json").write_text(
            json.dumps({"language": {"code": "ta_IN"}}), encoding="utf-8"
        )
        piper_list = tts.list_piper_voices(root)
        assert len(piper_list) == 1 and piper_list[0].language == "ta"
        monkeypatch.setattr(tts, "list_piper_voices", lambda: piper_list)
        monkeypatch.setattr(
            tts,
            "_synthesize_piper_sync",
            lambda text, path, speed: (np.ones(240, dtype=np.float32), 22050),
        )
        samples, rate, engine, _ = await tts.synthesize(
            "வணக்கம்", VoiceSettings(tts_engine="auto", network_tts=True)
        )
        assert engine == "piper" and rate == 22050 and len(samples) == 240

    monkeypatch.setattr(tts, "list_piper_voices", list)
    with pytest.raises(tts.TtsUnavailable, match="network service"):
        await tts.synthesize("Hello", VoiceSettings(tts_engine="edge", network_tts=False))

    monkeypatch.setattr(
        tts,
        "_synthesize_edge",
        lambda text, vid, speed: asyncio.sleep(
            0, result=(np.ones(240, dtype=np.float32), 24000)
        ),
    )
    _, _, engine, label = await tts.synthesize(
        "வணக்கம்", VoiceSettings(tts_engine="auto", network_tts=True)
    )
    assert engine == "edge" and "Tamil" in label

    monkeypatch.setattr(
        tts,
        "list_sapi_voices",
        lambda: [tts.VoiceOption("sapi-en", "English SAPI", "pyttsx3", "en", True)],
    )
    monkeypatch.setattr(
        tts,
        "_synthesize_sapi_sync",
        lambda text, vid, speed: (np.ones(160, dtype=np.float32), 22050),
    )
    _, _, engine, note = await tts.synthesize(
        "வணக்கம்", VoiceSettings(tts_engine="auto", network_tts=False)
    )
    assert engine == "pyttsx3" and "No offline Tamil voice" in note


@pytest.mark.asyncio
async def test_voice_bridge_permission_denial_wake_fallback_and_barge_in(
    voice_bridge: VoiceBridge, monkeypatch: pytest.MonkeyPatch
) -> None:
    statuses: list[str] = []
    states: list[str] = []
    voice_bridge.statusChanged.connect(statuses.append)
    voice_bridge.stateChanged.connect(states.append)

    monkeypatch.setattr(
        "dot.ui.voice_bridge.is_model_cached", lambda size: False
    )
    voice_bridge.configure(json.dumps({"wake_word": True, "stt_model": "small"}))
    ok, note = voice_bridge._wake_ready()
    assert not ok and "Push-to-Talk" in note

    voice_bridge.toggleMic()
    assert any("not downloaded" in s.lower() for s in statuses)
    assert voice_bridge.state == "Idle"

    monkeypatch.setattr("dot.ui.voice_bridge.is_model_cached", lambda size: True)

    class DeniedMic:
        def __init__(self, name: str = "") -> None:
            pass

        def start(self, loop: asyncio.AbstractEventLoop) -> None:
            raise voice_audio.AudioUnavailable("Microphone access denied.")

        def close(self) -> None:
            pass

    monkeypatch.setattr("dot.ui.voice_bridge.MicCapture", DeniedMic)
    voice_bridge.toggleMic()
    await asyncio.sleep(0.05)
    assert any("denied" in s.lower() for s in statuses)
    assert states[-1] == "Idle"

    started = asyncio.Event()

    async def slow_synth(text: str, settings: VoiceSettings):
        return np.ones(24000, dtype=np.float32), 24000, "pyttsx3", ""

    async def slow_play(samples, rate, dev, cancel, on_amp):
        started.set()
        while not cancel.is_set():
            await asyncio.sleep(0.01)
        return False

    monkeypatch.setattr("dot.ui.voice_bridge.synthesize", slow_synth)
    monkeypatch.setattr("dot.ui.voice_bridge.play_pcm", slow_play)
    voice_bridge.speak("Testing barge-in cancellation.")
    await asyncio.wait_for(started.wait(), 2)
    assert voice_bridge.state == "Speaking"
    voice_bridge.bargeIn()
    await asyncio.sleep(0.05)
    assert voice_bridge.speak_cancel.is_set()
    assert voice_bridge.state == "Idle"
