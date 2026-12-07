import asyncio
import json
import re
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import httpx
from pydantic import SecretStr

from dot.config.secrets import Secrets
from dot.providers.client import (
    Chunk,
    HTTPProvider,
    LLMProvider,
    Message,
    ProviderError,
    Tool,
)
from dot.providers.profiles import Profile


def extra_headers(raw: str) -> dict[str, str]:
    value = json.loads(raw or "{}")
    if not isinstance(value, dict) or len(value) > 24:
        raise ValueError("Expected a header object.")
    for key, item in value.items():
        if (
            not re.fullmatch(r"[a-zA-Z0-9_-]{1,80}", key)
            or key.lower()
            in {
                "host",
                "content-length",
                "connection",
                "transfer-encoding",
                "proxy-authorization",
            }
            or not isinstance(item, str)
            or not item.isascii()
            or not item.isprintable()
        ):
            raise ValueError("Invalid extra header.")
    return value


def update_credentials(profile: Profile, key: str, headers: str) -> None:
    if not key and not headers:
        return
    if key and (not key.isascii() or not key.isprintable()):
        raise ValueError("Invalid key format.")
    additions = extra_headers(headers) if headers else None
    vault = Secrets()
    existing = vault.read(profile.vault_slot)
    fields = json.loads(existing.get_secret_value()) if existing else {}
    if key:
        fields["key"] = key
    if additions is not None:
        fields["headers"] = additions
    vault.write(profile.vault_slot, SecretStr(json.dumps(fields)))


@asynccontextmanager
async def open_provider(profile: Profile) -> AsyncIterator[LLMProvider]:
    secret = await asyncio.to_thread(lambda: Secrets().read(profile.vault_slot))
    fields = json.loads(secret.get_secret_value()) if secret else {}
    key = fields.get("key")
    headers = {}
    if profile.id == "anthropic":
        headers["anthropic-version"] = "2023-06-01"
    if key:
        if profile.id == "anthropic":
            headers["x-api-key"] = key
        elif profile.id == "gemini":
            headers["x-goog-api-key"] = key
        else:
            headers["Authorization"] = "Bearer " + key
    headers.update(fields.get("headers", {}))
    async with httpx.AsyncClient(
        base_url=profile.url.rstrip("/") + "/",
        headers=headers,
        timeout=httpx.Timeout(45, connect=10),
        follow_redirects=False,
        trust_env=False,
    ) as client:
        yield HTTPProvider(profile, client)


async def conversation(
    profiles: list[Profile], messages: list[Message], tools: list[Tool] | None = None
) -> AsyncIterator[tuple[Profile, Chunk]]:
    last = ProviderError("Choose an enabled provider first.")
    for profile in profiles:
        for attempt in range(2):
            emitted = False
            try:
                async with open_provider(profile) as provider:
                    async for chunk in provider.chat_stream(messages, tools or []):
                        emitted = True
                        yield profile, chunk
                    return
            except (httpx.TransportError, ProviderError) as exc:
                last = (
                    exc
                    if isinstance(exc, ProviderError)
                    else ProviderError("Network request failed or timed out.", True)
                )
                if emitted or not last.transient:
                    raise last from None
                if attempt == 0:
                    await asyncio.sleep(0.5)
    raise last
