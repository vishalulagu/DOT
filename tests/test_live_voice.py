from __future__ import annotations

import asyncio
import base64
import json
from collections.abc import AsyncIterator
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

import aiohttp
import numpy as np
import pytest
from aiohttp import web
from PySide6.QtCore import QCoreApplication

from dot.config.settings import Settings, VoiceSettings, load, save
from dot.providers.profiles import defaults
from dot.tools.registry import TOOLS
from dot.ui.provider_bridge import ProviderBridge
from dot.ui.voice_bridge import VoiceBridge
from dot.voice import audio as voice_audio
from dot.voice import live as voice_live
from dot.voice import stt


def test_wake_phrase_hey_dot() -> None:
    assert stt.extract_wake_command("Hey DOT") == (True, "")
    assert stt.extract_wake_command("Hey DOT, open notepad") == (True, "open notepad")
    assert stt.extract_wake_command("Hey, dot! What is the time?") == (
        True,
        "What is the time?",
    )
    assert stt.extract_wake_command("Um hey dot check my mail") == (
        True,
        "check my mail",
    )
    assert stt.extract_wake_command("Hey Dot, list files") == (True, "list files")
    assert stt.extract_wake_command("Hey Hot") == (False, "")
    assert stt.extract_wake_command("it is very hot today") == (False, "")


def test_live_voice_settings_defaults_and_validation() -> None:
    with TemporaryDirectory(dir=Path.cwd()) as folder:
        path = Path(folder) / "settings.json"
        vs = VoiceSettings(
            wake_word=True,
            wake_phrase="Hey DOT",
            live_engine="gemini_live",
            live_model="gemini-2.5-flash-native-audio-preview-12-2025",
            live_voice="Puck",
            silence_timeout_ms=1500,
            barge_in=True,
            live_tools=True,
        )
        save(path, Settings(voice=vs))
        loaded = load(path)
        assert loaded.voice.silence_timeout_ms == 1500
        assert loaded.voice.wake_phrase == "Hey DOT"
        assert loaded.voice.live_engine == "gemini_live"

    with pytest.raises(ValueError):
        VoiceSettings(silence_timeout_ms=100)
    with pytest.raises(ValueError):
        VoiceSettings(live_engine="unknown")


def test_live_vad_gate_silence_and_barge_in() -> None:
    class FakeVad:
        def __init__(self) -> None:
            self.prob = 0.05

        def __call__(self, audio: np.ndarray, num_samples: int = 512) -> np.ndarray:
            return np.array([self.prob], dtype=np.float32)

    vad = FakeVad()
    gate = voice_live.LiveVadGate(
        silence_ms=1500,
        start_blocks=2,
        barge_in_blocks=4,
        preroll_blocks=4,
        model=vad,
    )
    assert gate.silence_blocks == 47  # 1500ms / 32ms

    quiet = np.zeros(voice_audio.BLOCK_SAMPLES, dtype=np.float32)
    loud = np.full(voice_audio.BLOCK_SAMPLES, 0.12, dtype=np.float32)

    # Pre-roll & onset
    vad.prob = 0.05
    r0 = gate.feed_listening(quiet)
    assert not r0["started"] and not r0["active"]

    vad.prob = 0.9
    r1 = gate.feed_listening(loud)
    assert not r1["started"]
    r2 = gate.feed_listening(loud)
    assert r2["started"] and r2["active"] and r2["preroll"] is not None

    # Brief ~0.5s pause (16 blocks) should NOT end the turn, and speaking resumes cleanly
    vad.prob = 0.05
    for _ in range(16):
        pause = gate.feed_listening(quiet)
        assert not pause["ended"] and pause["active"]
    assert 0.25 < pause["silence_progress"] < 0.45

    vad.prob = 0.9
    resumed = gate.feed_listening(loud)
    assert resumed["silence_progress"] == 0.0 and not resumed["ended"]

    # Full 1.5s silence (47 blocks) triggers turn end
    vad.prob = 0.05
    ended = False
    for _ in range(gate.silence_blocks):
        step = gate.feed_listening(quiet)
        if step["ended"]:
            ended = True
            break
    assert ended

    # Echo-aware barge-in: quiet bleed during loud speaker playback must NOT interrupt
    vad.prob = 0.8
    bleed = np.full(voice_audio.BLOCK_SAMPLES, 0.015, dtype=np.float32)
    for _ in range(8):
        assert gate.feed_barge_in(bleed, playback_amp=0.9) is None

    # Real user speech above adaptive energy threshold interrupts immediately
    for i in range(4):
        out = gate.feed_barge_in(loud, playback_amp=0.9)
        if i < 3:
            assert out is None
        else:
            assert out is not None and len(out) >= voice_audio.BLOCK_SAMPLES * 4


