import asyncio
import itertools
import json
import os
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from PySide6.QtCore import QBuffer, QIODevice, QProcess, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QApplication

from dot.core.memory import MemoryManager
from dot.platform import desktop, gui
from dot.security.audit import Journal
from dot.security.permissions import (
    Blocked,
    Permissions,
    Risk,
    scoped,
    validate_shell_command,
)
from dot.tools.gmail_auth import (
    GmailAuthStore,
    parse_recipients,
    read_emails,
    reply_gmail_email,
    send_gmail_email,
    validate_header_text,
    validate_message_id,
)
from dot.tools.web import fetch, public_url, search_web


@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    risk: Risk
    fields: dict[str, str]

    def schema(self) -> dict[str, Any]:
        props = {}
        for field, kind in self.fields.items():
            spec: dict[str, Any] = {"type": "string"}
            if kind == "int":
                spec = {"type": "integer"}
            elif "|" in kind:
                spec["enum"] = kind.split("|")
            props[field] = spec
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": {
                    "type": "object",
                    "properties": props,
                    "required": list(props),
                    "additionalProperties": False,
                },
            },
        }

    def validate(self, args: dict[str, Any]) -> None:
        if set(args) != set(self.fields):
            raise Blocked("Unexpected or missing arguments.")
        for key, kind in self.fields.items():
            value = args[key]
            if kind == "int":
                if type(value) != int or not 0 <= value <= 2**32 - 1:
                    raise Blocked("Invalid integer.")
            elif (
                not isinstance(value, str)
                or not value
                or len(value) > 8192
                or "\0" in value
                or ("|" in kind and value not in kind.split("|"))
            ):
                raise Blocked("Invalid tool argument.")

    async def run(self, args: dict[str, Any], ctx: "Context") -> str:
        return await execute(self.name, args, ctx)


def tool(
    name: str, description: str, risk: Risk = Risk.CONFIRM, /, **fields: str
) -> Tool:
    return Tool(name, description, risk, fields)


