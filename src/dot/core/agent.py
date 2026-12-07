import json
import re
from typing import Any

from dot.providers.client import ProviderError
from dot.providers.profiles import Profile
from dot.providers.runtime import conversation
from dot.tools.registry import TOOLS


def direct_call(text: str) -> tuple[str, dict[str, Any]] | None:
    normalized = text.strip().rstrip(".!?")
    if normalized.casefold() in {"open notepad", "open calculator"}:
        return "open_app", {"app": normalized.casefold().split()[1]}
    if normalized.casefold() == "list files in downloads":
        return "list_files", {"path": "Downloads"}
    if match := re.fullmatch(r"(?:recycle|delete) (.+)", normalized, re.IGNORECASE):
        return "delete_file", {"path": match[1].strip('"')}
    if text.startswith("/tool "):
        name, _, args = text[6:].strip().partition(" ")
        values = json.loads(args or "{}")
        if not isinstance(values, dict):
            raise ValueError("Arguments must be a JSON object.")
        return name, values
    return None


async def propose(
    profile: Profile, text: str
) -> tuple[str, list[tuple[str, dict[str, Any]]]]:
    # Only this user turn enters planning. A separate, tool-free call handles observations.
    prompt = (
        "Reply concisely and honestly in the user's language. Propose only the desktop actions explicitly requested below. Use at most four calls. Ask for missing details.\nUser request:\n"
        + text
    )
    calls: dict[int, dict[str, str]] = {}
    reply = ""
    async for _, chunk in conversation(
        [profile],
        [{"role": "user", "content": prompt}],
        [t.schema() for t in TOOLS.values()],
    ):
        if chunk.kind == "text":
            reply += chunk.text
        if chunk.kind == "tool":
            call = calls.setdefault(chunk.index, {"name": "", "args": ""})
            call["name"] += chunk.name
            call["args"] += chunk.text
        if (
            len(calls) > 4
            or sum(len(c["args"]) for c in calls.values()) + len(reply) > 32768
        ):
            raise ProviderError("Plan exceeds the desktop action limit.")
    result = []
    for c in calls.values():
        args = json.loads(c["args"] or "{}")
        if not isinstance(args, dict):
            raise ProviderError("Invalid tool arguments.")
        result.append((c["name"], args))
    return reply, result