@pytest.mark.asyncio
async def test_gemini_live_websocket_protocol_and_tools() -> None:
    received: list[dict[str, Any]] = []
    pcm_out = voice_audio.float32_to_pcm16(np.full(240, 0.25, dtype=np.float32))
    b64_out = base64.b64encode(pcm_out).decode("ascii")

    async def ws_handler(request: web.Request) -> web.WebSocketResponse:
        assert request.headers.get("x-goog-api-key") == "gem-test-key"
        ws = web.WebSocketResponse()
        await ws.prepare(request)
        async for msg in ws:
            if msg.type != aiohttp.WSMsgType.TEXT:
                continue
            data = json.loads(msg.data)
            received.append(data)
            if "setup" in data:
                await ws.send_str(json.dumps({"setupComplete": {}}))
            elif "realtimeInput" in data and "activityEnd" in data["realtimeInput"]:
                await ws.send_str(
                    json.dumps(
                        {
                            "toolCall": {
                                "functionCalls": [
                                    {
                                        "id": "call-1",
                                        "name": "notes",
                                        "args": {},
                                    }
                                ]
                            }
                        }
                    )
                )
            elif "toolResponse" in data:
                await ws.send_str(
                    json.dumps(
                        {
                            "serverContent": {
                                "outputTranscription": {"text": "Here are your notes.", "finished": True},
                                "modelTurn": {
                                    "parts": [
                                        {
                                            "inlineData": {
                                                "mimeType": "audio/pcm;rate=24000",
                                                "data": b64_out,
                                            }
                                        }
                                    ]
                                },
                                "turnComplete": True,
                            }
                        }
                    )
                )
        return ws

    app = web.Application()
    app.router.add_get("/ws", ws_handler)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]  # type: ignore[union-attr]

    try:
        client = voice_live.GeminiLiveClient(
            "gem-test-key",
            "gemini-2.5-flash-native-audio-preview-12-2025",
            "Puck",
            [TOOLS["notes"].schema()],
            "You are DOT.",
            ws_url=f"ws://127.0.0.1:{port}/ws",
        )
        await client.connect()
        events_iter = client.events()
        first = await anext(events_iter)
        assert first.kind == "ready"

        await client.send_activity_start()
        await client.send_audio_chunk(np.full(512, 0.1, dtype=np.float32))
        await client.send_activity_end()

        tc = await anext(events_iter)
        assert tc.kind == "tool_calls" and tc.calls == [("call-1", "notes", {})]

        await client.send_tool_responses([("call-1", "notes", "Buy milk")])
        got_audio = False
        got_done = False
        for _ in range(4):
            ev = await anext(events_iter)
            if ev.kind == "audio":
                got_audio = ev.audio is not None and len(ev.audio) == 240
            if ev.kind == "turn_complete":
                got_done = True
                break
        assert got_audio and got_done
        assert received[0]["setup"]["realtimeInputConfig"]["automaticActivityDetection"]["disabled"] is True
        await events_iter.aclose()  # type: ignore[attr-defined]
        await client.close()
    finally:
        await runner.cleanup()


