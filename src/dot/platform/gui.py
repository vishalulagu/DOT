"""Windows GUI automation (SendInput mouse/keyboard, DPI coordinate mapping, and fast JPEG screen capture)."""

from __future__ import annotations

import base64
import ctypes
import time
from ctypes import wintypes
from dataclasses import dataclass
from typing import Any

import psutil
import win32con
import win32gui
import win32process
from PySide6.QtCore import QBuffer, QIODevice, Qt
from PySide6.QtWidgets import QApplication

from dot.security.permissions import Blocked

ULONG_PTR = ctypes.c_size_t

INPUT_MOUSE = 0
INPUT_KEYBOARD = 1

MOUSEEVENTF_MOVE = 0x0001
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_RIGHTDOWN = 0x0008
MOUSEEVENTF_RIGHTUP = 0x0010
MOUSEEVENTF_MIDDLEDOWN = 0x0020
MOUSEEVENTF_MIDDLEUP = 0x0040
MOUSEEVENTF_WHEEL = 0x0800
MOUSEEVENTF_VIRTUALDESK = 0x4000
MOUSEEVENTF_ABSOLUTE = 0x8000

KEYEVENTF_EXTENDEDKEY = 0x0001
KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_UNICODE = 0x0004

SM_XVIRTUALSCREEN = 76
SM_YVIRTUALSCREEN = 77
SM_CXVIRTUALSCREEN = 78
SM_CYVIRTUALSCREEN = 79
GA_ROOT = 2

_SENSITIVE_PROCS = frozenset(
    {
        "consent.exe",
        "credentialuibroker.exe",
        "lockapp.exe",
        "logonui.exe",
        "1password.exe",
        "bitwarden.exe",
        "keepass.exe",
        "keepassxc.exe",
    }
)
_EXTENDED_VKS = frozenset(
    {
        win32con.VK_INSERT,
        win32con.VK_DELETE,
        win32con.VK_HOME,
        win32con.VK_END,
        win32con.VK_PRIOR,
        win32con.VK_NEXT,
        win32con.VK_LEFT,
        win32con.VK_UP,
        win32con.VK_RIGHT,
        win32con.VK_DOWN,
        win32con.VK_LWIN,
        win32con.VK_RWIN,
    }
)
_VK_MAP: dict[str, int] = {
    "ctrl": win32con.VK_CONTROL,
    "control": win32con.VK_CONTROL,
    "shift": win32con.VK_SHIFT,
    "alt": win32con.VK_MENU,
    "win": win32con.VK_LWIN,
    "windows": win32con.VK_LWIN,
    "super": win32con.VK_LWIN,
    "enter": win32con.VK_RETURN,
    "return": win32con.VK_RETURN,
    "tab": win32con.VK_TAB,
    "esc": win32con.VK_ESCAPE,
    "escape": win32con.VK_ESCAPE,
    "space": win32con.VK_SPACE,
    "backspace": win32con.VK_BACK,
    "back": win32con.VK_BACK,
    "delete": win32con.VK_DELETE,
    "del": win32con.VK_DELETE,
    "insert": win32con.VK_INSERT,
    "home": win32con.VK_HOME,
    "end": win32con.VK_END,
    "pageup": win32con.VK_PRIOR,
    "pgup": win32con.VK_PRIOR,
    "pagedown": win32con.VK_NEXT,
    "pgdn": win32con.VK_NEXT,
    "up": win32con.VK_UP,
    "down": win32con.VK_DOWN,
    "left": win32con.VK_LEFT,
    "right": win32con.VK_RIGHT,
    "capslock": win32con.VK_CAPITAL,
    "printscreen": win32con.VK_SNAPSHOT,
    **{f"f{n}": getattr(win32con, f"VK_F{n}") for n in range(1, 13)},
    **{chr(c).lower(): c for c in range(ord("A"), ord("Z") + 1)},
    **{chr(c): c for c in range(ord("0"), ord("9") + 1)},
}


