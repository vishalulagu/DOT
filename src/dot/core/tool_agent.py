"""Desktop tool agent. Only its bounded report crosses back to the main agent."""

import asyncio
import json
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any, Literal, NotRequired, TypedDict

import httpx
from langgraph.graph import START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from langgraph.runtime import Runtime
from langgraph.types import Command

from dot.config.secrets import CredentialUnavailable
from dot.core.agent import direct_call, propose
from dot.core.memory import MemoryManager
from dot.core.narration import app_announcement, task_completed
from dot.platform import gui
from dot.platform.desktop import ShellCommandError
from dot.providers.client import (
    Message,
    ProviderError,
    reset_system_context,
    set_system_context,
)
from dot.providers.profiles import Profile
from dot.security.audit import Journal
from dot.security.permissions import Blocked
from dot.tools.registry import GUI_TOOLS, TOOLS

type Call = tuple[str, dict[str, Any]]
type Perform = Callable[[str, str, dict[str, Any], bool], Awaitable[str]]

MAX_REACT_STEPS = 6
MAX_TOOL_CALLS_PER_TURN = 16
MAX_GUI_REACT_STEPS = 16
MAX_GUI_CALLS_PER_TURN = 32
_SCREEN_REFRESH_TOOLS = GUI_TOOLS | {
    "open_app",
    "open_folder",
    "open_file",
    "open_url",
    "window",
}


@dataclass(frozen=True)
class TurnContext:
    journal: Journal
    profiles: list[Profile]
    emit: Callable[[str, str], None]
    check_active: Callable[[], None]
    perform: Perform | None = None
    memory: MemoryManager | None = None
    on_stage: Callable[[dict[str, Any]], None] | None = None
    computer_use: bool = False
    hwnd: int = 0


def emit_stage(
    ctx: TurnContext,
    phase: str,
    label: str,
    detail: str = "",
    *,
    icon: str | None = None,
    **extra: Any,
) -> None:
    if ctx.on_stage is not None:
        ctx.on_stage(
            {
                "phase": phase,
                "label": label,
                "detail": detail,
                "icon": icon or phase,
                **extra,
            }
        )


class ToolRequest(TypedDict):
    text: str
    history: list[Message]
    system_context: NotRequired[str]


class ToolReport(TypedDict, total=False):
    direct: bool
    terminal_result: str
    completed: list[str]
    observations: list[dict[str, Any]]
    receipt: str
    reply: str
    author: str


class ToolState(ToolReport, ToolRequest):
    request: str
    calls: list[Call]
    batch_index: int
    step: int
    errors: int
    latest_screen: dict[str, Any]


_PSEUDO_CALL = re.compile(
    r"<\s*tool[ _]?call\b[^>]*>.*?</\s*tool[ _]?call\s*>", re.IGNORECASE | re.DOTALL
)
_LOCAL_OUTPUT = {"read_file", "fetch_page", "clipboard_read", "list_files", "notes"}


def _safe_capture(hwnd: int) -> dict[str, Any]:
    try:
        cap = gui.capture_screen(hwnd)
        return {
            "images": [{"mime_type": cap.mime_type, "data": cap.data_b64}],
            "meta": cap.metadata(),
        }
    except OSError:
        return {}


def clean_reply(text: str) -> str:
    return _PSEUDO_CALL.sub("", text).strip()


def _format_observation(step: int, name: str, args: dict[str, Any], result: str) -> dict[str, Any]:
    if name == "open_app":
        data: Any = {"opened": args["app"]}
    elif name == "shell" and result.strip() == "Completed.":
        data = {"status": "succeeded (exit code 0)"}
    else:
        raw = result[:6000]
        try:
            data = json.loads(raw)
        except ValueError:
            data = raw
    return {"step": step, "tool": name, "status": "ok", "output": data}