@pytest.mark.asyncio
async def test_openai_realtime_websocket_protocol_and_tools() -> None:
    received: list[dict[str, Any]] = []
    pcm_out = voice_audio.float32_to_pcm16(np.full(240, -0.25, dtype=np.float32))
    b64_out = base64.b64encode(pcm_out).decode("ascii")

    async def ws_handler(request: web.Request) -> web.WebSocketResponse:
        assert request.headers.get("Authorization") == "Bearer oai-test-key"
        ws = web.WebSocketResponse()
        await ws.prepare(request)
        await ws.send_str(json.dumps({"type": "session.created"}))
        async for msg in ws:
            if msg.type != aiohttp.WSMsgType.TEXT:
                continue
            data = json.loads(msg.data)
            received.append(data)
            typ = data.get("type")
            if typ == "session.update":
                await ws.send_str(json.dumps({"type": "session.updated"}))
            elif typ == "response.create":
                if any(r.get("type") == "conversation.item.create" for r in received):
                    await ws.send_str(json.dumps({"type": "response.output_audio.delta", "delta": b64_out}))
                    await ws.send_str(json.dumps({"type": "response.output_audio_transcript.delta", "delta": "Done."}))
                    await ws.send_str(json.dumps({"type": "response.done", "response": {"status": "completed"}}))
                else:
                    await ws.send_str(
                        json.dumps(
                            {
                                "type": "response.function_call_arguments.done",
                                "call_id": "oai-1",
                                "name": "notes",
                                "arguments": "{}",
                            }
                        )
                    )
                    await ws.send_str(json.dumps({"type": "response.done", "response": {"status": "completed"}}))
        return ws

    app = web.Application()
    app.router.add_get("/v1/realtime", ws_handler)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]  # type: ignore[union-attr]

    try:
        client = voice_live.OpenAIRealtimeClient(
            "oai-test-key",
            "gpt-realtime",
            "marin",
            [TOOLS["notes"].schema()],
            "You are DOT.",
            ws_url=f"ws://127.0.0.1:{port}/v1/realtime",
        )
        await client.connect()
        events_iter = client.events()
        ev0 = await anext(events_iter)
        assert ev0.kind == "ready"

        await client.send_activity_start()
        await client.send_audio_chunk(np.full(512, 0.1, dtype=np.float32))
        await client.send_activity_end()

        tc = await anext(events_iter)
        assert tc.kind == "tool_calls" and tc.calls == [("oai-1", "notes", {})]

        await client.send_tool_responses([("oai-1", "notes", "Buy coffee")])
        got_audio = False
        got_done = False
        for _ in range(4):
            ev = await anext(events_iter)
            if ev.kind == "audio":
                got_audio = ev.audio is not None and len(ev.audio) == 240
            if ev.kind == "turn_complete":
                got_done = True
                break
        assert got_audio and got_done
        await client.send_interrupt()
        await asyncio.sleep(0.05)
        assert any(r.get("type") == "response.cancel" for r in received)
        await events_iter.aclose()  # type: ignore[attr-defined]
        await client.close()
    finally:
        await runner.cleanup()


