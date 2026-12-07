import ctypes
import os
import stat
from enum import StrEnum
from pathlib import Path, PureWindowsPath

from pydantic import BaseModel, ConfigDict, Field


class Risk(StrEnum):
    SAFE = "SAFE"
    CONFIRM = "CONFIRM"
    BLOCKED = "BLOCKED"


class Blocked(ValueError):
    pass


class Permissions(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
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


def local_path(raw: str) -> Path:
    p = Path(raw)
    if not p.is_absolute() or not p.drive or not p.drive.endswith(":"):
        raise Blocked("A local absolute drive path is required.")
    if ctypes.windll.kernel32.GetDriveTypeW(str(p.anchor)) != 3:
        raise Blocked("Choose a fixed local drive.")
    for part in p.parts[1:]:
        if (
            part.startswith((".", "$"))
            or part.casefold() in {"system volume information", "recovery", "boot"}
            or part.endswith((" ", "."))
            or ":" in part
            or "~" in part
            or PureWindowsPath(part).is_reserved()
            or any(ord(c) < 32 or c in '<>"|?*' for c in part)
        ):
            raise Blocked("Hidden, device and ambiguous paths are blocked.")
    resolved = p.resolve()
    if resolved != p:
        raise Blocked("Redirected paths are blocked.")
    protected = [
        Path(os.environ[k])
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
    if any(resolved.is_relative_to(root) for root in protected):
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
    raw: str, permissions: Permissions, *, directory: bool = False, png: bool = False
) -> Path:
    if raw.casefold() == "downloads":
        raw = str(Path.home() / "Downloads")
    p = local_path(raw)
    if not any(p.is_relative_to(checked_root(root)) for root in permissions.roots):
        raise Blocked("Target is outside allowed folders.")
    if directory:
        if not p.is_dir():
            raise Blocked("Expected an existing directory.")
    else:
        if p.suffix.lower() not in (
            {".png"} if png else {".txt", ".md", ".csv", ".log"}
        ):
            raise Blocked("Select a supported document type.")
        if p.exists() and (not p.is_file() or p.stat().st_nlink != 1):
            raise Blocked("Expected a regular, unlinked file.")
        if not p.parent.is_dir():
            raise Blocked("Parent folder is missing.")
    return p
