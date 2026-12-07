import asyncio
import json
import sqlite3
from collections.abc import Coroutine
from pathlib import Path
from typing import Any
from uuid import uuid4

import httpx
from PySide6.QtCore import QObject, Signal, Slot

from dot.config.secrets import CredentialUnavailable
from dot.config.settings import Settings, save
from dot.providers.client import (
    Message,
    ProviderError,
    build_messages,
    normalize_history,
)
from dot.providers.profiles import Profile
from dot.providers.runtime import conversation, open_provider, update_credentials
from dot.security.audit import Journal


class ProviderBridge(QObject):
    updated = Signal(str)
    feedback = Signal(str, str, str)
    streamed = Signal(str, str, str)

    def __init__(self, path: Path, settings: Settings, parent: QObject) -> None:
        super().__init__(parent)
        self.path = path
        self.settings = settings
        self.journal = Journal(path.with_name("desktop.sqlite3"))
        self.tasks: set[asyncio.Task[None]] = set()
        self.turn: asyncio.Task[None] | None = None
        self.history: list[Message] = normalize_history(
            [
                {"role": m["role"], "content": m["content"]}
                for m in self.journal.recent_messages(60)
                if m["role"] in {"user", "assistant"}
            ],
            limit=20,
        )

    def record_turn(self, user_text: str, assistant_text: str) -> None:
        self.history = normalize_history(
            [
                *self.history,
                {"role": "user", "content": user_text},
                {"role": "assistant", "content": assistant_text},
            ],
            limit=20,
        )

    def persist(self, **changes: Any) -> None:
        updated = Settings.model_validate({**self.settings.model_dump(), **changes})
        save(self.path, updated)
        self.settings = updated

    def launch(self, work: Coroutine[Any, Any, None]) -> asyncio.Task[None]:
        task = asyncio.get_event_loop().create_task(work)
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)
        return task

    async def shutdown(self) -> None:
        tasks = list(self.tasks)
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    @Slot()
    def refresh(self) -> None:
        self.updated.emit(self.settings.model_dump_json(exclude={"reduce_motion"}))

    @Slot(str, str, str, bool, bool)
    def configure(
        self, raw: str, key: str, headers: str, active: bool, fallback: bool
    ) -> None:
        try:
            fields = json.loads(raw)
            if fields.get("id") == "new":
                fields["id"] = "custom-" + uuid4().hex
            profile = Profile.model_validate(fields)
            items = {p.id: p for p in self.settings.providers}
            items[profile.id] = profile
            selected = self.settings.active
            if active and profile.enabled:
                selected = profile.id
            elif selected == profile.id:
                selected = ""
            update_credentials(profile, key, headers)
            self.persist(
                providers=list(items.values()), active=selected, fallback=fallback
            )
            self.refresh()
            self.feedback.emit(profile.id, "status", "Provider saved.")
        except (ValueError, TypeError, AttributeError):
            self.feedback.emit(
                "",
                "status",
                "Check the endpoint, model, options and extra headers. Remote endpoints require HTTPS.",
            )
        except (OSError, CredentialUnavailable):
            self.feedback.emit(
                "",
                "status",
                "Could not save. Check settings and Windows Credential Manager.",
            )

    @Slot(str, str)
    def activate(self, identifier: str, model: str) -> None:
        try:
            profiles = list(self.settings.providers)
            if identifier:
                idx = next(
                    i
                    for i, p in enumerate(profiles)
                    if p.id == identifier and p.enabled
                )
                profiles[idx] = Profile.model_validate(
                    {**profiles[idx].model_dump(), "model": model}
                )
            self.persist(active=identifier, providers=profiles)
        except (OSError, ValueError, StopIteration):
            self.feedback.emit("", "status", "Could not switch the active model.")
        self.refresh()

    @Slot(str, str)
    def inspect(self, identifier: str, action: str) -> None:
        profile = next((p for p in self.settings.providers if p.id == identifier), None)
        if profile and action in {"models", "test"}:
            self.launch(self.probe(profile, action))

    async def probe(self, profile: Profile, action: str) -> None:
        try:
            async with open_provider(profile) as provider:
                if action == "models":
                    names = await provider.list_models()
                    self.feedback.emit(profile.id, "models", json.dumps(names))
                else:
                    await provider.test_connection()
                    self.feedback.emit(
                        profile.id, "status", "Connection and model verified."
                    )
        except (
            ProviderError,
            CredentialUnavailable,
            httpx.HTTPError,
            OSError,
            ValueError,
            LookupError,
            TypeError,
            AttributeError,
        ) as exc:
            self.feedback.emit(profile.id, "status", self.safe_error(exc))

    @staticmethod
    def safe_error(exc: Exception) -> str:
        if isinstance(exc, (ProviderError, CredentialUnavailable)):
            return str(exc)
        return (
            "Request failed. Check the network, endpoint and provider response format."
        )

    @Slot()
    def stop(self) -> None:
        if self.turn:
            self.turn.cancel()

    @Slot(str, str)
    def submit(self, turn_id: str, text: str) -> None:
        self.stop()
        self.turn = self.launch(self.chat(turn_id, text))

    async def chat(self, turn_id: str, text: str) -> None:
        try:
            enabled = [p for p in self.settings.providers if p.enabled]
            primary = next((p for p in enabled if p.id == self.settings.active), None)
            if not primary:
                raise ProviderError("Select an enabled provider.")
            if not text.strip() or len(text) > 16000:
                raise ProviderError("Invalid message length.")
            chain = [primary] + (
                [p for p in enabled if p != primary] if self.settings.fallback else []
            )
            messages = build_messages(self.history, text, limit=20)
            reply = ""
            source = ""
            async for p, chunk in conversation(chain, messages):
                if source != p.id:
                    self.streamed.emit(turn_id, "source", p.name + " / " + p.model)
                    source = p.id
                if chunk.kind == "tool":
                    raise ProviderError("This chat session has no desktop tools.")
                if chunk.kind == "text":
                    reply += chunk.text
                    if len(reply) > 256000:
                        raise ProviderError("Response exceeded the display limit.")
                    self.streamed.emit(turn_id, "text", chunk.text)
            if not reply:
                raise ProviderError("Provider completed without reply text.")
            self.journal.add_messages(
                [("user", "YOU", text), ("assistant", source or primary.name, reply)]
            )
            self.record_turn(text, reply)
            self.streamed.emit(turn_id, "done", "")
        except sqlite3.Error:
            self.streamed.emit(
                turn_id,
                "error",
                "Reply received, but conversation history could not be saved.",
            )
        except (
            ProviderError,
            CredentialUnavailable,
            httpx.HTTPError,
            OSError,
            ValueError,
            LookupError,
            TypeError,
            AttributeError,
        ) as exc:
            self.streamed.emit(turn_id, "error", self.safe_error(exc))
