import asyncio
import json
import sqlite3
import time
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

import httpx
import psutil
from PySide6.QtCore import QObject, QTimer, Signal, Slot

from dot.core.narration import progress_line
from dot.platform.desktop import ShellCommandError, guard_paths, telemetry
from dot.providers.client import ProviderError
from dot.security.permissions import (
    AccessMode,
    Blocked,
    Permissions,
    Risk,
    checked_root,
    evaluate_policy,
)
from dot.tools.gmail_auth import GmailAuthStore, send_gmail_email
from dot.tools.registry import TOOLS, Context, validated
from dot.ui.provider_bridge import ProviderBridge


class DesktopBridge(QObject):
    approval = Signal(str, str)
    dismiss = Signal(str)
    activity = Signal(str, str)
    snapshot = Signal(str)
    policyChanged = Signal(str)
    appControlRequested = Signal(str)
    emailFeedback = Signal(bool, str)

    def __init__(self, providers: ProviderBridge, hwnd: int) -> None:
        super().__init__(providers)
        self.providers = providers
        self.hwnd = hwnd
        self.announce: Callable[[str], Awaitable[None]] | None = None
        self.journal = providers.journal
        self.pending: tuple[str, asyncio.Future[bool]] | None = None
        self.task: asyncio.Task[None] | None = None
        self.hotkey = False
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.tick)
        self.timer.start(1000)
        self.net: tuple[float, float] | None = None
        self.gmail_auth = GmailAuthStore(providers.path.parent)
        self.gmail_auth_task: asyncio.Task[None] | None = None

    @property
    def context(self) -> Context:
        return Context(
            self.providers.settings.permissions,
            self.journal,
            self.hwnd,
            self.appControlRequested.emit,
            memory=self.providers.memory,
            computer_use=self.providers.settings.computer_use,
            gmail_auth=self.gmail_auth,
        )

    @Slot(result=str)
    def configuration(self) -> str:
        return json.dumps(
            {
                "policy": self.context.permissions.model_dump(),
                "tools": {k: v.risk for k, v in TOOLS.items()},
                "hotkey": self.hotkey,
                "stopHotkey": self.providers.settings.stop_hotkey,
                "computerUse": self.providers.settings.computer_use,
                "audit": self.journal.recent(),
                "history": self.journal.recent_messages(40),
            }
        )

    @Slot(int, result=str)
    def auditPage(self, offset: int) -> str:
        return json.dumps(self.journal.recent(offset))

    @Slot(str, result=str)
    def configure(self, raw: str) -> str:
        try:
            p = Permissions.model_validate_json(raw)
            roots = [str(checked_root(r)) for r in p.roots]
            if set(p.overrides) - TOOLS.keys():
                raise ValueError()
            self.providers.persist(permissions=p.model_copy(update={"roots": roots}))
            self.policyChanged.emit(p.mode.value)
            return "Permissions saved."
        except (ValueError, OSError):
            return "Invalid permissions. Choose existing local work folders."

    @Slot(str, result=str)
    def setAccessMode(self, mode: str) -> str:
        try:
            selected = AccessMode(mode)
            updated = self.context.permissions.model_copy(update={"mode": selected})
            self.providers.persist(permissions=updated)
            self.policyChanged.emit(selected.value)
            self.activity.emit("status", f"Access mode · {selected.value}")
            return f"Access mode set to {selected.value}."
        except (ValueError, OSError):
            return "Could not update access mode."

    @Slot(bool, result=str)
    def setComputerUse(self, enabled: bool) -> str:
        try:
            flag = bool(enabled)
            self.providers.persist(computer_use=flag)
            msg = f"GUI Computer Use {'ON' if flag else 'OFF'}."
            self.activity.emit("status", msg)
            return msg
        except (OSError, ValueError):
            return "Could not update GUI Computer Use setting."

    @Slot(result=str)
    def emailState(self) -> str:
        return json.dumps(self.gmail_auth.status_summary())

    @Slot(str, str, result=str)
    def configureGmailAuth(self, client_id: str, client_secret: str) -> str:
        try:
            cid = client_id.strip() or str(
                (self.gmail_auth.load() or {}).get("client_id", "")
            ).strip()
            self.gmail_auth.save_client_credentials(cid, client_secret)
            return "Google OAuth credentials saved securely via Windows DPAPI."
        except Blocked as exc:
            return str(exc)
        except (ValueError, OSError) as exc:
            return f"Could not save Google OAuth credentials: {exc}"

    @Slot(str, result=str)
    def importGmailCredentialsJson(self, raw_json: str) -> str:
        try:
            parsed = json.loads(raw_json)
            if not isinstance(parsed, dict):
                raise TypeError("Expected JSON object.")
            block = parsed.get("installed") or parsed.get("web") or parsed
            if not isinstance(block, dict):
                raise TypeError("Missing OAuth client details.")
            cid = str(block.get("client_id", "")).strip()
            secret = str(block.get("client_secret", "")).strip()
            self.gmail_auth.save_client_credentials(cid, secret)
            return "Imported Google credentials JSON securely via Windows DPAPI."
        except Blocked as exc:
            return str(exc)
        except (ValueError, TypeError, OSError):
            return "Invalid Google credentials JSON. Download a Desktop app OAuth JSON from Google Cloud Console."

    @Slot()
    def gmailSignIn(self) -> None:
        if self.gmail_auth_task and not self.gmail_auth_task.done():
            self.gmail_auth_task.cancel()
        self.gmail_auth_task = self.providers.launch(self._run_gmail_signin())

    async def _run_gmail_signin(self) -> None:
        try:
            summary = await self.gmail_auth.start_sign_in()
            who = summary.get("email") or "Gmail account"
            self.emailFeedback.emit(True, f"Connected Gmail as {who}.")
        except asyncio.CancelledError:
            self.emailFeedback.emit(False, "Google sign-in canceled.")
        except Blocked as exc:
            self.emailFeedback.emit(False, str(exc))

    @Slot()
    def gmailCancelAuth(self) -> None:
        if self.gmail_auth_task and not self.gmail_auth_task.done():
            self.gmail_auth_task.cancel()
            self.gmail_auth_task = None

    @Slot(bool)
    def gmailDisconnect(self, clear_client: bool) -> None:
        self.providers.launch(self._run_gmail_disconnect(clear_client))

    async def _run_gmail_disconnect(self, clear_client: bool) -> None:
        await self.gmail_auth.disconnect(clear_client=clear_client)
        msg = (
            "Disconnected Gmail and cleared saved OAuth credentials."
            if clear_client
            else "Disconnected Gmail session."
        )
        self.emailFeedback.emit(True, msg)

    @Slot()
    def testEmail(self) -> None:
        self.providers.launch(self._run_test_email())

    async def _run_test_email(self) -> None:
        try:
            _, email = await self.gmail_auth.valid_access_token()
            if not email:
                raise Blocked("Connected Gmail email address unavailable.")
            result = await send_gmail_email(
                self.gmail_auth,
                email,
                "DOT Gmail OAuth Verification",
                "Your DOT Desktop Assistant Gmail OAuth connection is working.",
            )
            self.emailFeedback.emit(True, result)
        except Blocked as exc:
            self.emailFeedback.emit(False, str(exc))

    @Slot()
    def tick(self) -> None:
        try:
            stats = telemetry()
            now = time.monotonic()
            count = stats["network"]
            stats["mbps"] = (
                0
                if not self.net
                else max(
                    0, (count - self.net[0]) * 8 / 1e6 / max(0.001, now - self.net[1])
                )
            )
            self.net = (count, now)
            self.snapshot.emit(
                json.dumps({"stats": stats, "timers": self.journal.timers()})
            )
            for note in self.journal.due():
                self.activity.emit("reminder", note)
        except (OSError, sqlite3.Error, psutil.Error):
            self.activity.emit("status", "Telemetry or reminders unavailable.")

    @Slot(str, bool)
    def decide(self, identifier: str, allow: bool) -> None:
        if (
            self.pending
            and self.pending[0] == identifier
            and not self.pending[1].done()
        ):
            self.pending[1].set_result(allow)

    def cancel(self) -> None:
        if self.task is not None and self.task is self.providers.turn:
            self.providers.stop()
        if self.pending:
            self.dismiss.emit(self.pending[0])
            self.pending[1].cancel()
            self.pending = None

    @Slot()
    def cancelTurn(self) -> None:
        self.cancel()
        self.task = None

    @Slot()
    def stop(self) -> None:
        self.cancel()
        self.providers.stop()
        self.providers.emit_stage(
            {"phase": "stop", "label": "Stopped", "detail": "Emergency stop", "icon": "stop"}
        )
        self.activity.emit("stop", "Emergency stop")

    @Slot(str)
    def submit(self, text: str) -> None:
        self.cancel()
        self.task = self.providers.start_turn(self.run_turn(text))

    async def run_turn(self, text: str) -> None:
        try:
            await self.providers.run_graph(
                text, self.activity.emit, self.perform, hwnd=self.hwnd
            )
        except (
            ValueError,
            OSError,
            TimeoutError,
            sqlite3.Error,
            RuntimeError,
            ProviderError,
            httpx.HTTPError,
            LookupError,
            TypeError,
        ) as exc:
            self.activity.emit(
                "result",
                str(exc)
                if isinstance(exc, (Blocked, ProviderError, ShellCommandError))
                else "Desktop request failed. Check the arguments, provider and tool log.",
            )
        finally:
            task = asyncio.current_task()
            if (
                task is not None
                and not task.cancelling()
                and task is self.task
                and task is self.providers.turn
            ):
                self.providers.emit_stage(
                    {
                        "phase": "idle",
                        "label": "Standby",
                        "detail": "Ready for command",
                        "icon": "idle",
                    }
                )
                self.activity.emit("idle", "")
                if self.providers.settings.memory.auto_reflect:
                    self.providers.launch(self.providers._maybe_auto_reflect())

    @staticmethod
    def _tool_visual(name: str) -> tuple[str, str]:
        if name == "screen_look":
            return "screen", "screen"
        if name in {"mouse_control", "mouse_drag"}:
            return "gui", "mouse"
        if name == "keyboard_control":
            return "gui", "keyboard"
        if name in {"web_search", "fetch_page", "open_url"}:
            return "web", "web"
        if name in {"send_email", "reply_email", "read_emails"}:
            return "tool", "mail"
        if name in {
            "list_files",
            "read_file",
            "create_file",
            "move_file",
            "copy_file",
            "delete_file",
            "open_folder",
            "open_file",
        }:
            return "tool", "file"
        if name in {
            "remember",
            "recall",
            "forget",
            "save_instruction",
            "record_lesson",
            "list_skills",
            "read_skill",
            "save_skill",
        }:
            return "tool", "memory"
        return "tool", "tool"

    async def perform(
        self, request: str, name: str, args: dict[str, Any], direct: bool
    ) -> str:
        generation = self.providers.turn_generation
        ident = self.journal.begin(
            name if name in TOOLS else "unknown",
            {k: v for k, v in args.items() if k in TOOLS[name].fields}
            if name in TOOLS
            else {},
        )
        outcome = "failed"
        try:
            ctx = self.context
            values = validated(name, args, ctx)
            tool = TOOLS[name]
            minimum = tool.risk
            if name == "open_app" and values["app"].casefold() not in {
                "whatsapp",
                "notepad",
                "calculator",
            }:
                minimum = Risk.CONFIRM
            paths = [
                Path(v)
                for k, v in values.items()
                if k in {"path", "destination", "attachment"}
                and not (k == "attachment" and v == "none")
            ]
            risk, reason = evaluate_policy(
                ctx.permissions, name, minimum, direct, paths
            )
            if risk == Risk.BLOCKED:
                raise Blocked(reason or "This tool is blocked.")
            snapshot = {
                k: Path(v).stat()
                for k, v in values.items()
                if k in {"path", "destination", "attachment"}
                and not (k == "attachment" and v == "none")
                and Path(v).exists()
            }
            if risk == Risk.CONFIRM:
                self.providers.emit_stage(
                    {
                        "phase": "approval",
                        "label": "Awaiting Approval",
                        "detail": f"Confirm {name}",
                        "icon": "approval",
                        "tool": name,
                    }
                )
                future = asyncio.get_running_loop().create_future()
                self.pending = (ident, future)
                payload: dict[str, Any] = {
                    "tool": name,
                    "arguments": values,
                }
                if reason:
                    payload["warning"] = reason
                self.approval.emit(
                    ident,
                    json.dumps(payload, ensure_ascii=False, indent=2),
                )
                try:
                    if not await asyncio.wait_for(future, 60):
                        outcome = "denied"
                        raise Blocked("Action declined.")
                except TimeoutError:
                    outcome = "expired"
                    raise Blocked("Approval expired.") from None
                finally:
                    if self.pending and self.pending[0] == ident:
                        self.pending = None
                    self.dismiss.emit(ident)
            if generation != self.providers.turn_generation:
                raise asyncio.CancelledError()
            line = progress_line(request, name, values)
            phase, icon = self._tool_visual(name)
            detail = line
            if name == "mouse_control":
                detail = f"{values['action'].replace('_', ' ').title()} ({values['x']}, {values['y']})"
            elif name == "mouse_drag":
                detail = f"Drag ({values['start_x']}, {values['start_y']}) → ({values['end_x']}, {values['end_y']})"
            elif name == "keyboard_control":
                detail = (
                    f"Press {values['value']}"
                    if values["action"] == "press"
                    else f"Type {len(values['value'])} char(s)"
                )
            self.providers.emit_stage(
                {
                    "phase": phase,
                    "label": name.replace("_", " ").title(),
                    "detail": detail,
                    "icon": icon,
                    "tool": name,
                }
            )
            self.activity.emit("progress", line)
            if self.announce:
                await self.announce(line)
            if generation != self.providers.turn_generation:
                raise asyncio.CancelledError()
            fresh = self.context

            def check_current() -> None:
                if generation != self.providers.turn_generation:
                    raise asyncio.CancelledError()
                if fresh.permissions != self.providers.settings.permissions:
                    raise Blocked("Permissions changed.")

            fresh.check_current = check_current
            with guard_paths(paths, name not in {"move_file", "delete_file"}):
                fresh_values = validated(name, args, fresh)
                fresh_risk, _ = evaluate_policy(
                    fresh.permissions, name, minimum, direct, paths
                )
                if (
                    fresh.permissions != ctx.permissions
                    or fresh_values != values
                    or fresh_risk != risk
                ):
                    raise Blocked("Target or permissions changed.")
                for key, old in snapshot.items():
                    new = Path(values[key]).stat()
                    if (old.st_ino, old.st_mtime_ns) != (new.st_ino, new.st_mtime_ns):
                        raise Blocked("Target changed. Request the action again.")
                result = await tool.run(values, fresh)
            outcome = "approved and completed" if risk == Risk.CONFIRM else "completed"
            if name in {"remember", "save_instruction", "record_lesson", "save_skill"}:
                kind_map = {
                    "remember": "memory",
                    "save_instruction": "instruction",
                    "record_lesson": "lesson",
                    "save_skill": "skill",
                }
                self.providers.emit_stage(
                    {
                        "phase": "memory",
                        "label": "Memory Updated",
                        "detail": result[:160],
                        "icon": "memory",
                        "tool": name,
                        "memoryEvent": True,
                        "memoryKind": kind_map[name],
                        "memoryText": result[:200],
                    }
                )
            return result
        except Blocked as exc:
            if outcome == "failed":
                outcome = "blocked"
            if self.providers.settings.memory.auto_learn:
                lesson = self.providers.memory.store.observe_tool_outcome(
                    name, args, success=False, error=str(exc)
                )
                if lesson is not None:
                    self.providers.emit_stage(
                        {
                            "phase": "memory",
                            "label": "Self-Improvement Learned",
                            "detail": lesson.improvement,
                            "icon": "memory",
                            "memoryEvent": True,
                            "memoryKind": "lesson",
                            "memoryText": f"When: {lesson.situation} → {lesson.improvement}",
                        }
                    )
            raise
        except (ShellCommandError, OSError) as exc:
            if self.providers.settings.memory.auto_learn:
                lesson = self.providers.memory.store.observe_tool_outcome(
                    name, args, success=False, error=str(exc)
                )
                if lesson is not None:
                    self.providers.emit_stage(
                        {
                            "phase": "memory",
                            "label": "Self-Improvement Learned",
                            "detail": lesson.improvement,
                            "icon": "memory",
                            "memoryEvent": True,
                            "memoryKind": "lesson",
                            "memoryText": f"When: {lesson.situation} → {lesson.improvement}",
                        }
                    )
            raise
        except asyncio.CancelledError:
            outcome = "stopped"
            raise
        finally:
            self.journal.finish(ident, outcome)
            self.activity.emit("status", name + " · " + outcome)
