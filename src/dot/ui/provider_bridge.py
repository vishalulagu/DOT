import asyncio
import json
import sqlite3
from collections.abc import Callable, Coroutine
from pathlib import Path
from typing import Any
from uuid import uuid4

import httpx
from langsmith import tracing_context
from PySide6.QtCore import QObject, QUrl, Signal, Slot
from PySide6.QtGui import QDesktopServices

from dot.config.secrets import CredentialUnavailable
from dot.config.settings import Settings, save
from dot.core.memory import MemoryManager
from dot.core.tool_agent import Perform, TurnContext
from dot.core.workflow import TURN_GRAPH
from dot.providers.chatgpt_auth import ChatGPTAuthStore
from dot.providers.client import Message, ProviderError
from dot.providers.profiles import Profile, defaults
from dot.providers.runtime import open_provider, set_auth_data_dir, update_credentials
from dot.security.audit import Journal


class ProviderBridge(QObject):
    turnStarted = Signal()
    updated = Signal(str)
    feedback = Signal(str, str, str)
    streamed = Signal(str, str, str)
    stageChanged = Signal(str)

    def __init__(self, path: Path, settings: Settings, parent: QObject) -> None:
        super().__init__(parent)
        self.path = path
        existing_ids = {p.id for p in settings.providers}
        missing = [p for p in defaults() if p.id not in existing_ids]
        if missing:
            settings = settings.model_copy(
                update={"providers": [*settings.providers, *missing]}
            )
        self.settings = settings
        set_auth_data_dir(path.parent)
        self.chatgpt_auth = ChatGPTAuthStore(path.parent)
        self.journal = Journal(path.with_name("desktop.sqlite3"))
        repo_skills = Path(__file__).resolve().parents[3] / "skills"
        extra_roots = (repo_skills,) if repo_skills.is_dir() else ()
        self.memory = MemoryManager(
            path.with_name("desktop.sqlite3"),
            path.parent / "skills",
            settings.memory,
            extra_skill_roots=extra_roots,
        )
        self.tasks: set[asyncio.Task[None]] = set()
        self.turn: asyncio.Task[None] | None = None
        self.auth_task: asyncio.Task[None] | None = None
        self.turn_generation = 0
        self._turn_lock = asyncio.Lock()

    def emit_stage(self, payload: dict[str, Any]) -> None:
        self.stageChanged.emit(json.dumps(payload, ensure_ascii=False))

    @property
    def history(self) -> list[Message]:
        return self.journal.conversation_history()

    def start_turn(self, work: Coroutine[Any, Any, None]) -> asyncio.Task[None]:
        self.stop()
        self.turnStarted.emit()
        self.turn = self.launch(work)
        return self.turn

    async def run_graph(
        self,
        text: str,
        emit: Callable[[str, str], None],
        perform: Perform | None = None,
        *,
        hwnd: int = 0,
    ) -> None:
        generation = self.turn_generation
        owner = asyncio.current_task()

        def check_active() -> None:
            if generation != self.turn_generation or (owner and owner.cancelling()):
                raise asyncio.CancelledError()

        async with self._turn_lock:
            check_active()
            enabled = [p for p in self.settings.providers if p.enabled]
            profiles = [p for p in enabled if p.id == self.settings.active]
            if profiles and self.settings.fallback and perform is None:
                profiles.extend(p for p in enabled if p.id != self.settings.active)
            context = TurnContext(
                self.journal,
                profiles,
                emit,
                check_active,
                perform,
                self.memory,
                self.emit_stage,
                computer_use=bool(self.settings.computer_use and perform is not None),
                hwnd=hwnd,
            )
            # DOT transcripts, approvals and local tool data belong on this machine.
            with tracing_context(enabled=False):
                try:
                    await TURN_GRAPH.ainvoke({"text": text}, context=context)
                finally:
                    # A provider can report a transport error while its stream closes.
                    # Suppress late errors and completion signals from replaced turns.
                    check_active()

    def persist(self, **changes: Any) -> None:
        updated = Settings.model_validate({**self.settings.model_dump(), **changes})
        save(self.path, updated)
        self.settings = updated
        if "memory" in changes:
            self.memory.update_settings(updated.memory, self.path.parent / "skills")

    def active_profiles(self) -> list[Profile]:
        enabled = [p for p in self.settings.providers if p.enabled]
        profiles = [p for p in enabled if p.id == self.settings.active]
        if profiles and self.settings.fallback:
            profiles.extend(p for p in enabled if p.id != self.settings.active)
        return profiles

    async def _maybe_auto_reflect(self) -> None:
        if not self.settings.memory.auto_reflect:
            return
        profiles = self.active_profiles()
        if not profiles:
            return
        self.emit_stage(
            {
                "phase": "reflect",
                "label": "Self-Reflection",
                "detail": "Distilling memories & lessons…",
                "icon": "memory",
            }
        )
        try:
            counts = await self.memory.reflect_turn(profiles[:1], self.history)
            total = sum(counts.values())
            if total > 0:
                latest_lessons = self.memory.store.list_lessons(include_disabled=False, limit=1)
                detail = (
                    f"When: {latest_lessons[0].situation} → {latest_lessons[0].improvement}"
                    if latest_lessons and counts["lessons"]
                    else f"+{counts['memories']} memories, +{counts['instructions']} rules, +{counts['lessons']} lessons"
                )
                self.emit_stage(
                    {
                        "phase": "memory",
                        "label": "Self-Improvement Updated",
                        "detail": detail,
                        "icon": "memory",
                        "memoryEvent": True,
                        "memoryKind": "reflection",
                        "memoryText": detail,
                    }
                )
        except (
            ProviderError,
            CredentialUnavailable,
            httpx.HTTPError,
            OSError,
            sqlite3.Error,
            ValueError,
        ):
            pass
        finally:
            self.emit_stage(
                {"phase": "idle", "label": "Standby", "detail": "Ready for command", "icon": "idle"}
            )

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
        payload = self.settings.model_dump(exclude={"reduce_motion"})
        payload["chatgptAuth"] = self.chatgpt_auth.session_summary()
        self.updated.emit(json.dumps(payload))

    @Slot(bool)
    def chatgptSignIn(self, reconsent: bool = False) -> None:
        if self.auth_task and not self.auth_task.done():
            self.auth_task.cancel()
        self.feedback.emit(
            "chatgpt_auth",
            "status",
            "Opening browser for ChatGPT Plus sign-in…",
        )
        self.auth_task = self.launch(self._chatgpt_sign_in(reconsent))

    @Slot()
    def chatgptCancelAuth(self) -> None:
        if self.auth_task and not self.auth_task.done():
            self.auth_task.cancel()
            self.feedback.emit("chatgpt_auth", "status", "ChatGPT sign-in cancelled.")

    @Slot()
    def chatgptSignOut(self) -> None:
        if self.auth_task and not self.auth_task.done():
            self.auth_task.cancel()
        self.launch(self._chatgpt_sign_out())

    @Slot()
    def chatgptOpenSettings(self) -> None:
        QDesktopServices.openUrl(QUrl("https://chatgpt.com/#settings"))

    async def _chatgpt_sign_in(self, reconsent: bool) -> None:
        try:
            summary = await self.chatgpt_auth.sign_in(reconsent=reconsent)
            profiles = list(self.settings.providers)
            idx = next(
                (i for i, p in enumerate(profiles) if p.id == "chatgpt_auth"), None
            )
            if idx is not None:
                cur = profiles[idx]
                profiles[idx] = cur.model_copy(
                    update={"enabled": True, "model": cur.model or "gpt-5"}
                )
            selected = self.settings.active or "chatgpt_auth"
            self.persist(providers=profiles, active=selected)
            self.refresh()
            who = summary.get("email") or summary.get("name") or "ChatGPT"
            self.feedback.emit(
                "chatgpt_auth",
                "status",
                f"Authenticated as {who}. Fetching available models…",
            )
            target = next((p for p in profiles if p.id == "chatgpt_auth"), None)
            if target is not None:
                await self.probe(target, "models")
        except asyncio.CancelledError:
            self.feedback.emit("chatgpt_auth", "status", "ChatGPT sign-in cancelled.")
        except (
            ProviderError,
            CredentialUnavailable,
            httpx.HTTPError,
            OSError,
            ValueError,
        ) as exc:
            self.feedback.emit("chatgpt_auth", "status", self.safe_error(exc))
        finally:
            if self.auth_task == asyncio.current_task():
                self.auth_task = None

    async def _chatgpt_sign_out(self) -> None:
        await self.chatgpt_auth.disconnect()
        profiles = list(self.settings.providers)
        idx = next((i for i, p in enumerate(profiles) if p.id == "chatgpt_auth"), None)
        if idx is not None:
            profiles[idx] = profiles[idx].model_copy(update={"enabled": False})
        selected = "" if self.settings.active == "chatgpt_auth" else self.settings.active
        self.persist(providers=profiles, active=selected)
        self.refresh()
        self.feedback.emit("chatgpt_auth", "status", "Disconnected ChatGPT Auth.")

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
        self.turn_generation += 1
        if self.turn and not self.turn.done() and not self.turn.cancelling():
            self.turn.cancel()

    @Slot(str, str)
    def submit(self, turn_id: str, text: str) -> None:
        self.start_turn(self.chat(turn_id, text))

    async def chat(self, turn_id: str, text: str) -> None:
        try:
            await self.run_graph(
                text, lambda kind, value: self.streamed.emit(turn_id, kind, value)
            )
            self.streamed.emit(turn_id, "done", "")
            if self.settings.memory.auto_reflect:
                self.launch(self._maybe_auto_reflect())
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
            self.emit_stage(
                {"phase": "idle", "label": "Standby", "detail": "Ready for command", "icon": "idle"}
            )
            self.streamed.emit(turn_id, "error", self.safe_error(exc))
