import json
import re
from collections.abc import Sequence
from typing import Any

from dot.providers.client import Message, ProviderError, build_messages
from dot.providers.profiles import Profile
from dot.providers.runtime import conversation
from dot.tools.registry import TOOLS


def direct_call(text: str) -> tuple[str, dict[str, Any]] | None:
    normalized = text.strip()
    app_command = normalized.rstrip(".!?").casefold()
    if app_command in {"open notepad", "open calculator"}:
        return "open_app", {"app": app_command.split()[1]}
    if match := re.fullmatch(r"list files in (.+)", normalized, re.IGNORECASE):
        target = match[1]
        return "list_files", {
            "path": "Downloads"
            if target.rstrip(".!?").casefold() == "downloads"
            else _path_argument(target)
        }
    if match := re.fullmatch(r"open folder (.+)", normalized, re.IGNORECASE):
        return "open_folder", {"path": _path_argument(match[1])}
    if match := re.fullmatch(r"create folder (.+)", normalized, re.IGNORECASE):
        return "create_folder", {"path": _path_argument(match[1])}
    if match := re.fullmatch(r"read file (.+)", normalized, re.IGNORECASE):
        return "read_file", {"path": _path_argument(match[1])}
    if match := re.fullmatch(r"(?:recycle|delete) (.+)", normalized, re.IGNORECASE):
        return "delete_file", {"path": _path_argument(match[1])}
    if normalized.startswith("/tool "):
        name, _, args = normalized[6:].strip().partition(" ")
        values = json.loads(args or "{}")
        if not isinstance(values, dict):
            raise ValueError("Arguments must be a JSON object.")
        return name, values
    return None


def _path_argument(value: str) -> str:
    quoted = re.fullmatch(r'"([^"]+)"[.!?]*', value)
    return quoted[1] if quoted else value


async def propose(
    profile: Profile,
    text: str,
    history: Sequence[Message] = (),
) -> tuple[str, list[tuple[str, dict[str, Any]]]]:
    # Pass sanitized user/assistant history (never untrusted tool outputs) for follow-up context.
    prompt = (
        "Follow DOT's language policy (default English, Tanglish, or Tamil matching the user; switch only if the user uses another language).\n"
        "Propose only the desktop actions requested by the user (using conversation history to resolve follow-ups, pronouns, or clarification replies), using at most four tool calls.\n"
        "Use `app_control` to close/minimize/tray/restore/compact DOT itself, `open_app` for Notepad/Calculator, `web_search` with clean English keywords for live online info/facts/news/weather, `shell` for PowerShell/cmd commands (`cmd: ...`) or 1-shot Windows app discovery+launch (e.g., `Start-Process microsoft.windows.camera:`, `Start-Process whatsapp:`, or `$a = Get-StartApps '*app*' | Select-Object -First 1 -ExpandProperty AppID; if ($a) { Start-Process \"shell:AppsFolder\\$a\" }`), and aliases (Downloads, Desktop, Documents, Pictures, Music, Videos, Home) or full Windows paths for files.\n"
        "If no tool is needed, answer concisely and honestly. If critical parameters are missing, ask briefly.\n\n"
        "User request:\n"
        + text
    )
    calls: dict[int, dict[str, str]] = {}
    reply = ""
    async for _, chunk in conversation(
        [profile],
        build_messages(history, prompt),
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
