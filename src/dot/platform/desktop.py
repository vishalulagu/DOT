import asyncio
import ctypes
import os
import subprocess
from collections.abc import Iterator
from contextlib import ExitStack, contextmanager
from ctypes import wintypes
from pathlib import Path
from typing import Any

import psutil
import pythoncom
import pywintypes
import win32com.client
import win32con
import win32file
import win32gui
import win32process

from dot.security.permissions import Blocked

SYSTEM = Path(os.environ["SystemRoot"]) / "System32"
HOTKEY_ID = 0x4407
HOTKEY_PTT_ID = 0x4408
FILE_READ_ATTRIBUTES = 0x0080
FILE_FLAG_OPEN_REPARSE_POINT = 0x00200000

_MODIFIERS = {
    "alt": win32con.MOD_ALT,
    "ctrl": win32con.MOD_CONTROL,
    "control": win32con.MOD_CONTROL,
    "shift": win32con.MOD_SHIFT,
    "win": win32con.MOD_WIN,
}
_KEYS: dict[str, int] = {
    "esc": win32con.VK_ESCAPE,
    "escape": win32con.VK_ESCAPE,
    "space": win32con.VK_SPACE,
    **{f"f{n}": getattr(win32con, f"VK_F{n}") for n in range(1, 13)},
    **{chr(c).lower(): c for c in range(ord("A"), ord("Z") + 1)},
    **{chr(c): c for c in range(ord("0"), ord("9") + 1)},
}


def parse_hotkey(spec: str) -> tuple[int, int]:
    """Parse a global shortcut like 'Ctrl+Alt+Esc' into (Win32 modifiers, vk)."""
    parts = [p.strip().lower() for p in spec.split("+") if p.strip()]
    if len(parts) < 2:
        raise ValueError("Shortcut requires at least one modifier and one key.")
    mods = 0x4000  # MOD_NOREPEAT
    for mod in parts[:-1]:
        if mod not in _MODIFIERS:
            raise ValueError(f"Unsupported modifier: {mod}")
        mods |= _MODIFIERS[mod]
    key = parts[-1]
    if key not in _KEYS:
        raise ValueError(f"Unsupported key: {key}")
    return mods, _KEYS[key]


def register_hotkey(hwnd: int, hotkey_id: int, spec: str) -> bool:
    try:
        mods, vk = parse_hotkey(spec)
    except ValueError:
        return False
    return bool(
        ctypes.windll.user32.RegisterHotKey(wintypes.HWND(hwnd), hotkey_id, mods, vk)
    )


def register_stop(hwnd: int, spec: str = "Ctrl+Alt+Esc") -> bool:
    return register_hotkey(hwnd, HOTKEY_ID, spec)


def unregister_stop(hwnd: int) -> None:
    ctypes.windll.user32.UnregisterHotKey(wintypes.HWND(hwnd), HOTKEY_ID)


def register_ptt(hwnd: int, spec: str = "Ctrl+Alt+Space") -> bool:
    return register_hotkey(hwnd, HOTKEY_PTT_ID, spec)


def unregister_ptt(hwnd: int) -> None:
    ctypes.windll.user32.UnregisterHotKey(wintypes.HWND(hwnd), HOTKEY_PTT_ID)


def is_stop_message(address: int) -> bool:
    msg = wintypes.MSG.from_address(address)
    return msg.message == win32con.WM_HOTKEY and msg.wParam == HOTKEY_ID


def is_ptt_message(address: int) -> bool:
    msg = wintypes.MSG.from_address(address)
    return msg.message == win32con.WM_HOTKEY and msg.wParam == HOTKEY_PTT_ID


def open_notepad(path: Path | None = None) -> None:
    exe = SYSTEM / "notepad.exe"
    subprocess.Popen([str(exe), *([str(path)] if path else [])], cwd=SYSTEM)