class _MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", wintypes.LONG),
        ("dy", wintypes.LONG),
        ("mouseData", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class _KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", wintypes.WORD),
        ("wScan", wintypes.WORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class _HARDWAREINPUT(ctypes.Structure):
    _fields_ = [
        ("uMsg", wintypes.DWORD),
        ("wParamL", wintypes.WORD),
        ("wParamH", wintypes.WORD),
    ]


class _INPUT_UNION(ctypes.Union):
    _fields_ = [
        ("mi", _MOUSEINPUT),
        ("ki", _KEYBDINPUT),
        ("hi", _HARDWAREINPUT),
    ]


class _INPUT(ctypes.Structure):
    _anonymous_ = ("_u",)
    _fields_ = [
        ("type", wintypes.DWORD),
        ("_u", _INPUT_UNION),
    ]


@dataclass(frozen=True)
class ScreenCapture:
    mime_type: str
    data_b64: str
    model_width: int
    model_height: int
    phys_width: int
    phys_height: int
    origin_x: int
    origin_y: int
    cursor_x: int
    cursor_y: int
    foreground_title: str
    visible_windows: tuple[str, ...]
    dot_bounds: tuple[int, int, int, int] | None = None

    def metadata(self) -> dict[str, Any]:
        info: dict[str, Any] = {
            "coordinate_space": f"{self.model_width}x{self.model_height}",
            "physical_screen": f"{self.phys_width}x{self.phys_height}",
            "cursor": {"x": self.cursor_x, "y": self.cursor_y},
            "foreground_window": self.foreground_title,
            "open_windows": list(self.visible_windows),
        }
        if self.dot_bounds is not None:
            info["dot_window_rect"] = {
                "x1": self.dot_bounds[0],
                "y1": self.dot_bounds[1],
                "x2": self.dot_bounds[2],
                "y2": self.dot_bounds[3],
            }
        return info


def _send_inputs(inputs: list[_INPUT]) -> None:
    if not inputs:
        return
    arr = (_INPUT * len(inputs))(*inputs)
    sent = ctypes.windll.user32.SendInput(
        len(inputs), ctypes.byref(arr), ctypes.sizeof(_INPUT)
    )
    if sent != len(inputs):
        raise OSError("Windows blocked or failed to inject input event.")


def _virtual_bounds() -> tuple[int, int, int, int]:
    user32 = ctypes.windll.user32
    vx = int(user32.GetSystemMetrics(SM_XVIRTUALSCREEN))
    vy = int(user32.GetSystemMetrics(SM_YVIRTUALSCREEN))
    vw = max(1, int(user32.GetSystemMetrics(SM_CXVIRTUALSCREEN)))
    vh = max(1, int(user32.GetSystemMetrics(SM_CYVIRTUALSCREEN)))
    return vx, vy, vw, vh


def _to_absolute(phys_x: int, phys_y: int) -> tuple[int, int]:
    vx, vy, vw, vh = _virtual_bounds()
    nx = max(0, min(65535, round((phys_x - vx) * 65535 / max(1, vw - 1))))
    ny = max(0, min(65535, round((phys_y - vy) * 65535 / max(1, vh - 1))))
    return nx, ny


def _screen_geometry() -> tuple[int, int, int, int, int, int]:
    """Return (origin_x, origin_y, phys_w, phys_h, model_w, model_h) for primary screen."""
    screen = QApplication.primaryScreen()
    if screen is None:
        raise OSError("No primary display available.")
    geo = screen.geometry()
    dpr = float(screen.devicePixelRatio() or 1.0)
    origin_x = round(geo.x() * dpr)
    origin_y = round(geo.y() * dpr)
    win_w = int(ctypes.windll.user32.GetSystemMetrics(0))
    win_h = int(ctypes.windll.user32.GetSystemMetrics(1))
    phys_w = max(1, win_w if win_w > 0 else round(geo.width() * dpr))
    phys_h = max(1, win_h if win_h > 0 else round(geo.height() * dpr))
    model_w = min(1280, phys_w)
    model_h = max(1, round(phys_h * (model_w / phys_w)))
    return origin_x, origin_y, phys_w, phys_h, model_w, model_h


def model_to_physical(mx: int, my: int) -> tuple[int, int]:
    origin_x, origin_y, phys_w, phys_h, model_w, model_h = _screen_geometry()
    if not (0 <= mx <= model_w and 0 <= my <= model_h):
        raise Blocked(
            f"Coordinates ({mx}, {my}) lie outside screen bounds {model_w}x{model_h}."
        )
    px = origin_x + min(phys_w - 1, round(mx * (phys_w / model_w)))
    py = origin_y + min(phys_h - 1, round(my * (phys_h / model_h)))
    return px, py


def _guard_target_point(phys_x: int, phys_y: int, dot_hwnd: int) -> None:
    pt = wintypes.POINT(phys_x, phys_y)
    hwnd = ctypes.windll.user32.WindowFromPoint(pt)
    if hwnd:
        root = ctypes.windll.user32.GetAncestor(hwnd, GA_ROOT) or hwnd
        if dot_hwnd and root == dot_hwnd:
            raise Blocked(
                "Blocked clicking inside DOT's own window. Use DOT's controls directly."
            )
        try:
            _, pid = win32process.GetWindowThreadProcessId(root)
            if pid:
                proc_name = Path_name(pid)
                if proc_name in _SENSITIVE_PROCS:
                    raise Blocked(
                        "Blocked GUI input on a protected Windows security or password window."
                    )
        except (psutil.Error, OSError):
            pass


def _guard_foreground(dot_hwnd: int) -> None:
    fg = win32gui.GetForegroundWindow()
    if not fg:
        return
    if dot_hwnd and fg == dot_hwnd:
        return
    try:
        _, pid = win32process.GetWindowThreadProcessId(fg)
        if pid and Path_name(pid) in _SENSITIVE_PROCS:
            raise Blocked(
                "Blocked keyboard input while a protected security or password window is focused."
            )
    except (psutil.Error, OSError):
        pass


def Path_name(pid: int) -> str:
    return psutil.Process(pid).name().casefold()


def capture_screen(
    dot_hwnd: int = 0, *, max_width: int = 1280, quality: int = 72
) -> ScreenCapture:
    """Grab primary display, downscale cleanly to <=1280px JPEG, and collect window/cursor metadata."""
    screen = QApplication.primaryScreen()
    if screen is None:
        raise OSError("No primary display available.")
    pixmap = screen.grabWindow(0)
    if pixmap.isNull():
        raise OSError("Screen capture failed.")
    geo = screen.geometry()
    dpr = float(screen.devicePixelRatio() or 1.0)
    origin_x = round(geo.x() * dpr)
    origin_y = round(geo.y() * dpr)
    phys_w = max(1, pixmap.width())
    phys_h = max(1, pixmap.height())
    model_w = min(max_width, phys_w)
    if model_w < phys_w:
        scaled = pixmap.scaledToWidth(
            model_w, Qt.TransformationMode.SmoothTransformation
        )
    else:
        scaled = pixmap
    model_w = max(1, scaled.width())
    model_h = max(1, scaled.height())

    buf = QBuffer()
    buf.open(QIODevice.OpenModeFlag.WriteOnly)
    if not scaled.save(buf, "JPEG", quality):
        raise OSError("Failed to encode screenshot.")
    data_b64 = base64.b64encode(bytes(buf.data().data())).decode("ascii")

    cur_pt = wintypes.POINT()
    ctypes.windll.user32.GetCursorPos(ctypes.byref(cur_pt))
    cx = max(0, min(model_w, round((cur_pt.x - origin_x) * (model_w / phys_w))))
    cy = max(0, min(model_h, round((cur_pt.y - origin_y) * (model_h / phys_h))))

    fg = win32gui.GetForegroundWindow()
    fg_title = win32gui.GetWindowText(fg) if fg else ""

    windows: list[str] = []

    def visit(hwnd: int, _: Any) -> bool:
        if (
            len(windows) < 10
            and win32gui.IsWindowVisible(hwnd)
            and not win32gui.GetWindow(hwnd, win32con.GW_OWNER)
            and hwnd != dot_hwnd
        ):
            title = (win32gui.GetWindowText(hwnd) or "").strip()
            if title:
                windows.append(title[:80])
        return True

    win32gui.EnumWindows(visit, None)

    dot_bounds: tuple[int, int, int, int] | None = None
    if dot_hwnd and win32gui.IsWindowVisible(dot_hwnd):
        try:
            l, t, r, b = win32gui.GetWindowRect(dot_hwnd)
            dot_bounds = (
                max(0, round((l - origin_x) * (model_w / phys_w))),
                max(0, round((t - origin_y) * (model_h / phys_h))),
                min(model_w, round((r - origin_x) * (model_w / phys_w))),
                min(model_h, round((b - origin_y) * (model_h / phys_h))),
            )
        except OSError:
            pass

    return ScreenCapture(
        mime_type="image/jpeg",
        data_b64=data_b64,
        model_width=model_w,
        model_height=model_h,
        phys_width=phys_w,
        phys_height=phys_h,
        origin_x=origin_x,
        origin_y=origin_y,
        cursor_x=cx,
        cursor_y=cy,
        foreground_title=fg_title[:120],
        visible_windows=tuple(windows),
        dot_bounds=dot_bounds,
    )


def _move_cursor_fast(phys_x: int, phys_y: int, *, steps: int = 5) -> None:
    cur = wintypes.POINT()
    ctypes.windll.user32.GetCursorPos(ctypes.byref(cur))
    sx, sy = int(cur.x), int(cur.y)
    if abs(phys_x - sx) <= 2 and abs(phys_y - sy) <= 2:
        steps = 1
    for i in range(1, steps + 1):
        t = i / steps
        ix = round(sx + (phys_x - sx) * t)
        iy = round(sy + (phys_y - sy) * t)
        nx, ny = _to_absolute(ix, iy)
        ev = _INPUT(
            type=INPUT_MOUSE,
            mi=_MOUSEINPUT(
                dx=nx,
                dy=ny,
                mouseData=0,
                dwFlags=MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK,
                time=0,
                dwExtraInfo=0,
            ),
        )
        _send_inputs([ev])
        if i < steps:
            time.sleep(0.004)


def perform_mouse(
    action: str, x: int, y: int, *, dot_hwnd: int = 0
) -> str:
    """Move cursor smoothly to (x, y) in model coordinates and execute mouse action."""
    phys_x, phys_y = model_to_physical(x, y)
    if action != "move":
        _guard_target_point(phys_x, phys_y, dot_hwnd)
    _move_cursor_fast(phys_x, phys_y)
    if action == "move":
        return f"Moved cursor to ({x}, {y})."

    nx, ny = _to_absolute(phys_x, phys_y)
    base = MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK

    def mouse_ev(flags: int, data: int = 0) -> _INPUT:
        return _INPUT(
            type=INPUT_MOUSE,
            mi=_MOUSEINPUT(
                dx=nx, dy=ny, mouseData=data, dwFlags=base | flags, time=0, dwExtraInfo=0
            ),
        )

    if action == "click":
        _send_inputs([mouse_ev(MOUSEEVENTF_LEFTDOWN), mouse_ev(MOUSEEVENTF_LEFTUP)])
        return f"Clicked at ({x}, {y})."
    if action == "double_click":
        _send_inputs([mouse_ev(MOUSEEVENTF_LEFTDOWN), mouse_ev(MOUSEEVENTF_LEFTUP)])
        time.sleep(0.03)
        _send_inputs([mouse_ev(MOUSEEVENTF_LEFTDOWN), mouse_ev(MOUSEEVENTF_LEFTUP)])
        return f"Double-clicked at ({x}, {y})."
    if action == "right_click":
        _send_inputs([mouse_ev(MOUSEEVENTF_RIGHTDOWN), mouse_ev(MOUSEEVENTF_RIGHTUP)])
        return f"Right-clicked at ({x}, {y})."
    if action == "middle_click":
        _send_inputs([mouse_ev(MOUSEEVENTF_MIDDLEDOWN), mouse_ev(MOUSEEVENTF_MIDDLEUP)])
        return f"Middle-clicked at ({x}, {y})."
    if action in {"scroll_up", "scroll_down"}:
        delta = 360 if action == "scroll_up" else -360
        _send_inputs([mouse_ev(MOUSEEVENTF_WHEEL, delta & 0xFFFFFFFF)])
        return f"Scrolled {'up' if delta > 0 else 'down'} at ({x}, {y})."
    raise Blocked("Unsupported mouse action.")


def perform_drag(
    start_x: int, start_y: int, end_x: int, end_y: int, *, dot_hwnd: int = 0
) -> str:
    px1, py1 = model_to_physical(start_x, start_y)
    px2, py2 = model_to_physical(end_x, end_y)
    _guard_target_point(px1, py1, dot_hwnd)
    _guard_target_point(px2, py2, dot_hwnd)
    _move_cursor_fast(px1, py1)
    nx1, ny1 = _to_absolute(px1, py1)
    base = MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK
    _send_inputs(
        [
            _INPUT(
                type=INPUT_MOUSE,
                mi=_MOUSEINPUT(
                    dx=nx1, dy=ny1, mouseData=0, dwFlags=base | MOUSEEVENTF_LEFTDOWN, time=0, dwExtraInfo=0
                ),
            )
        ]
    )
    time.sleep(0.03)
    _move_cursor_fast(px2, py2, steps=10)
    nx2, ny2 = _to_absolute(px2, py2)
    _send_inputs(
        [
            _INPUT(
                type=INPUT_MOUSE,
                mi=_MOUSEINPUT(
                    dx=nx2, dy=ny2, mouseData=0, dwFlags=base | MOUSEEVENTF_LEFTUP, time=0, dwExtraInfo=0
                ),
            )
        ]
    )
    return f"Dragged from ({start_x}, {start_y}) to ({end_x}, {end_y})."


def _key_event(vk: int, *, up: bool = False) -> _INPUT:
    flags = (KEYEVENTF_KEYUP if up else 0) | (
        KEYEVENTF_EXTENDEDKEY if vk in _EXTENDED_VKS else 0
    )
    return _INPUT(
        type=INPUT_KEYBOARD,
        ki=_KEYBDINPUT(wVk=vk, wScan=0, dwFlags=flags, time=0, dwExtraInfo=0),
    )


def _unicode_events(text: str) -> list[_INPUT]:
    events: list[_INPUT] = []
    for ch in text:
        if ch == "\n":
            events.append(_key_event(win32con.VK_RETURN))
            events.append(_key_event(win32con.VK_RETURN, up=True))
            continue
        if ch == "\t":
            events.append(_key_event(win32con.VK_TAB))
            events.append(_key_event(win32con.VK_TAB, up=True))
            continue
        code = ord(ch)
        if code <= 0xFFFF:
            events.append(
                _INPUT(
                    type=INPUT_KEYBOARD,
                    ki=_KEYBDINPUT(
                        wVk=0, wScan=code, dwFlags=KEYEVENTF_UNICODE, time=0, dwExtraInfo=0
                    ),
                )
            )
            events.append(
                _INPUT(
                    type=INPUT_KEYBOARD,
                    ki=_KEYBDINPUT(
                        wVk=0,
                        wScan=code,
                        dwFlags=KEYEVENTF_UNICODE | KEYEVENTF_KEYUP,
                        time=0,
                        dwExtraInfo=0,
                    ),
                )
            )
        else:
            # UTF-16 surrogate pair for characters outside BMP (e.g. emojis)
            pair = ch.encode("utf-16-le")
            units = [
                int.from_bytes(pair[0:2], "little"),
                int.from_bytes(pair[2:4], "little"),
            ]
            for unit in units:
                events.append(
                    _INPUT(
                        type=INPUT_KEYBOARD,
                        ki=_KEYBDINPUT(
                            wVk=0, wScan=unit, dwFlags=KEYEVENTF_UNICODE, time=0, dwExtraInfo=0
                        ),
                    )
                )
                events.append(
                    _INPUT(
                        type=INPUT_KEYBOARD,
                        ki=_KEYBDINPUT(
                            wVk=0,
                            wScan=unit,
                            dwFlags=KEYEVENTF_UNICODE | KEYEVENTF_KEYUP,
                            time=0,
                            dwExtraInfo=0,
                        ),
                    )
                )
    return events


def parse_key_combo(spec: str) -> list[int]:
    parts = [p.strip().casefold() for p in spec.split("+") if p.strip()]
    if not parts or len(parts) > 4:
        raise Blocked("Provide a key or shortcut like 'Enter', 'Ctrl+C', or 'Alt+Tab'.")
    vks: list[int] = []
    for part in parts:
        vk = _VK_MAP.get(part)
        if vk is None:
            raise Blocked(f"Unsupported key '{part}'.")
        vks.append(vk)
    # Block OS lock / secure-attention combos
    vk_set = set(vks)
    if {win32con.VK_CONTROL, win32con.VK_MENU, win32con.VK_DELETE}.issubset(vk_set):
        raise Blocked("Blocked system security key combination.")
    if win32con.VK_LWIN in vk_set and ord("L") in vk_set:
        raise Blocked("Blocked Windows lock shortcut.")
    return vks


def perform_keyboard(action: str, value: str, *, dot_hwnd: int = 0) -> str:
    _guard_foreground(dot_hwnd)
    if action == "type":
        if len(value) > 2000:
            raise Blocked("Typed text is limited to 2,000 characters per call.")
        events = _unicode_events(value)
        # Send in fast batches of 64 events
        for i in range(0, len(events), 64):
            _send_inputs(events[i : i + 64])
        return f"Typed {len(value)} character(s)."
    if action == "press":
        vks = parse_key_combo(value)
        downs = [_key_event(vk, up=False) for vk in vks]
        ups = [_key_event(vk, up=True) for vk in reversed(vks)]
        _send_inputs([*downs, *ups])
        return f"Pressed {value}."
    raise Blocked("Unsupported keyboard action.")
