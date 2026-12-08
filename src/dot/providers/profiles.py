from hashlib import sha256
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, model_validator

PRESETS = {
    "openai": ("OpenAI", "https://api.openai.com/v1", "gpt-4o-mini"),
    "gemini": (
        "Google Gemini",
        "https://generativelanguage.googleapis.com/v1beta",
        "gemini-2.5-flash",
    ),
    "anthropic": (
        "Anthropic Claude",
        "https://api.anthropic.com/v1",
        "claude-sonnet-4-6",
    ),
    "nim": ("NVIDIA NIM", "https://integrate.api.nvidia.com/v1", ""),
    "openrouter": ("OpenRouter", "https://openrouter.ai/api/v1", ""),
    "groq": ("Groq", "https://api.groq.com/openai/v1", ""),
    "chatgpt_auth": ("ChatGPT Auth", "https://api.openai.com/v1", "gpt-5"),
}


class Profile(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)
    id: str = Field(
        pattern=r"^(openai|chatgpt_auth|gemini|anthropic|nim|openrouter|groq|custom-[a-f0-9]{32})$"
    )
    name: str = Field(min_length=1, max_length=80)
    url: str = Field(max_length=512)
    model: str = Field(max_length=256)
    models: list[str] = Field(default_factory=list, max_length=128)
    enabled: bool = False
    temperature: float | None = Field(default=None, ge=0, le=1)
    max_tokens: int = Field(default=1024, ge=1, le=131072)

    @model_validator(mode="after")
    def validate_endpoint(self) -> "Profile":
        url = urlsplit(self.url)
        if (
            url.username is not None
            or url.password is not None
            or not url.hostname
            or url.port == 0
            or url.query
            or url.fragment
            or "\\" in self.url
            or "%" in url.netloc
            or any(ord(c) <= 32 for c in self.url)
        ):
            raise ValueError("Invalid endpoint")
        if url.scheme != "https" and not (
            url.scheme == "http" and url.hostname in {"localhost", "127.0.0.1", "::1"}
        ):
            raise ValueError("Remote endpoints require HTTPS")
        if self.id in PRESETS and self.url != PRESETS[self.id][1]:
            raise ValueError("Preset endpoint is fixed")
        if self.enabled and not self.model.strip():
            raise ValueError("Enabled provider requires a model")
        return self

    @property
    def vault_slot(self) -> str:
        return "provider-" + self.id + "-" + sha256(self.url.encode()).hexdigest()[:24]


def defaults() -> list[Profile]:
    return [Profile(id=k, name=n, url=u, model=m) for k, (n, u, m) in PRESETS.items()]
