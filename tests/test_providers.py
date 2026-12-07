import asyncio
import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import httpx
import pytest

from dot.providers import runtime
from dot.providers.client import Chunk, HTTPProvider, ProviderError, status_error
from dot.providers.profiles import Profile, defaults


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "identifier,events",
    [
        (
            "openai",
            [
                {
                    "choices": [
                        {
                            "delta": {
                                "content": "ok",
                                "tool_calls": [
                                    {
                                        "index": 0,
                                        "id": "a",
                                        "function": {"name": "note", "arguments": "{"},
                                    }
                                ],
                            }
                        }
                    ]
                },
                {
                    "choices": [
                        {
                            "delta": {
                                "tool_calls": [
                                    {"index": 0, "function": {"arguments": "}"}}
                                ]
                            },
                            "finish_reason": "tool_calls",
                        }
                    ]
                },
            ],
        ),
        (
            "gemini",
            [
                {
                    "candidates": [
                        {
                            "content": {
                                "parts": [
                                    {"text": "ok"},
                                    {"functionCall": {"name": "note", "args": {}}},
                                ]
                            },
                            "finishReason": "STOP",
                        }
                    ]
                }
            ],
        ),
        (
            "anthropic",
            [
                {
                    "type": "content_block_delta",
                    "delta": {"type": "text_delta", "text": "ok"},
                },
                {
                    "type": "content_block_start",
                    "index": 1,
                    "content_block": {"type": "tool_use", "name": "note", "id": "a"},
                },
                {
                    "type": "content_block_delta",
                    "index": 1,
                    "delta": {"type": "input_json_delta", "partial_json": "{}"},
                },
                {"type": "message_stop"},
            ],
        ),
    ],
)
async def test_native_streams(identifier: str, events: list[dict]) -> None:
    p = next(p for p in defaults() if p.id == identifier)
    data = "".join("data: " + json.dumps(e) + "\n\n" for e in events)
    transport = httpx.MockTransport(lambda request: httpx.Response(200, text=data))
    async with httpx.AsyncClient(base_url=p.url + "/", transport=transport) as client:
        events_out = [
            c
            async for c in HTTPProvider(p, client).chat_stream(
                [{"role": "user", "content": "Hello"}], []
            )
        ]
    assert [c.text for c in events_out if c.kind == "text"] == ["ok"]
    calls = [c for c in events_out if c.kind == "tool"]
    assert calls[0].name == "note" and json.loads("".join(c.text for c in calls)) == {}
    assert events_out[-1].kind == "done"


@pytest.mark.asyncio
async def test_retry_fallback_and_partial_stream(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    first, second = defaults()[:2]
    attempts = []
    partial = False

    @asynccontextmanager
    async def open_test(p: Profile) -> AsyncIterator[HTTPProvider]:
        attempts.append(p.id)

        def respond(_: httpx.Request) -> httpx.Response:
            if p == first:
                if partial:
                    return httpx.Response(
                        200,
                        text='data: {"choices":[{"delta":{"content":"partial"}}]}\n\n',
                    )
                if attempts.count(p.id) == 1:
                    raise httpx.ReadTimeout("timeout")
                return httpx.Response(429)
            return httpx.Response(
                200,
                text='data: {"candidates":[{"content":{"parts":[{"text":"ok"}]},"finishReason":"STOP"}]}\n\n',
            )

        async with httpx.AsyncClient(
            base_url=p.url + "/", transport=httpx.MockTransport(respond)
        ) as client:
            yield HTTPProvider(p, client)

    monkeypatch.setattr(runtime, "open_provider", open_test)
    assert [
        c.text
        async for _, c in runtime.conversation([first, second], [])
        if c.kind == "text"
    ] == ["ok"]
    assert attempts == [first.id, first.id, second.id]
    partial = True
    attempts.clear()
    with pytest.raises(ProviderError, match="before the reply"):
        async for _ in runtime.conversation([first, second], []):
            pass
    assert attempts == [first.id]
    for status in (401, 404):
        assert not status_error(status).transient


@pytest.mark.asyncio
async def test_cancel_closes_active_stream(monkeypatch: pytest.MonkeyPatch) -> None:
    started = asyncio.Event()
    closed = asyncio.Event()

    class Waiting:
        async def chat_stream(
            self, messages: list, tools: list
        ) -> AsyncIterator[Chunk]:
            yield Chunk("text", "partial")
            started.set()
            await asyncio.Event().wait()

    @asynccontextmanager
    async def open_test(p: Profile) -> AsyncIterator[Waiting]:
        try:
            yield Waiting()
        finally:
            closed.set()

    monkeypatch.setattr(runtime, "open_provider", open_test)

    async def run() -> None:
        async for _ in runtime.conversation(defaults(), []):
            pass

    task = asyncio.create_task(run())
    await asyncio.wait_for(started.wait(), 2)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert closed.is_set()


@pytest.mark.asyncio
async def test_gemini_calls_in_separate_events() -> None:
    profile = next(p for p in defaults() if p.id == "gemini")
    events = [
        {
            "candidates": [
                {"content": {"parts": [{"functionCall": {"name": name, "args": {}}}]}}
            ]
        }
        for name in ("system_info", "notes")
    ]
    events.append({"candidates": [{"finishReason": "STOP"}]})
    body = "".join(f"data: {json.dumps(event)}\n\n" for event in events)
    transport = httpx.MockTransport(lambda _: httpx.Response(200, text=body))
    async with httpx.AsyncClient(base_url=profile.url, transport=transport) as client:
        chunks = [c async for c in HTTPProvider(profile, client).chat_stream([], [])]
    assert [(c.index, c.name) for c in chunks if c.kind == "tool"] == [
        (0, "system_info"),
        (1, "notes"),
    ]


@pytest.mark.asyncio
async def test_gemini_tool_schema_sanitization() -> None:
    from dot.tools.registry import TOOLS

    profile = next(p for p in defaults() if p.id == "gemini")
    async with httpx.AsyncClient(base_url=profile.url) as client:
        _, body = HTTPProvider(profile, client).payload(
            [{"role": "user", "content": "hey"}],
            [t.schema() for t in TOOLS.values()],
            limit=256,
        )
    decls = body["tools"][0]["functionDeclarations"]
    by_name = {d["name"]: d for d in decls}
    assert "system_info" in by_name
    assert "parameters" not in by_name["system_info"]
    assert "create_file" in by_name
    assert "parameters" in by_name["create_file"]
    for decl in decls:
        params = decl.get("parameters")
        if params is not None:
            assert "additionalProperties" not in params
            assert params.get("properties")

