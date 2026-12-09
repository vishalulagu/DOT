import ctypes
import os
import re
import stat
from enum import StrEnum
from pathlib import Path, PureWindowsPath

from platformdirs import user_config_path
from pydantic import BaseModel, ConfigDict, Field


class Risk(StrEnum):
    SAFE = "SAFE"
    CONFIRM = "CONFIRM"
    BLOCKED = "BLOCKED"


class AccessMode(StrEnum):
    SCOPED = "scoped"
    ASK = "ask"
    FULL = "full"


class Blocked(ValueError):
    pass


FILE_READ_TOOLS = frozenset({"list_files", "read_file", "open_folder", "open_file"})
FILE_WRITE_TOOLS = frozenset(
    {"create_file", "create_folder", "move_file", "copy_file", "delete_file"}
)
FILE_TOOLS = FILE_READ_TOOLS | FILE_WRITE_TOOLS

_SENSITIVE_PARTS = frozenset(
    {".ssh", ".gnupg", ".aws", ".kube", ".azure", "system volume information", "recovery", "boot"}
)
_CRITICAL_PARTS = frozenset(
    {
        "windows",
        "system32",
        "syswow64",
        "program files",
        "program files (x86)",
        "programdata",
        "recovery",
        "boot",
        "system volume information",
    }
)
_EXECUTABLE_SUFFIXES = frozenset(
    {".exe", ".bat", ".cmd", ".ps1", ".vbs", ".js", ".jse", ".wsf", ".msi", ".scr", ".com", ".cpl", ".msc", ".reg"}
)
_BLOCKED_SHELL_PATTERNS = [
    re.compile(p, re.IGNORECASE)
    for p in (
        r"(?:^|[;&|(\s])format(?:\.com|\.exe)?(?!-(?:table|list|wide|custom|hex)\b)\b",
        r"\b(format-volume|diskpart|bcdedit|bootrec|vssadmin|wbadmin|sfc|dism|chkdsk|shutdown|restart-computer|stop-computer)\b",
        r"\bcipher\s+/w\b",
        r"\breg\s+(delete|add)\s+hklm\b",
        r"\bregedit\b",
        r"\b(rm|del|erase|rmdir|rd|remove-item|ri)\b.*\b(windows|system32|syswow64|program files|programdata)\b",
        r"-enc(odedcommand)?\b",
        r"\bfrombase64string\b",
        r"\b(cmdkey|vaultcmd|keyring)\b",
        r"(\.ssh|\.aws|\.gnupg|\.kube|localappdata\\dot|appdata\\local\\dot|settings\.json|desktop\.sqlite3|chatgpt-auth\.bin|chatgpt-host\.json|gmail-auth\.bin|client_secret[^\\/\s]*\.json|credentials\.json)",
        r"\b(iwr|invoke-webrequest|irm|invoke-restmethod|curl|wget)\b.*(\||iex|invoke-expression|start-process|powershell|cmd)",
        r"\bnet\s+(user|localgroup)\b",
        r"\btakeown\b",
        r"\bicacls\b.*\b(windows|system32|program files)\b",
    )
]


def validate_shell_command(raw: str, mode: AccessMode) -> tuple[str, str]:
    """Validate and parse a shell command according to active access mode and safety blocks."""
    cmd = raw.strip()
    if not cmd or len(cmd) > 2000 or "\0" in cmd:
        raise Blocked("Invalid shell command.")
    if mode == AccessMode.SCOPED:
        if cmd == "ver":
            return "cmd", "ver"
        if cmd == "Get-Date":
            return "powershell", "Get-Date -Format o"
        raise Blocked(
            "Only 'ver' and 'Get-Date' are allowed in Scoped mode. Switch permission mode to Ask or Full Access to run commands."
        )
    if any(pat.search(cmd) for pat in _BLOCKED_SHELL_PATTERNS):
        raise Blocked("Blocked destructive, credential, or encoded shell command.")
    if cmd.lower().startswith("cmd:"):
        body = cmd[4:].strip()
        if not body:
            raise Blocked("Provide a cmd command after 'cmd:'.")
        return "cmd", body
    if cmd.lower().startswith("cmd /c "):
        body = cmd[7:].strip()
        if not body:
            raise Blocked("Provide a cmd command after 'cmd /c'.")
        return "cmd", body
    return "powershell", cmd


