import asyncio
import json
import re
import sqlite3
import time
from pathlib import Path
from typing import Any

import httpx
import psutil
from PySide6.QtCore import QObject, QTimer, Signal, Slot

from dot.core.agent import direct_call, propose
from dot.platform.desktop import ShellCommandError, guard_paths, telemetry
from dot.providers.client import ProviderError, build_messages
from dot.providers.runtime import conversation
from dot.security.permissions import (
    AccessMode,
    Blocked,
    Permissions,
    Risk,
    checked_root,
    evaluate_policy,
)
from dot.tools.registry import TOOLS, Context, validated
from dot.ui.provider_bridge import ProviderBridge

LOCAL_OUTPUT_TOOLS = frozenset(
    {"read_file", "fetch_page", "clipboard_read", "list_files", "notes"}
)
_PSEUDO_TOOL_CALL = re.compile(
    r"<\s*tool[ _]?call\b[^>]*>.*?</\s*tool[ _]?call\s*>",
    re.IGNORECASE | re.DOTALL,
)


def _clean_reply(text: str) -> str:
    return _PSEUDO_TOOL_CALL.sub("", text).strip()


class DesktopBridge(QObject):
    approval = Signal(str, str)
    dismiss = Signal(str)
    activity = Signal(str, str)
    snapshot = Signal(str)
    policyChanged = Signal(str)
    appControlRequested = Signal(str)

    def __init__(self, providers: ProviderBridge, hwnd: int) -> None:
        super().__init__(providers)
        self.providers = providers
        self.hwnd = hwnd
        self.journal = providers.journal
        self.pending: tuple[str, asyncio.Future[bool]] | None = None
        self.task: asyncio.Task[None] | None = None
        self.hotkey = False
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.tick)
        self.timer.start(1000)
        self.net: tuple[float, float] | None = None

    @property
    def context(self) -> Context:
        return Context(
            self.providers.settings.permissions,
            self.journal,
            self.hwnd,
            self.appControlRequested.emit,
        )

    @Slot(result=str)
    def configuration(self) -> str:
        return json.dumps(
            {
                "policy": self.context.permissions.model_dump(),
                "tools": {k: v.risk for k, v in TOOLS.items()},
                "hotkey": self.hotkey,
                "stopHotkey": self.providers.settings.stop_hotkey,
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
        if self.task:
            self.task.cancel()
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
        self.activity.emit("stop", "Emergency stop")

    @Slot(str)
    def submit(self, text: str) -> None:
        self.cancel()
        self.providers.stop()
        self.task = self.providers.launch(self.run_turn(text))

    async def run_turn(self, text: str) -> None:
        try:
            if len(text) > 16000:
                raise Blocked("Command exceeds the length limit.")
            direct = direct_call(text)
            profile = None
            request = text[4:].strip() if text.startswith("/do ") else text.strip()
            if direct:
                calls = [direct]
            else:
                if not request:
                    raise Blocked("Describe the desktop action after /do.")
                profile = next(
                    (
                        p
                        for p in self.providers.settings.providers
                        if p.enabled and p.id == self.providers.settings.active
                    ),
                    None,
                )
                if not profile:
                    raise Blocked(
                        "Select an enabled provider to plan a desktop request, or use a direct command."
                    )
                reply, calls = await propose(profile, request, self.providers.history)
                if not calls:
                    answer = _clean_reply(reply) or "No action proposed."
                    self.activity.emit("result", answer)
                    self.journal.add_messages(
                        [("user", "YOU", text), ("assistant", profile.name, answer)]
                    )
                    self.providers.record_turn(text, answer)
            completed = []
            local_outputs = []
            observations: list[dict[str, Any]] = []
            for name, args in calls:
                # Yield between proposals so STOP can discard the remainder.
                await asyncio.sleep(0)
                result = await self.perform(text, name, args, direct is not None)
                has_local_output = (
                    name in LOCAL_OUTPUT_TOOLS and result.strip() != "Completed."
                )
                if has_local_output or not profile:
                    self.activity.emit("result", result[:12000])
                    local_outputs.append(result[:12000])
                if name in {"system_info", "web_search", "shell", "windows"}:
                    if name == "shell" and result.strip() == "Completed.":
                        observations.append(
                            {"tool": name, "data": {"status": "succeeded (exit code 0)"}}
                        )
                    else:
                        snippet_text = result[:8000]
                        try:
                            parsed: Any = json.loads(snippet_text)
                        except ValueError:
                            parsed = snippet_text
                        observations.append({"tool": name, "data": parsed})
                completed.append(name)
            if completed:
                rows: list[tuple[str, str, str]] = [("user", "YOU", text)]
                if local_outputs:
                    rows.append(
                        ("desktop", "DOT · Desktop", "\n".join(local_outputs)[:12000])
                    )
                self.journal.add_messages(rows)
            if profile and completed:
                prompt = (
                    "Reply concisely and directly in the user's language (default English, Tanglish, or Tamil matching the user; another language only if the user used it). "
                    "Use clean Markdown where helpful. Every tool in `Completed tools` executed and succeeded without error (if `shell` ran, it exited with code 0). "
                    "Confirm the completed action directly — never tell the user to check their screen or claim you cannot confirm whether a succeeded launch/action worked. "
                    "NEVER emit raw `<tool call>`, `<name>`, `<parameters>`, or pseudo-tool XML/JSON blocks in your text reply.\n"
                    + (
                        "Verified observations (JSON): "
                        + json.dumps(observations, ensure_ascii=False)
                        + "\nRely strictly on these verified values (prefer recent live search facts/dates over older training knowledge) and cite concise source titles where relevant."
                        if observations
                        else "Detailed local data outputs (files, notes, webpage text) remain displayed only in the local console; acknowledge the completed action clearly without inventing unseen text."
                    )
                    + "\nCompleted tools (succeeded): "
                    + json.dumps(completed)
                    + "\nUser request: "
                    + request
                )
                answer = ""
                async for _, chunk in conversation(
                    [profile], build_messages(self.providers.history, prompt)
                ):
                    if chunk.kind == "text":
                        answer += chunk.text
                    if len(answer) > 8192:
                        break
                answer = _clean_reply(answer)
                if answer:
                    self.activity.emit("result", answer)
                    self.journal.add_message("assistant", profile.name, answer)
                    self.providers.record_turn(text, answer)
                else:
                    fallback = f"Completed actions: {', '.join(completed)}."
                    if not local_outputs:
                        self.activity.emit("result", fallback)
                        self.journal.add_message("desktop", "DOT · Desktop", fallback)
                    self.providers.record_turn(text, fallback)
            elif completed:
                self.providers.record_turn(
                    text, f"Completed actions: {', '.join(completed)}."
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
            if self.task == asyncio.current_task():
                self.activity.emit("idle", "")

    async def perform(
        self, request: str, name: str, args: dict[str, Any], direct: bool
    ) -> str:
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
            paths = [Path(v) for k, v in values.items() if k in {"path", "destination"}]
            risk, reason = evaluate_policy(
                ctx.permissions, name, tool.risk, direct, paths
            )
            if risk == Risk.BLOCKED:
                raise Blocked(reason or "This tool is blocked.")
            snapshot = {
                k: Path(v).stat()
                for k, v in values.items()
                if k in {"path", "destination"} and Path(v).exists()
            }
            if risk == Risk.CONFIRM:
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
            fresh = self.context
            with guard_paths(paths, name not in {"move_file", "delete_file"}):
                fresh_values = validated(name, args, fresh)
                fresh_risk, _ = evaluate_policy(
                    fresh.permissions, name, tool.risk, direct, paths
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
            return result
        except Blocked:
            if outcome == "failed":
                outcome = "blocked"
            raise
        except asyncio.CancelledError:
            outcome = "stopped"
            raise
        finally:
            self.journal.finish(ident, outcome)
            self.activity.emit("status", name + " · " + outcome)