TOOLS = {
    t.name: t
    for t in [
        tool(
            "open_app",
            "Open an installed Windows application by its Start menu display name, e.g. WhatsApp, Calculator or Notepad.",
            Risk.SAFE,
            app="text",
        ),
        tool(
            "windows",
            "List supported Notepad and Calculator window IDs and titles.",
            Risk.SAFE,
        ),
        tool(
            "window",
            "Close, restore or minimize a supported window.",
            hwnd="int",
            operation="close|restore|minimize",
        ),
        tool(
            "type_text",
            "Insert literal text in a Notepad editor.",
            hwnd="int",
            text="text",
        ),
        tool(
            "click_editor",
            "Click client coordinates in a Notepad editor.",
            hwnd="int",
            x="int",
            y="int",
        ),
        tool(
            "list_files",
            "List files and folders in a directory (supports full paths or aliases like Downloads, Desktop, Documents, Home).",
            Risk.SAFE,
            path="path",
        ),
        tool(
            "open_folder",
            "Open a folder in Windows Explorer (supports full paths or Desktop/Documents/Downloads aliases).",
            path="path",
        ),
        tool(
            "create_folder",
            "Create a new directory inside an existing parent folder.",
            path="path",
        ),
        tool("open_file", "Open a document in Notepad.", path="path"),
        tool(
            "read_file",
            "Display up to 8,000 characters of a text/config/code file locally.",
            path="path",
        ),
        tool(
            "create_file",
            "Create a new file. Existing files are preserved.",
            path="path",
            text="text",
        ),
        tool(
            "move_file",
            "Move a file to a new path.",
            path="path",
            destination="path",
        ),
        tool(
            "copy_file",
            "Copy a file to a new path.",
            path="path",
            destination="path",
        ),
        tool(
            "delete_file",
            "Move a file to the Windows recycle bin.",
            path="path",
        ),
        tool(
            "shell",
            "Run a Windows PowerShell command (or prefix with 'cmd:' for cmd.exe) in Ask/Full Access mode, or 'ver'/'Get-Date' in Scoped mode.",
            command="text",
        ),
        tool(
            "app_control",
            "Control DOT itself: quit (close DOT cleanly after 5 seconds), minimize, tray (hide to system tray), restore, or compact.",
            Risk.SAFE,
            action="quit|minimize|tray|restore|compact",
        ),
        tool(
            "system_info",
            "Read CPU, memory, disk, battery and network totals.",
            Risk.SAFE,
        ),
        tool(
            "volume",
            "Adjust system volume one step or toggle mute.",
            operation="up|down|mute",
        ),
        tool(
            "screenshot",
            "Save the primary screen to a new scoped PNG file.",
            path="path",
        ),
        tool("clipboard_read", "Display clipboard text locally."),
        tool("clipboard_write", "Replace clipboard text.", text="text"),
        tool("open_url", "Open an HTTPS link in the default browser.", url="url"),
        tool(
            "web_search",
            "Search Wikipedia and live news (pass crisp English search keywords) to answer current events, facts, or online queries.",
            Risk.SAFE,
            query="text",
        ),
        tool("fetch_page", "Display text from a public HTTPS page locally.", url="url"),
        tool("note", "Save a local note.", text="text"),
        tool("notes", "Display local notes."),
        tool(
            "remind",
            "Schedule a reminder or timer in seconds.",
            seconds="int",
            text="text",
        ),
        tool(
            "remember",
            "Save or update a durable fact, preference, project detail, or person in long-term memory.",
            Risk.SAFE,
            content="text",
            kind="fact|preference|project|person|episode",
            tags="text",
            importance="int",
        ),
        tool(
            "recall",
            "Search DOT's long-term memory for stored facts, preferences, or context.",
            Risk.SAFE,
            query="text",
        ),
        tool(
            "forget",
            "Delete a specific long-term memory entry by its numeric ID.",
            memory_id="int",
        ),
        tool(
            "save_instruction",
            "Save or update a standing rule in DOT's instructions memory.",
            title="text",
            content="text",
            scope="global|chat|tools",
            priority="int",
        ),
        tool(
            "record_lesson",
            "Save a self-improvement lesson from a correction, mistake, or workflow optimization.",
            Risk.SAFE,
            situation="text",
            mistake="text",
            improvement="text",
            category="correction|tool_error|workflow|preference|general",
        ),
        tool(
            "list_skills",
            "List available Markdown skills from DOT's skills folder.",
            Risk.SAFE,
        ),
        tool(
            "read_skill",
            "Read the full instructions for a named skill from DOT's skills folder.",
            Risk.SAFE,
            name="text",
        ),
        tool(
            "save_skill",
            "Create or update a SKILL.md entry in DOT's skills folder.",
            name="text",
            description="text",
            triggers="text",
            instructions="text",
        ),
        tool(
            "screen_look",
            "Capture the current screen and inspect the foreground window, open windows, and cursor coordinates.",
            Risk.SAFE,
        ),
        tool(
            "mouse_control",
            "Move or click the global Windows mouse cursor at (x, y) in the screenshot's coordinate space.",
            Risk.SAFE,
            action="move|click|double_click|right_click|middle_click|scroll_up|scroll_down",
            x="int",
            y="int",
        ),
        tool(
            "mouse_drag",
            "Drag the mouse cursor from (start_x, start_y) to (end_x, end_y) in screenshot coordinates.",
            Risk.SAFE,
            start_x="int",
            start_y="int",
            end_x="int",
            end_y="int",
        ),
        tool(
            "keyboard_control",
            "Type literal text or press a key/hotkey combo (e.g. 'Enter', 'Ctrl+C', 'Alt+Tab', 'Win+R') globally.",
            Risk.SAFE,
            action="type|press",
            value="text",
        ),
        tool(
            "read_emails",
            "Read or search Gmail inbox via Google OAuth (e.g. query='in:inbox', 'is:unread', 'from:alice@example.com', or 'id:<message_id>' for full body).",
            Risk.SAFE,
            query="text",
            limit="int",
        ),
        tool(
            "send_email",
            "Send an email via the user's OAuth-connected Gmail account. Pass attachment='none' when no file is attached.",
            Risk.CONFIRM,
            to="text",
            subject="text",
            body="text",
            attachment="text",
        ),
        tool(
            "reply_email",
            "Reply inside an existing Gmail thread by message_id (from read_emails). Pass attachment='none' when no file is attached.",
            Risk.CONFIRM,
            message_id="text",
            body="text",
            attachment="text",
        ),
    ]
}

GUI_TOOLS = frozenset(
    {"screen_look", "mouse_control", "mouse_drag", "keyboard_control"}
)