async def dispatch(
    state: ToolState, runtime: Runtime[TurnContext]
) -> Command[Literal["act", "plan"]]:
    ctx = runtime.context
    ctx.check_active()
    if call := direct_call(state["text"], offline=not ctx.profiles):
        return Command(
            update={"calls": [call], "batch_index": 0, "direct": True},
            goto="act",
        )
    request = state["text"].removeprefix("/do ").strip()
    if not request:
        raise Blocked("Describe the desktop action after /do.")
    if not ctx.profiles:
        raise Blocked(
            "Select an enabled provider to plan a desktop request, or use a direct command."
        )
    return Command(update={"request": request, "step": 0, "errors": 0}, goto="plan")


async def plan(
    state: ToolState, runtime: Runtime[TurnContext]
) -> Command[Literal["act", "__end__"]]:
    ctx = runtime.context
    ctx.check_active()
    completed = state.get("completed", [])
    observations = state.get("observations", [])
    step = state.get("step", 0)
    max_steps = MAX_GUI_REACT_STEPS if ctx.computer_use else MAX_REACT_STEPS
    max_calls = MAX_GUI_CALLS_PER_TURN if ctx.computer_use else MAX_TOOL_CALLS_PER_TURN
    if step >= max_steps or len(completed) >= max_calls:
        return Command(goto="__end__")
    primary = ctx.profiles[0]
    screen = state.get("latest_screen", {})
    if ctx.computer_use and not screen:
        emit_stage(
            ctx,
            "screen",
            "Capturing Screen",
            "Reading live desktop view…",
            icon="screen",
        )
        screen = _safe_capture(ctx.hwnd)
    emit_stage(
        ctx,
        "llm",
        f"ReAct Step {step + 1}" if observations else "LLM Reasoning",
        f"Evaluating {len(observations)} tool result(s)…"
        if observations
        else f"Planning with {primary.model}…",
        icon="llm",
        step=step + 1,
    )
    token = set_system_context(state.get("system_context", ""))
    try:
        if ctx.computer_use:
            reply, calls = await propose(
                primary,
                state["request"],
                state["history"],
                observations,
                allow_gui=True,
                images=screen.get("images", ()),
                screen_info=screen.get("meta"),
            )
        else:
            reply, calls = await propose(
                primary,
                state["request"],
                state["history"],
                observations,
            )
    except (ProviderError, CredentialUnavailable, httpx.HTTPError, OSError):
        if completed:
            return Command(
                update={
                    "reply": f"Completed actions: {', '.join(completed)}.",
                    "author": primary.name,
                },
                goto="__end__",
            )
        if observations:
            last_err = str(observations[-1].get("error") or "Execution failed.")
            return Command(update={"terminal_result": last_err}, goto="__end__")
        raise
    finally:
        reset_system_context(token)
    if not calls:
        answer = clean_reply(reply)
        if answer:
            return Command(
                update={"reply": answer, "author": primary.name}, goto="__end__"
            )
        if completed:
            return Command(goto="__end__")
        return Command(
            update={"reply": "No action proposed.", "author": primary.name},
            goto="__end__",
        )
    if len(completed) + len(calls) > max_calls:
        raise Blocked("Turn exceeds the desktop action limit.")
    # A malformed later call must never cause an earlier action to execute.
    for name, args in calls:
        if name not in TOOLS:
            raise Blocked("Unknown or prohibited tool.")
        if name in GUI_TOOLS and not ctx.computer_use:
            raise Blocked(
                "Enable GUI Control in the footer to use mouse and keyboard automation."
            )
        TOOLS[name].validate(args)
    updates: dict[str, Any] = {"calls": calls, "batch_index": 0, "step": step + 1}
    if screen and not state.get("latest_screen"):
        updates["latest_screen"] = screen
    return Command(update=updates, goto="act")