def open_app(name: str) -> None:
    if name.casefold() == "notepad":
        open_notepad()
    elif name.casefold() == "calculator":
        subprocess.Popen([str(SYSTEM / "calc.exe")], cwd=SYSTEM)
    else:
        raise Blocked("Unsupported application.")


def installed_app_target(name: str) -> str:
    """Resolve a display name against Windows' registered AppsFolder entries."""
    pythoncom.CoInitialize()
    try:
        folder = win32com.client.Dispatch("Shell.Application").NameSpace("shell:AppsFolder")
        matches = {
            str(app_id)
            for item in folder.Items()
            if item.Name.casefold() == name.casefold()
            if (app_id := item.ExtendedProperty("System.AppUserModel.ID"))
        }
    except (pywintypes.com_error, AttributeError) as exc:
        raise Blocked("The Windows app list is unavailable.") from exc
    finally:
        pythoncom.CoUninitialize()
    if not matches:
        raise Blocked(f"Windows couldn't find an installed app named {name}.")
    if len(matches) > 1:
        raise Blocked(f"Multiple installed apps match {name}. Use a distinct Start menu name.")
    return "shell:AppsFolder\\" + matches.pop()


def find_windows(editors_only: bool = False) -> dict[int, str]:
    windows: dict[int, str] = {}

    def visit(hwnd: int, _: Any) -> bool:
        if win32gui.IsWindowVisible(hwnd) and not win32gui.GetWindow(
            hwnd, win32con.GW_OWNER
        ):
            _, pid = win32process.GetWindowThreadProcessId(hwnd)
            try:
                exe = Path(psutil.Process(pid).exe())
            except psutil.Error:
                return True
            apps = Path(os.environ["ProgramFiles"]) / "WindowsApps"
            packaged = exe.is_relative_to(apps) and exe.relative_to(apps).parts[
                0
            ].lower().startswith("microsoft.windowsnotepad_")
            calculator = (
                exe.is_relative_to(apps)
                and exe.relative_to(apps)
                .parts[0]
                .lower()
                .startswith("microsoft.windowscalculator_")
                and exe.name.lower() in {"calculatorapp.exe", "calculator.exe"}
            )
            editor = win32gui.GetClassName(hwnd) == "Notepad" and (
                exe == SYSTEM / "notepad.exe"
                or (packaged and exe.name.lower() == "notepad.exe")
            )
            if editor or (calculator and not editors_only):
                windows[hwnd] = win32gui.GetWindowText(hwnd)
        return True

    win32gui.EnumWindows(visit, None)
    return windows


def window_action(
    hwnd: int, operation: str, text: str = "", x: int = 0, y: int = 0
) -> None:
    if hwnd not in find_windows(editors_only=operation in {"click", "type"}):
        raise Blocked("Select a supported window ID. Text and clicks require Notepad.")
    if operation == "close":
        win32gui.PostMessage(hwnd, win32con.WM_CLOSE, 0, 0)
    elif operation in {"minimize", "restore"}:
        win32gui.ShowWindow(
            hwnd,
            win32con.SW_MINIMIZE if operation == "minimize" else win32con.SW_RESTORE,
        )
    else:
        editors: list[int] = []

        def visit(child: int, _: Any) -> bool:
            if win32gui.IsWindowVisible(child) and (
                win32gui.GetClassName(child) or ""
            ).lower() in {"edit", "richeditd2dpt", "richedit50w"}:
                editors.append(child)
            return True

        win32gui.EnumChildWindows(hwnd, visit, None)
        if len(editors) != 1:
            raise Blocked("A single visible Notepad editor is required.")
        target = editors[0]
        if operation == "type":
            buffer = ctypes.create_unicode_buffer(text)
            win32gui.SendMessageTimeout(
                target,
                win32con.EM_REPLACESEL,
                1,
                ctypes.addressof(buffer),
                win32con.SMTO_ABORTIFHUNG,
                200,
            )
        elif operation == "click":
            _, _, width, height = win32gui.GetClientRect(target)
            if not (0 <= x < width and 0 <= y < height):
                raise Blocked("Click lies outside the editor.")
            pos = x | (y << 16)
            win32gui.PostMessage(
                target, win32con.WM_LBUTTONDOWN, win32con.MK_LBUTTON, pos
            )
            win32gui.PostMessage(target, win32con.WM_LBUTTONUP, 0, pos)