@dataclass
class Context:
    permissions: Permissions
    journal: Journal
    hwnd: int
    app_control: Callable[[str], None] | None = None
    check_current: Callable[[], None] | None = None
    memory: MemoryManager | None = None
    computer_use: bool = False
    gmail_auth: GmailAuthStore | None = None


def validated(name: str, args: dict[str, Any], ctx: Context) -> dict[str, Any]:
    if name not in TOOLS:
        raise Blocked("Unknown or prohibited tool.")
    if name in GUI_TOOLS and not ctx.computer_use:
        raise Blocked(
            "Enable GUI Control in the footer to use mouse and keyboard automation."
        )
    TOOLS[name].validate(args)
    resolved = dict(args)
    if name == "open_app" and (len(args["app"]) > 128 or not args["app"].isprintable()):
        raise Blocked("Use the application's Start menu display name.")
    for field in ("path", "destination"):
        if field in args:
            p = scoped(
                args[field],
                ctx.permissions,
                directory=name in {"open_folder", "list_files", "create_folder"},
                png=name == "screenshot",
                create=name in {"create_file", "create_folder", "screenshot"},
                open_only=name == "open_file",
            )
            if (
                field == "destination"
                or name in {"create_file", "create_folder", "screenshot"}
            ) and p.exists():
                raise Blocked("Destination already exists.")
            if (
                field == "path"
                and name not in {"create_file", "create_folder", "screenshot"}
                and not p.exists()
            ):
                raise Blocked("Target does not exist.")
            resolved[field] = str(p)
    if "url" in args:
        public_url(args["url"])
    if name == "shell":
        validate_shell_command(args["command"], ctx.permissions.mode)
    if name == "remind" and not 1 <= args["seconds"] <= 31536000:
        raise Blocked("Use 1 second to 1 year.")
    if name == "remember" and not 1 <= args["importance"] <= 5:
        raise Blocked("Importance must be between 1 and 5.")
    if name == "save_instruction" and not 1 <= args["priority"] <= 10:
        raise Blocked("Priority must be between 1 and 10.")
    if name == "forget" and args["memory_id"] < 1:
        raise Blocked("Memory ID must be positive.")
    if name == "mouse_control":
        gui.model_to_physical(args["x"], args["y"])
    if name == "mouse_drag":
        gui.model_to_physical(args["start_x"], args["start_y"])
        gui.model_to_physical(args["end_x"], args["end_y"])
    if name == "keyboard_control" and args["action"] == "press":
        gui.parse_key_combo(args["value"])
    if name == "read_emails":
        resolved["query"] = validate_header_text(args["query"], "query")
        if not 1 <= args["limit"] <= 20:
            raise Blocked("Email limit must be between 1 and 20.")
    if name == "send_email":
        resolved["to"] = ", ".join(parse_recipients(args["to"]))
        resolved["subject"] = validate_header_text(args["subject"], "subject")
        if "\0" in args["body"] or not args["body"].strip():
            raise Blocked("Email body cannot be empty.")
        raw_att = args["attachment"].strip()
        if raw_att.casefold() in {"none", "null", "na", "n/a", "-"}:
            resolved["attachment"] = "none"
        else:
            att_path = scoped(raw_att, ctx.permissions)
            if not att_path.is_file():
                raise Blocked("Attachment file does not exist.")
            resolved["attachment"] = str(att_path)
    if name == "reply_email":
        resolved["message_id"] = validate_message_id(args["message_id"])
        if "\0" in args["body"] or not args["body"].strip():
            raise Blocked("Email reply body cannot be empty.")
        raw_att = args["attachment"].strip()
        if raw_att.casefold() in {"none", "null", "na", "n/a", "-"}:
            resolved["attachment"] = "none"
        else:
            att_path = scoped(raw_att, ctx.permissions)
            if not att_path.is_file():
                raise Blocked("Attachment file does not exist.")
            resolved["attachment"] = str(att_path)
    return resolved


