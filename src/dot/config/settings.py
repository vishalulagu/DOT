import os
import tempfile
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from dot.providers.profiles import Profile, defaults
from dot.security.permissions import Permissions


class Settings(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)
    permissions: Permissions = Field(default_factory=Permissions)
    reduce_motion: bool = False
    providers: list[Profile] = Field(default_factory=defaults, max_length=64)
    active: str = ""
    fallback: bool = False


class InvalidSettings(ValueError):
    pass


def load(path: Path) -> Settings:
    try:
        return Settings.model_validate_json(path.read_bytes())
    except FileNotFoundError:
        return Settings()
    except ValidationError:
        raise InvalidSettings(
            "Invalid settings file. Repair or rename it before restarting."
        ) from None


def save(path: Path, settings: Settings) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as handle:
        temporary = Path(handle.name)
    try:
        with temporary.open("wb") as output:
            output.write(settings.model_dump_json(indent=2).encode())
            output.flush()
            os.fsync(output.fileno())
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)