async def act(
    state: ToolState, runtime: Runtime[TurnContext]
) -> Command[Literal["act", "plan", "__end__"]]:
    ctx = runtime.context
    ctx.check_active()
    assert ctx.perform is not None
    completed = state.get("completed", [])
    observations = state.get("observations", [])
    idx = state.get("batch_index", 0)
    name, args = state["calls"][idx]
    direct = state.get("direct", False)
    step = state.get("step", 1)
    try:
        result = await ctx.perform(state["text"], name, args, direct)
    except (Blocked, ShellCommandError, OSError, httpx.HTTPError) as exc:
        ctx.check_active()
        prior = f"Completed actions: {', '.join(completed)}. " if completed else ""
        detail = (
            str(exc)
            if isinstance(exc, (Blocked, ShellCommandError))
            else "Execution failed."
        )
        # Shell failures can include untrusted stderr below the generated exit status.
        status, _, diagnostics = detail.partition("\n")
        reply = f"{prior}{name}: {status}"
        receipt = ctx.journal.save_reply(
            state["text"],
            "DOT · Desktop",
            reply,
            receipt=state.get("receipt"),
            local_output=diagnostics or None,
        )
        errors = state.get("errors", 0) + 1
        max_steps = MAX_GUI_REACT_STEPS if ctx.computer_use else MAX_REACT_STEPS
        max_errors = 3 if ctx.computer_use else 2
        terminal = (
            direct
            or str(exc) in {"Action declined.", "Approval expired."}
            or errors >= max_errors
            or step >= max_steps
        )
        if terminal:
            return Command(
                update={
                    "terminal_result": f"{prior}{name}: {detail}" if completed else detail
                },
                goto="__end__",
            )
        observations = [
            *observations,
            {"step": step, "tool": name, "status": "error", "error": status},
        ]
        return Command(
            update={
                "receipt": receipt,
                "observations": observations,
                "errors": errors,
            },
            goto="plan",
        )
    ctx.check_active()
    completed = [*completed, name]
    is_launch = name == "open_app"
    # Raw tool output is printed locally ONLY for direct /tool or offline shortcut commands.
    # For LLM-driven ReAct turns, all tool outputs feed back to the LLM for reasoning & summary.
    local = result[:12000] if direct and not is_launch else None
    if (
        direct
        and name not in _LOCAL_OUTPUT
        and name != "shell"
        and local == "Completed."
    ):
        local = task_completed(state["text"])
    confirmation = (
        app_announcement(state["text"], args["app"], done=True) if is_launch else ""
    )
    summary = (
        confirmation
        if is_launch and len(completed) == 1
        else f"Completed actions: {', '.join(completed)}."
    )
    # No await between the tool returning and its durable receipt. A later STOP,
    # denial or model outage must preserve the actions that already succeeded.
    receipt = ctx.journal.save_reply(
        state["text"],
        "DOT · Desktop",
        summary,
        receipt=state.get("receipt"),
        local_output=local,
    )
    if local is not None:
        ctx.emit("result", local)
    if not direct:
        observations = [*observations, _format_observation(step, name, args, result)]
    updates: dict[str, Any] = {
        "receipt": receipt,
        "completed": completed,
        "observations": observations,
    }
    if idx + 1 < len(state["calls"]):
        if direct and confirmation:
            ctx.emit("result", confirmation)
        updates["batch_index"] = idx + 1
        return Command(update=updates, goto="act")
    if direct:
        if is_launch and len(completed) == 1:
            updates["terminal_result"] = confirmation
        return Command(update=updates, goto="__end__")
    if ctx.computer_use and any(c[0] in _SCREEN_REFRESH_TOOLS for c in state["calls"]):
        settle = (
            0.35
            if any(c[0] in {"open_app", "open_url"} for c in state["calls"])
            else 0.15
        )
        await asyncio.sleep(settle)
        ctx.check_active()
        fresh_screen = _safe_capture(ctx.hwnd)
        if fresh_screen:
            updates["latest_screen"] = fresh_screen
    return Command(update=updates, goto="plan")


def build_tool_agent() -> CompiledStateGraph[
    ToolState, TurnContext, ToolRequest, ToolReport
]:
    graph = StateGraph(
        ToolState,
        context_schema=TurnContext,
        input_schema=ToolRequest,
        output_schema=ToolReport,
    )
    graph.add_node(dispatch)
    graph.add_node(plan)
    graph.add_node(act)
    graph.add_edge(START, "dispatch")
    return graph.compile(name="desktop_tool_agent")


TOOL_AGENT = build_tool_agent()