async def recycle(path: Path) -> None:
    # The Windows shell operation runs outside the GUI thread. Arguments are never shell code.
    worker = QProcess()
    info = path.stat()
    target = (
        ["-I", str(Path(__file__).with_name("recycle.py"))]
        if sys.prefix == sys.base_prefix
        else ["-I", "-m", "dot.tools.recycle"]
    )
    worker.start(
        sys.executable,
        [
            *target,
            str(path),
            str(info.st_ino),
            str(info.st_mtime_ns),
        ],
    )
    try:
        async with asyncio.timeout(30):
            while worker.state() != QProcess.ProcessState.NotRunning:
                await asyncio.sleep(0.03)
        if (
            worker.exitCode() != 0
            or worker.error() == QProcess.ProcessError.FailedToStart
        ):
            raise OSError("Recycle operation failed.")
    finally:
        if worker.state() != QProcess.ProcessState.NotRunning:
            worker.kill()
            worker.waitForFinished(500)


def write_new(path: Path, data: bytes) -> None:
    with path.open("xb") as out:
        try:
            out.write(data)
        except OSError:
            out.close()
            path.unlink(missing_ok=True)
            raise


def read_document(path: Path) -> bytes:
    with path.open("rb") as handle:
        return handle.read(131073)


async def execute(name: str, a: dict[str, Any], ctx: Context) -> str:
    path = Path(a.get("path", ""))
    if name == "open_app":
        if a["app"].casefold() in {"notepad", "calculator"}:
            desktop.open_app(a["app"])
        else:
            target = await asyncio.to_thread(desktop.installed_app_target, a["app"])
            if ctx.check_current:
                ctx.check_current()
            try:
                os.startfile(target)
            except OSError as exc:
                raise Blocked(f"Windows couldn't open {a['app']}.") from exc
    elif name == "windows":
        return json.dumps(desktop.find_windows(), ensure_ascii=False)
    elif name in {"window", "type_text", "click_editor"}:
        desktop.window_action(
            a["hwnd"],
            a.get(
                "operation",
                {"type_text": "type", "click_editor": "click"}.get(name, ""),
            ),
            a.get("text", ""),
            a.get("x", 0),
            a.get("y", 0),
        )
    elif name == "list_files":
        with os.scandir(path) as files:
            entries = sorted(
                itertools.islice(files, 150),
                key=lambda e: (not e.is_dir(follow_symlinks=False), e.name.casefold()),
            )
            return (
                "\n".join(
                    f"[DIR] {e.name}" if e.is_dir(follow_symlinks=False) else e.name
                    for e in entries
                )
                or "(empty)"
            )
    elif name == "create_folder":
        path.mkdir(parents=False, exist_ok=False)
    elif name == "open_file":
        desktop.open_notepad(path)
    elif name == "open_folder":
        if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(path))):
            raise OSError("Open failed.")
    elif name in {"read_file", "copy_file"}:
        data = await asyncio.to_thread(read_document, path)
        if len(data) > 131072:
            raise Blocked("Text documents are limited to 128 KiB.")
        if name == "read_file":
            if b"\x00" in data[:1024]:
                raise Blocked("Binary files cannot be displayed as text.")
            return data.decode("utf-8-sig", errors="replace")[:8000]
        write_new(Path(a["destination"]), data)
    elif name == "create_file":
        write_new(path, a["text"].encode())
    elif name == "move_file":
        path.rename(a["destination"])
    elif name == "delete_file":
        await recycle(path)
    elif name == "shell":
        kind, script = validate_shell_command(a["command"], ctx.permissions.mode)
        return await desktop.run_shell(kind, script)
    elif name == "app_control":
        if ctx.app_control:
            ctx.app_control(a["action"])
        if a["action"] == "quit":
            return "DOT will close in 5 seconds."
        return f"Executed app_control: {a['action']}."
    elif name == "system_info":
        return json.dumps(desktop.telemetry())
    elif name == "volume":
        desktop.volume(ctx.hwnd, a["operation"])
    elif name == "screenshot":
        buffer = QBuffer()
        buffer.open(QIODevice.OpenModeFlag.WriteOnly)
        screen = QApplication.primaryScreen()
        if not screen or not screen.grabWindow(0).save(buffer, "PNG"):
            raise OSError("Capture failed.")
        write_new(path, bytes(buffer.data().data()))
    elif name == "clipboard_read":
        return QApplication.clipboard().text()[:8000]
    elif name == "clipboard_write":
        QApplication.clipboard().setText(a["text"])
    elif name == "open_url":
        if not QDesktopServices.openUrl(QUrl(a["url"])):
            raise OSError("Browser unavailable.")
    elif name == "web_search":
        return await search_web(a["query"])
    elif name == "fetch_page":
        return await fetch(a["url"])
    elif name == "note":
        ctx.journal.add(a["text"])
    elif name == "notes":
        return "\n".join(ctx.journal.notes())[:8000] or "(no notes)"
    elif name == "remind":
        ctx.journal.add(a["text"], a["seconds"])
    elif name in {
        "remember",
        "recall",
        "forget",
        "save_instruction",
        "record_lesson",
        "list_skills",
        "read_skill",
        "save_skill",
    }:
        if ctx.memory is None:
            raise Blocked("Memory system is unavailable.")
        try:
            if name == "remember":
                item = ctx.memory.store.remember(
                    a["content"],
                    kind=a["kind"],
                    tags=a["tags"],
                    importance=a["importance"],
                )
                return f"Remembered (#{item.id}, {item.kind}): {item.content}"
            if name == "recall":
                items = ctx.memory.store.search_memories(a["query"], limit=8, touch=True)
                return json.dumps([item.to_dict() for item in items], ensure_ascii=False)
            if name == "forget":
                removed = ctx.memory.store.forget(a["memory_id"])
                return (
                    f"Deleted memory #{a['memory_id']}."
                    if removed
                    else f"Memory #{a['memory_id']} not found."
                )
            if name == "save_instruction":
                inst = ctx.memory.store.add_instruction(
                    a["title"],
                    a["content"],
                    scope=a["scope"],
                    priority=a["priority"],
                )
                return f"Saved instruction #{inst.id} ({inst.title})."
            if name == "record_lesson":
                lesson = ctx.memory.store.record_lesson(
                    a["situation"],
                    a["improvement"],
                    mistake="" if a["mistake"].casefold() in {"none", "n/a", "-"} else a["mistake"],
                    category=a["category"],
                )
                return f"Recorded lesson #{lesson.id}: {lesson.improvement}"
            if name == "list_skills":
                skills = [
                    {
                        "name": s.name,
                        "description": s.description,
                        "triggers": list(s.triggers),
                        "enabled": s.enabled,
                        "source": s.source,
                    }
                    for s in ctx.memory.skills.list_skills(include_disabled=True)
                ]
                return json.dumps(skills, ensure_ascii=False)
            if name == "read_skill":
                skill = ctx.memory.skills.get_skill(a["name"])
                if skill is None:
                    raise Blocked(f"Skill '{a['name']}' not found.")
                return json.dumps(skill.to_dict(), ensure_ascii=False)
            triggers = [t.strip() for t in a["triggers"].split(",") if t.strip()]
            saved = ctx.memory.skills.save_skill(
                a["name"], a["description"], a["instructions"], triggers=triggers
            )
            return f"Saved skill '{saved.name}' to {saved.path}."
        except ValueError as exc:
            raise Blocked(str(exc)) from None
    elif name == "screen_look":
        cap = gui.capture_screen(ctx.hwnd)
        return json.dumps(cap.metadata(), ensure_ascii=False)
    elif name == "mouse_control":
        return await asyncio.to_thread(
            gui.perform_mouse, a["action"], a["x"], a["y"], dot_hwnd=ctx.hwnd
        )
    elif name == "mouse_drag":
        return await asyncio.to_thread(
            gui.perform_drag,
            a["start_x"],
            a["start_y"],
            a["end_x"],
            a["end_y"],
            dot_hwnd=ctx.hwnd,
        )
    elif name == "keyboard_control":
        return await asyncio.to_thread(
            gui.perform_keyboard, a["action"], a["value"], dot_hwnd=ctx.hwnd
        )
    elif name == "read_emails":
        if ctx.gmail_auth is None:
            raise Blocked("Gmail integration is unavailable.")
        return await read_emails(ctx.gmail_auth, a["query"], a["limit"])
    elif name == "send_email":
        if ctx.gmail_auth is None:
            raise Blocked("Gmail integration is unavailable.")
        att = None if a["attachment"] == "none" else Path(a["attachment"])
        return await send_gmail_email(
            ctx.gmail_auth, a["to"], a["subject"], a["body"], attachment_path=att
        )
    elif name == "reply_email":
        if ctx.gmail_auth is None:
            raise Blocked("Gmail integration is unavailable.")
        att = None if a["attachment"] == "none" else Path(a["attachment"])
        return await reply_gmail_email(
            ctx.gmail_auth, a["message_id"], a["body"], attachment_path=att
        )
    else:
        raise Blocked("Unsupported action.")
    return "Completed."
