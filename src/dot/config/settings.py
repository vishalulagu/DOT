import os
import tempfile
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from dot.providers.profiles import Profile, defaults
from dot.security.permissions import Permissions


class VoiceSettings(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)
    input_device: str = Field(default="", max_length=256)
    output_device: str = Field(default="", max_length=256)
    stt_model: str = Field(
        default="small",
        pattern=r"^(tiny|base|small|medium|large-v3-turbo)$",
    )
    language: str = Field(default="auto", pattern=r"^(auto|en|ta)$")
    wake_word: bool = False
    tts_enabled: bool = True
    tts_engine: str = Field(
        default="auto", pattern=r"^(auto|piper|elevenlabs|edge|pyttsx3)$"
    )
    tts_voice: str = Field(default="", max_length=256)
    tts_speed: float = Field(default=1.0, ge=0.5, le=2.0)
    network_tts: bool = False
    elevenlabs_model: str = Field(
        default="eleven_flash_v2_5",
        pattern=r"^(eleven_flash_v2_5|eleven_turbo_v2_5|eleven_multilingual_v2)$",
    )
    elevenlabs_voice_id: str = Field(default="", max_length=128)
    realtime_voice: bool = True


class MemorySettings(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)
    skills_enabled: bool = True
    skills_dir: str = Field(default="", max_length=512)
    instructions_enabled: bool = True
    long_term_enabled: bool = True
    self_improve_enabled: bool = True
    auto_learn: bool = True
    auto_reflect: bool = False


class EmailSettings(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)
    preset: str = Field(
        default="gmail",
        pattern=r"^(gmail|outlook|yahoo|zoho|custom)$",
    )
    smtp_host: str = Field(default="smtp.gmail.com", max_length=256)
    smtp_port: int = Field(default=587, ge=1, le=65535)
    security: str = Field(default="starttls", pattern=r"^(starttls|ssl)$")
    sender_email: str = Field(default="", max_length=256)
    sender_name: str = Field(default="", max_length=128)


class Settings(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)
    permissions: Permissions = Field(default_factory=Permissions)
    voice: VoiceSettings = Field(default_factory=VoiceSettings)
    memory: MemorySettings = Field(default_factory=MemorySettings)
    email: EmailSettings = Field(default_factory=EmailSettings)
    reduce_motion: bool = False
    accent: str = Field(default="amber", pattern=r"^(amber|teal|ice)$")
    intensity: float = Field(default=1.0, ge=0.5, le=2.0)
    compact_mode: bool = False
    always_on_top: bool = False
    close_to_tray: bool = False
    computer_use: bool = False
    stop_hotkey: str = Field(default="Ctrl+Alt+Esc", max_length=64)
    ptt_hotkey: str = Field(default="Ctrl+Alt+Space", max_length=64)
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
