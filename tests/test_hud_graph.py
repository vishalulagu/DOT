"""Exercise the packaged command bar, QWebChannel and graph on DOT's Qt event loop."""

import asyncio
import json
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
import numpy as np
import pytest
from PySide6.QtWidgets import QApplication
from qasync import QEventLoop

from dot.config.settings import Settings, VoiceSettings
from dot.providers import runtime
from dot.providers.client import HTTPProvider
from dot.providers.profiles import defaults
from dot.tools import registry
from dot.ui.main_window import MainWindow


def test_hud_chat_after_direct_command(
    qt_application: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    profile = defaults()[0].model_copy(update={"enabled": True})
    settings = Settings(
        providers=[profile], active=profile.id, voice=VoiceSettings(tts_enabled=False)
    )
    requests = []

    def respond(request: httpx.Request) -> httpx.Response:
        requests.append(json.loads(request.content))
        event = {
            "choices": [
                {
                    "delta": {"content": "System info was displayed."},
                    "finish_reason": "stop",
                }
            ]
        }
        return httpx.Response(200, text=f"data: {json.dumps(event)}\n\n")

    @asynccontextmanager
    async def fake_provider(p):
        async with httpx.AsyncClient(
            base_url=p.url + "/", transport=httpx.MockTransport(respond)
        ) as client:
            yield HTTPProvider(p, client)

    monkeypatch.setattr(runtime, "open_provider", fake_provider)
    window = MainWindow(tmp_path / "settings.json", settings, smoke_test=True)

    async def exercise() -> None:
        ready = asyncio.Event()
        window.bridge.connected.connect(ready.set)
        window.load_hud()
        await ready.wait()
        idle = asyncio.Event()
        window.desktop.activity.connect(
            lambda kind, _: idle.set() if kind == "idle" else None
        )
        # Drive the real voice-to-HUD path, holding the audio-device callback and
        # replacing Windows activation so the test never opens the user's app.
        observed = []
        playable = asyncio.Event()
        start_playback = []

        class Player:
            def __init__(self, *args):
                pass

            def start(self, loop):
                pass

            def push(self, samples, on_started):
                if on_started:
                    start_playback.append(on_started)
                    playable.set()

            def finish(self):
                pass

            async def wait_finished(self):
                return True

            def close(self):
                pass

        async def synthesize(line, config):
            observed.append(("voice", line))
            return np.ones(128, dtype=np.float32), 24000, "test", ""

        monkeypatch.setattr("dot.ui.voice_bridge.StreamingAudioPlayer", Player)
        monkeypatch.setattr("dot.ui.voice_bridge.synthesize", synthesize)
        monkeypatch.setattr(
            registry.desktop, "installed_app_target", lambda name: "registered:" + name
        )
        monkeypatch.setattr(
            registry.os, "startfile", lambda target: observed.append(("launch", target))
        )
        window.providers.persist(
            voice=VoiceSettings(tts_enabled=True, realtime_voice=False)
        )
        window.desktop.activity.connect(
            lambda kind, line: (
                observed.append((kind, line))
                if kind in {"result", "progress"}
                else None
            )
        )
        idle.clear()
        window.voice.transcriptReady.emit("WhatsApp open pannu", "ta")
        await playable.wait()
        assert observed == [
            ("progress", "WhatsApp open panren."),
            ("voice", "WhatsApp open panren."),
        ]
        start_playback[0]()
        await idle.wait()
        if window.voice.speak_task:
            await window.voice.speak_task
        assert observed[2:] == [
            ("launch", "registered:whatsapp"),
            ("result", "WhatsApp open pannitten."),
            ("voice", "WhatsApp open pannitten."),
        ]
        assert window.providers.history[-1]["content"] == "WhatsApp open pannitten."
        assert not requests
        window.providers.persist(voice=VoiceSettings(tts_enabled=False))
        idle.clear()

        window.page.runJavaScript(
            "byId('input').value='/tool system_info {}'; byId('command').requestSubmit()"
        )
        await idle.wait()
        done = asyncio.Event()
        window.providers.streamed.connect(
            lambda _, kind, __: done.set() if kind in {"done", "error"} else None
        )
        window.page.runJavaScript(
            "byId('toolsToggle').click()",
            0,
            lambda _: window.voice.transcriptReady.emit("What just happened?", "en"),
        )
        await done.wait()
        assert [m["content"] for m in requests[0]["messages"][1:]] == [
            "WhatsApp open pannu",
            "WhatsApp open pannitten.",
            "/tool system_info {}",
            "Completed actions: system_info.",
            "What just happened?",
        ]
        assert window.providers.history[-1]["content"] == "System info was displayed."

        window.clear_history()
        assert window.providers.history == []

    with QEventLoop(qt_application) as loop:
        try:
            loop.run_until_complete(asyncio.wait_for(exercise(), timeout=20))
        finally:
            loop.run_until_complete(window.providers.shutdown())
            window.quit_app()