class Permissions(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    mode: AccessMode = AccessMode.SCOPED
    roots: list[str] = Field(
        default_factory=lambda: [str(Path.home() / "Downloads")], max_length=32
    )
    overrides: dict[str, Risk] = Field(default_factory=dict, max_length=100)
    ask: bool = False

    def decision(self, name: str, minimum: Risk, direct: bool) -> Risk:
        levels = [minimum, self.overrides.get(name, Risk.SAFE)]
        if self.ask or not direct:
            levels.append(Risk.CONFIRM)
        return max(levels, key=list(Risk).index)


def critical_roots() -> list[Path]:
    """Return resolved critical Windows system and application data folders."""
    roots = [
        Path(os.environ[k]).resolve()
        for k in (
            "WINDIR",
            "ProgramFiles",
            "ProgramFiles(x86)",
            "ProgramData",
            "LOCALAPPDATA",
            "APPDATA",
        )
        if k in os.environ
    ]
    return roots


def is_critical_path(path: Path) -> bool:
    """Return True if path resides inside a critical OS, program, or drive-root location."""
    if path == Path(path.anchor):
        return True
    if any(path.is_relative_to(root) for root in critical_roots()):
        return True
    return any(part.casefold() in _CRITICAL_PARTS for part in path.parts[1:])


def _dot_data_root() -> Path:
    return user_config_path("DOT", appauthor=False).resolve()


def resolve_alias(raw: str) -> str:
    aliases = {
        "downloads": Path.home() / "Downloads",
        "desktop": Path.home() / "Desktop",
        "documents": Path.home() / "Documents",
        "pictures": Path.home() / "Pictures",
        "music": Path.home() / "Music",
        "videos": Path.home() / "Videos",
        "home": Path.home(),
        "userprofile": Path.home(),
    }
    target = aliases.get(raw.strip().casefold())
    return str(target) if target else raw


def local_path(
    raw: str, *, allow_protected: bool = False, allow_dotfiles: bool = False
) -> Path:
    p = Path(raw)
    if not p.is_absolute() or not p.drive or not p.drive.endswith(":"):
        raise Blocked("A local absolute drive path is required.")
    if ctypes.windll.kernel32.GetDriveTypeW(str(p.anchor)) != 3:
        raise Blocked("Choose a fixed local drive.")
    for part in p.parts[1:]:
        folded = part.casefold()
        if (
            part.startswith("$")
            or (part.startswith(".") and (not allow_dotfiles or folded in _SENSITIVE_PARTS))
            or folded in _SENSITIVE_PARTS
            or part.endswith((" ", "."))
            or ":" in part
            or "~" in part
            or PureWindowsPath(part).is_reserved()
            or any(ord(c) < 32 or c in '<>"|?*' for c in part)
        ):
            raise Blocked("Hidden, device, credential and ambiguous paths are blocked.")
    resolved = p.resolve()
    if resolved != p:
        raise Blocked("Redirected paths are blocked.")
    if resolved.is_relative_to(_dot_data_root()):
        raise Blocked("DOT application settings and logs are protected.")
    if not allow_protected and any(
        resolved.is_relative_to(root) for root in critical_roots()
    ):
        raise Blocked("System and application data are protected.")
    for component in [p, *p.parents]:
        if (
            component.exists()
            and component.lstat().st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT
        ):
            raise Blocked("Reparse points are blocked.")
    return resolved


def checked_root(raw: str) -> Path:
    p = local_path(raw)
    if not p.is_dir() or p == Path(p.anchor) or Path.home().is_relative_to(p):
        raise Blocked("Choose an existing work folder below the drive or profile root.")
    return p


def scoped(
    raw: str,
    permissions: Permissions,
    *,
    directory: bool = False,
    png: bool = False,
    create: bool = False,
    open_only: bool = False,
) -> Path:
    expanded = resolve_alias(raw)
    is_scoped_mode = permissions.mode == AccessMode.SCOPED
    p = local_path(
        expanded,
        allow_protected=not is_scoped_mode,
        allow_dotfiles=not is_scoped_mode,
    )
    if is_scoped_mode:
        if not any(p.is_relative_to(checked_root(root)) for root in permissions.roots):
            raise Blocked("Target is outside allowed folders.")
        if not directory and p.suffix.lower() not in (
            {".png"} if png else {".txt", ".md", ".csv", ".log"}
        ):
            raise Blocked("Select a supported document type.")
    else:
        if not directory:
            if png and p.suffix.lower() != ".png":
                raise Blocked("Screenshots must be saved as .png files.")
            if open_only and p.suffix.lower() in _EXECUTABLE_SUFFIXES:
                raise Blocked("Launching executable files directly is blocked.")
    if directory:
        if create:
            if not p.parent.is_dir():
                raise Blocked("Parent folder is missing.")
        elif not p.is_dir():
            raise Blocked("Expected an existing directory.")
    else:
        if p.exists() and (not p.is_file() or p.stat().st_nlink != 1):
            raise Blocked("Expected a regular, unlinked file.")
        if not p.parent.is_dir():
            raise Blocked("Parent folder is missing.")
    return p


def evaluate_policy(
    permissions: Permissions,
    name: str,
    minimum: Risk,
    direct: bool,
    paths: list[Path],
) -> tuple[Risk, str]:
    """Compute enforceable Risk and reason in Python code for a validated tool call."""
    override = permissions.overrides.get(name, Risk.SAFE)
    if override == Risk.BLOCKED or minimum == Risk.BLOCKED:
        return Risk.BLOCKED, "This tool is blocked."

    if name == "app_control":
        levels = [Risk.SAFE, override]
        if permissions.ask:
            levels.append(Risk.CONFIRM)
        return max(levels, key=list(Risk).index), ""

    if name in {"send_email", "reply_email"}:
        return Risk.CONFIRM, "External email delivery always requires explicit confirmation."

    if permissions.mode == AccessMode.FULL:
        # Critical system folders are strictly read-only automatically; any write/modify/delete
        # targeting them ALWAYS forces CONFIRM in code regardless of direct flag or overrides.
        critical = any(is_critical_path(p) for p in paths)
        is_write = name in FILE_WRITE_TOOLS
        if critical and is_write:
            return (
                Risk.CONFIRM,
                "Critical system folder: read-only in Full Access — approve explicitly to write, move, or delete.",
            )
        levels = [Risk.SAFE, override]
        if permissions.ask:
            levels.append(Risk.CONFIRM)
        risk = max(levels, key=list(Risk).index)
        return risk, (
            "Critical system folder (read-only access)."
            if critical and risk == Risk.SAFE
            else ""
        )

    if name not in FILE_TOOLS:
        return permissions.decision(name, minimum, direct), ""

    critical = any(is_critical_path(p) for p in paths)

    if permissions.mode == AccessMode.SCOPED:
        return permissions.decision(name, minimum, direct), ""

    # AccessMode.ASK:
    reason = (
        "Critical system folder: explicit permission required."
        if critical
        else "Ask mode: confirm system file or folder access."
    )
    return Risk.CONFIRM, reason
