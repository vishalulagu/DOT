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

from dot.platform import desktop
from dot.security.audit import Journal
from dot.security.permissions import (
    Blocked,
    Permissions,
    Risk,
    scoped,
    validate_shell_command,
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


def tool(name: str, description: str, risk: Risk = Risk.CONFIRM, **fields: str) -> Tool:
    return Tool(name, description, risk, fields)


TOOLS = {
    t.name: t
    for t in [
        tool(
            "open_app",
            "Launch Windows Notepad or Calculator.",
            Risk.SAFE,
            app="notepad|Notepad|calculator|Calculator",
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
    ]
}


@dataclass
class Context:
    permissions: Permissions
    journal: Journal
    hwnd: int
    app_control: Callable[[str], None] | None = None


def validated(name: str, args: dict[str, Any], ctx: Context) -> dict[str, Any]:
    if name not in TOOLS:
        raise Blocked("Unknown or prohibited tool.")
    TOOLS[name].validate(args)
    resolved = dict(args)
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
        desktop.open_app(a["app"])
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
    else:
        raise Blocked("Unsupported action.")
    return "Completed."