@pytest.mark.asyncio
async def test_live_session_chunk_streaming_silence_barge_in_and_tools(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sent_ops: list[str] = []
    states: list[str] = []
    tools_ran: list[tuple[str, dict[str, Any]]] = []
    ended_event = asyncio.Event()
    interrupt_sent = asyncio.Event()

    class FakeVad:
        def __call__(self, audio: np.ndarray, num_samples: int = 512) -> np.ndarray:
            tail = audio[-num_samples:] if len(audio) >= num_samples else audio
            prob = 0.9 if len(tail) and float(np.max(np.abs(tail))) > 0.05 else 0.05
            return np.array([prob], dtype=np.float32)

    vad = FakeVad()
    monkeypatch.setattr(voice_live.whisper_vad, "get_vad_model", lambda: vad)

    class FakeClient:
        def __init__(self) -> None:
            self.queue: asyncio.Queue[voice_live.LiveServerEvent | None] = asyncio.Queue()

        async def connect(self) -> None:
            await self.queue.put(voice_live.LiveServerEvent("ready"))

        async def send_activity_start(self) -> None:
            sent_ops.append("activity_start")

        async def send_audio_chunk(self, chunk_16k: np.ndarray) -> None:
            sent_ops.append("audio_chunk")

        async def send_activity_end(self) -> None:
            sent_ops.append("activity_end")
            # Model invokes a tool, then speaks long audio so user can barge in
            await self.queue.put(
                voice_live.LiveServerEvent("tool_calls", calls=[("c1", "notes", {})])
            )

        async def send_text(self, text: str) -> None:
            sent_ops.append(f"text:{text}")

        async def send_interrupt(self) -> None:
            sent_ops.append("interrupt")
            interrupt_sent.set()

        async def send_tool_responses(self, responses: list[tuple[str, str, str]]) -> None:
            sent_ops.append(f"tool_resp:{responses[0][0]}")
            await self.queue.put(
                voice_live.LiveServerEvent("audio", audio=np.full(2400, 0.2, dtype=np.float32))
            )

        async def events(self) -> AsyncIterator[voice_live.LiveServerEvent]:
            while True:
                ev = await self.queue.get()
                if ev is None:
                    return
                yield ev

        async def close(self) -> None:
            await self.queue.put(None)

    fake_client = FakeClient()

    class FakeMic:
        def __init__(self, name: str = "") -> None:
            self.q: asyncio.Queue[np.ndarray | None] = asyncio.Queue()

        def start(self, loop: asyncio.AbstractEventLoop) -> None:
            pass

        async def read(self) -> np.ndarray:
            item = await self.q.get()
            if item is None:
                raise voice_audio.DeviceLost("closed")
            return item

        def close(self) -> None:
            self.q.put_nowait(None)

    fake_mic = FakeMic()
    monkeypatch.setattr(voice_live, "MicCapture", lambda dev: fake_mic)

    class FakePlayer:
        def __init__(self, rate, dev, cancel, on_amp, *, latency="high") -> None:
            self.cancel = cancel
            self.cleared = False

        @property
        def current_amplitude(self) -> float:
            return 0.1

        @property
        def finished(self) -> bool:
            return False

        def start(self, loop) -> None:
            pass

        def push(self, samples, on_started=None) -> None:
            pass

        def clear(self) -> None:
            self.cleared = True

        def finish(self) -> None:
            pass

        async def wait_finished(self) -> bool:
            return True

        def close(self) -> None:
            pass

    monkeypatch.setattr(voice_live, "StreamingAudioPlayer", FakePlayer)

    async def exec_tool(name: str, args: dict[str, Any]) -> str:
        tools_ran.append((name, args))
        return "2 notes"

    target = voice_live.LiveTarget("gemini_live", None, "gemini-2.5-flash", "Puck", "k", "Gemini Live")
    cb = voice_live.LiveCallbacks(
        on_state=states.append,
        on_amplitude=lambda a: None,
        on_silence_progress=lambda p: None,
        on_transcript=lambda r, t, f: None,
        on_tool=lambda p, n, d: None,
        on_status=lambda s: None,
        on_error=lambda e: None,
        on_ended=ended_event.set,
        execute_tool=exec_tool,
    )
    # Use 800ms silence (25 blocks) for fast deterministic test timing
    cfg = VoiceSettings(silence_timeout_ms=800, barge_in=True)
    session = voice_live.LiveVoiceSession(target, cfg, cb, full_duplex=True)
    monkeypatch.setattr(session, "_build_client", lambda: fake_client)

    task = asyncio.create_task(session.run())
    await asyncio.sleep(0.05)

    # Speak for 3 blocks, then stay silent for 26 blocks (> 800ms) -> triggers send_activity_end
    loud = np.full(voice_audio.BLOCK_SAMPLES, 0.12, dtype=np.float32)
    quiet = np.zeros(voice_audio.BLOCK_SAMPLES, dtype=np.float32)
    for _ in range(3):
        await fake_mic.q.put(loud)
    for _ in range(28):
        await fake_mic.q.put(quiet)
        await asyncio.sleep(0.002)

    # Wait until Speaking state starts after tool execution
    for _ in range(50):
        if session.state == "Speaking":
            break
        await asyncio.sleep(0.01)
    assert session.state == "Speaking"
    assert tools_ran == [("notes", {})]
    assert "activity_start" in sent_ops and "audio_chunk" in sent_ops and "activity_end" in sent_ops

    # Trigger barge-in while model is speaking
    session.playback_grace_until = 0.0
    for _ in range(6):
        await fake_mic.q.put(loud)
        await asyncio.sleep(0.002)

    await asyncio.wait_for(interrupt_sent.wait(), 2.0)
    assert session.state == "Listening"

    await session.shutdown()
    await asyncio.wait_for(ended_event.wait(), 2.0)
    await asyncio.wait_for(task, 2.0)


@pytest.mark.asyncio
async def test_voice_bridge_live_lifecycle(monkeypatch: pytest.MonkeyPatch) -> None:
    app = QCoreApplication.instance() or QCoreApplication([])
    with TemporaryDirectory(dir=Path.cwd()) as folder:
        root = Path(folder)
        profile = defaults()[0]
        settings = Settings(providers=[profile])
        providers = ProviderBridge(root / "settings.json", settings, app)
        bridge = VoiceBridge(providers, app)
        try:
            events: list[dict[str, Any]] = []
            bridge.liveEvent.connect(lambda raw: events.append(json.loads(raw)))

            monkeypatch.setattr(
                "dot.ui.voice_bridge.list_devices",
                lambda: voice_audio.DeviceList(["Built-in Mic"], ["Speakers"]),
            )
            monkeypatch.setattr("dot.ui.voice_bridge.is_model_cached", lambda s: True)
            started = asyncio.Event()

            class FakeSession:
                def __init__(self, *args, **kwargs) -> None:
                    self.stopped = asyncio.Event()
                    self.play_cancel = asyncio.Event()
                    self.capture = None
                    self.player = None
                    self.state = "Listening"
                    self.muted = False

                async def run(self) -> None:
                    started.set()
                    await self.stopped.wait()

                def set_muted(self, m: bool) -> None:
                    self.muted = m

                def interrupt(self) -> None:
                    pass

                async def shutdown(self) -> None:
                    self.stopped.set()

            monkeypatch.setattr("dot.ui.voice_bridge.LiveVoiceSession", FakeSession)
            bridge.startLive(False)
            await asyncio.wait_for(started.wait(), 2.0)
            assert bridge.is_live_active()
            assert any(e["type"] == "started" for e in events)

            bridge.setLiveMuted(True)
            assert any(e["type"] == "muted" and e["value"] is True for e in events)

            bridge.stopLive()
            assert not bridge.is_live_active()
        finally:
            bridge.shutdown_sync()
            providers.deleteLater()


@pytest.mark.asyncio
async def test_live_session_half_duplex_bluetooth_and_multiturn_transcripts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    transcripts: list[tuple[str, str, bool]] = []
    mic_events: list[str] = []
    player_starts = 0
    ended_event = asyncio.Event()

    class FakeVad:
        def __call__(self, audio: np.ndarray, num_samples: int = 512) -> np.ndarray:
            return np.array([0.05], dtype=np.float32)

    monkeypatch.setattr(voice_live.whisper_vad, "get_vad_model", lambda: FakeVad())

    class FakeMic:
        def __init__(self, name: str = "") -> None:
            self.q: asyncio.Queue[np.ndarray | None] = asyncio.Queue()

        def start(self, loop: asyncio.AbstractEventLoop) -> None:
            mic_events.append("start")

        async def read(self) -> np.ndarray:
            item = await self.q.get()
            if item is None:
                raise voice_audio.DeviceLost("closed")
            return item

        def close(self) -> None:
            mic_events.append("close")
            self.q.put_nowait(None)

    monkeypatch.setattr(voice_live, "MicCapture", FakeMic)

    class FakePlayer:
        def __init__(self, rate, dev, cancel, on_amp, *, latency="high") -> None:
            self.cancel = cancel
            self._ended = False

        @property
        def current_amplitude(self) -> float:
            return 0.1

        @property
        def finished(self) -> bool:
            return self._ended

        def start(self, loop) -> None:
            nonlocal player_starts
            player_starts += 1

        def push(self, samples, on_started=None) -> None:
            pass

        def clear(self) -> None:
            self._ended = True

        def finish(self) -> None:
            self._ended = True

        async def wait_finished(self) -> bool:
            return True

        def close(self) -> None:
            self._ended = True

    monkeypatch.setattr(voice_live, "StreamingAudioPlayer", FakePlayer)

    class FakeClient:
        def __init__(self) -> None:
            self.queue: asyncio.Queue[voice_live.LiveServerEvent | None] = asyncio.Queue()

        async def connect(self) -> None:
            await self.queue.put(voice_live.LiveServerEvent("ready"))

        async def send_activity_start(self) -> None:
            pass

        async def send_audio_chunk(self, chunk_16k: np.ndarray) -> None:
            pass

        async def send_activity_end(self) -> None:
            pass

        async def send_text(self, text: str) -> None:
            await self.queue.put(
                voice_live.LiveServerEvent("output_transcript", text=f"Reply:{text}", final=False)
            )
            await self.queue.put(
                voice_live.LiveServerEvent("audio", audio=np.full(480, 0.2, dtype=np.float32))
            )
            await self.queue.put(voice_live.LiveServerEvent("turn_complete"))

        async def send_interrupt(self) -> None:
            pass

        async def send_tool_responses(self, responses: list[tuple[str, str, str]]) -> None:
            pass

        async def events(self) -> AsyncIterator[voice_live.LiveServerEvent]:
            while True:
                ev = await self.queue.get()
                if ev is None:
                    return
                yield ev

        async def close(self) -> None:
            await self.queue.put(None)

    fake_client = FakeClient()
    target = voice_live.LiveTarget("gemini_live", None, "gemini-2.5-flash", "Puck", "k", "Gemini Live")
    cb = voice_live.LiveCallbacks(
        on_state=lambda s: None,
        on_amplitude=lambda a: None,
        on_silence_progress=lambda p: None,
        on_transcript=lambda r, t, f: transcripts.append((r, t, f)),
        on_tool=lambda p, n, d: None,
        on_status=lambda s: None,
        on_error=lambda e: None,
        on_ended=ended_event.set,
        execute_tool=lambda n, a: asyncio.sleep(0, result="ok"),
    )
    session = voice_live.LiveVoiceSession(target, VoiceSettings(), cb, full_duplex=False)
    monkeypatch.setattr(session, "_build_client", lambda: fake_client)

    task = asyncio.create_task(session.run())
    await asyncio.sleep(0.05)

    # Turn 1 & Turn 2: each turn pauses BT mic for playback, resumes mic, and finalizes transcripts.
    await session.send_text("one")
    await asyncio.sleep(0.35)
    await session.send_text("two")
    await asyncio.sleep(0.35)

    assert player_starts == 2
    assert mic_events.count("start") >= 3  # initial + resumed after turn 1 + resumed after turn 2
    assert ("assistant", "Reply:one", True) in transcripts
    assert ("assistant", "Reply:two", True) in transcripts

    await session.shutdown()
    await asyncio.wait_for(ended_event.wait(), 2.0)
    await asyncio.wait_for(task, 2.0)


@pytest.mark.asyncio
async def test_live_voice_delegates_tasks_to_main_agent_with_goal(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from dot.ui.desktop_bridge import DesktopBridge

    schemas = voice_live._tool_schemas(allow_gui=True, enabled=True)
    assert [s["function"]["name"] for s in schemas] == ["delegate_task"]

    app = QCoreApplication.instance() or QCoreApplication([])
    with TemporaryDirectory(dir=Path.cwd()) as folder:
        root = Path(folder)
        profile = defaults()[0].model_copy(update={"enabled": True})
        settings = Settings(providers=[profile], active=profile.id, computer_use=True)
        providers = ProviderBridge(root / "settings.json", settings, app)
        desktop = DesktopBridge(providers, 0)
        bridge = VoiceBridge(providers, app, desktop=desktop)
        try:
            monkeypatch.setattr(
                "dot.ui.voice_bridge.list_devices",
                lambda: voice_audio.DeviceList(["Built-in Mic"], ["Speakers"]),
            )
            monkeypatch.setattr("dot.ui.voice_bridge.is_model_cached", lambda s: True)

            captured_prompts: list[str] = []
            returned_reports: list[str] = []
            started = asyncio.Event()

            async def fake_run_graph(text: str, emit, perform=None, *, hwnd: int = 0) -> None:
                captured_prompts.append(text)
                assert perform is not None
                # Simulate Main Agent running a desktop action via perform and returning final report
                emit("result", "Mr.HIT replied at 1:19 PM saying Hello Sir.")

            monkeypatch.setattr(providers, "run_graph", fake_run_graph)

            class FakeSession:
                def __init__(self, target, cfg, cb, **kwargs) -> None:
                    self.cb = cb
                    self.stopped = asyncio.Event()
                    self.play_cancel = asyncio.Event()
                    self.capture = None
                    self.player = None
                    self.state = "Listening"
                    self.muted = False

                async def run(self) -> None:
                    started.set()
                    out = await self.cb.execute_tool(
                        "delegate_task",
                        {
                            "goal": "Open WhatsApp and check Mr.HIT's latest reply.",
                            "context": "User asked in Tanglish",
                        },
                    )
                    returned_reports.append(out)
                    await self.stopped.wait()

                async def shutdown(self) -> None:
                    self.stopped.set()

            monkeypatch.setattr("dot.ui.voice_bridge.LiveVoiceSession", FakeSession)
            bridge.startLive(False)
            await asyncio.wait_for(started.wait(), 2.0)
            for _ in range(30):
                if returned_reports:
                    break
                await asyncio.sleep(0.01)

            assert len(captured_prompts) == 1
            assert "Open WhatsApp and check Mr.HIT's latest reply." in captured_prompts[0]
            assert "User asked in Tanglish" in captured_prompts[0]
            payload = json.loads(returned_reports[0])
            assert payload["status"] == "completed"
            assert payload["report"] == "Mr.HIT replied at 1:19 PM saying Hello Sir."
            bridge.stopLive()
        finally:
            bridge.shutdown_sync()
            desktop.timer.stop()
            providers.deleteLater()