def volume(hwnd: int, action: str) -> None:
    code = {"up": 10, "down": 9, "mute": 8}[action]
    win32gui.SendMessageTimeout(
        hwnd, 0x0319, hwnd, code << 16, win32con.SMTO_ABORTIFHUNG, 200
    )


COMMANDS = {
    "ver": (SYSTEM / "cmd.exe", ["/d", "/c", "ver"]),
    "Get-Date": (
        SYSTEM / "WindowsPowerShell/v1.0/powershell.exe",
        ["-NoLogo", "-NoProfile", "-NonInteractive", "-Command", "Get-Date -Format o"],
    ),
}


class ShellCommandError(RuntimeError):
    """A command ran and reported failure."""


async def run_shell(kind: str, script: str) -> str:
    if kind == "cmd":
        exe = SYSTEM / "cmd.exe"
        args = ["/d", "/c", script]
    else:
        exe = SYSTEM / "WindowsPowerShell/v1.0/powershell.exe"
        args = ["-NoLogo", "-NoProfile", "-NonInteractive", "-Command", script]
    process = await asyncio.create_subprocess_exec(
        str(exe),
        *args,
        cwd=str(Path.home()),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )
    try:
        async with asyncio.timeout(15):
            raw_out, raw_err = await process.communicate()
        stdout = raw_out.decode(errors="replace").strip()
        stderr = raw_err.decode(errors="replace").strip()
        if process.returncode != 0:
            detail = stderr or stdout
            message = f"Command exited with code {process.returncode}."
            raise ShellCommandError(f"{message}\n{detail[:8000]}" if detail else message)
        return (stdout or stderr or "Completed.")[:8000]
    finally:
        if process.returncode is None:
            process.kill()
            await process.wait()


async def diagnostic(command: str) -> str:
    exe, args = COMMANDS[command]
    return await run_shell(
        "cmd" if exe.name.lower() == "cmd.exe" else "powershell",
        args[-1],
    )


def telemetry() -> dict[str, float]:
    mem = psutil.virtual_memory()
    disk = psutil.disk_usage(str(SYSTEM.anchor))
    battery = psutil.sensors_battery()
    return {
        "cpu": psutil.cpu_percent(),
        "memory": mem.used,
        "memoryTotal": mem.total,
        "disk": disk.used,
        "diskTotal": disk.total,
        "network": psutil.net_io_counters().bytes_recv,
        "battery": battery.percent if battery else -1,
    }


@contextmanager
def guard_paths(paths: list[Path], pin_leaf: bool) -> Iterator[None]:
    """Keep ancestors from being renamed or substituted during dispatch."""
    with ExitStack() as stack:
        seen: set[Path] = set()
        for path in paths:
            components = list(reversed(path.parents))
            if pin_leaf and path.exists():
                components.append(path)
            for component in components:
                if component == Path(component.anchor) or component in seen:
                    continue
                seen.add(component)
                handle = win32file.CreateFile(
                    str(component),
                    FILE_READ_ATTRIBUTES,
                    win32con.FILE_SHARE_READ | win32con.FILE_SHARE_WRITE,
                    None,
                    win32con.OPEN_EXISTING,
                    win32con.FILE_FLAG_BACKUP_SEMANTICS | FILE_FLAG_OPEN_REPARSE_POINT,
                    None,
                )
                stack.callback(handle.Close)
                if (
                    win32file.GetFileInformationByHandle(int(handle))[0]
                    & win32con.FILE_ATTRIBUTE_REPARSE_POINT
                ):
                    raise Blocked("Redirected paths are blocked.")
        yield
