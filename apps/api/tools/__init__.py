"""The tool registry.

One place that knows every tool Rain has. It does two jobs:

  declarations() -> describes the tools to Gemini, so it can ask for them
  execute()      -> runs the tool the model asked for and reports the result

Adding a tool means writing its module and adding it to ALL_TOOLS below.
Nothing else in the app changes.
"""

from __future__ import annotations

import asyncio
import logging
import time
import uuid
from collections.abc import Awaitable, Callable
from typing import Any

from google.genai import types

from events import ServerEventUnion, ToolResultEvent, ToolStartEvent
from tools import gcal, gdrive, gmail, memory_tools, notes, search, todos, weather
from tools.base import Tool, ToolContext, ToolError, ToolResult

logger = logging.getLogger(__name__)

ALL_TOOLS: list[Tool] = [
    *weather.TOOLS,
    *search.TOOLS,
    *notes.TOOLS,
    *todos.TOOLS,
    *memory_tools.TOOLS,
    *gcal.TOOLS,
    *gmail.TOOLS,
    *gdrive.TOOLS,
]
REGISTRY: dict[str, Tool] = {tool.name: tool for tool in ALL_TOOLS}

# No single tool may hold up a spoken conversation for longer than this.
TOOL_TIMEOUT_S = 15

Emit = Callable[[ServerEventUnion], Awaitable[None]]


def _declare(tool: Tool) -> types.FunctionDeclaration:
    # A tool that takes no inputs (like close_panel) is declared with no
    # parameters at all. Gemini can reject an object schema whose list of
    # properties is empty, which would fail every request, not just that tool.
    if not tool.parameters.get("properties"):
        return types.FunctionDeclaration(name=tool.name, description=tool.description)
    return types.FunctionDeclaration(
        name=tool.name,
        description=tool.description,
        parameters_json_schema=tool.parameters,
    )


def declarations() -> list[types.Tool]:
    """Every tool, in the format Gemini expects."""
    return [
        types.Tool(
            function_declarations=[
                _declare(tool)
                for tool in ALL_TOOLS
            ]
        )
    ]


async def execute(call: types.FunctionCall, ctx: ToolContext, emit: Emit) -> dict[str, Any]:
    """Run one tool call requested by the model.

    Always returns a dict for the model, even on failure: the model needs to
    hear that a tool failed so it can tell the user, instead of the whole
    turn crashing. Emits tool_start and tool_result so the interface can show
    what is happening.
    """
    name = call.name or "unknown"
    args = dict(call.args or {})
    call_id = call.id or uuid.uuid4().hex[:12]

    await emit(ToolStartEvent(call_id=call_id, name=name, args=args))
    started = time.perf_counter()

    ok = False
    panel = None
    try:
        tool = REGISTRY.get(name)
        if tool is None:
            raise ToolError(f"There is no tool called '{name}'.")
        if tool.requires_user and ctx.user_id is None:
            raise ToolError("The user is not signed in. Ask them to sign in with Google first.")

        result: ToolResult = await asyncio.wait_for(
            tool.handler(ctx, args), timeout=TOOL_TIMEOUT_S
        )
        ok, summary, payload = True, result.summary, result.data
        panel = result.panel

    except ToolError as exc:
        summary, payload = str(exc), {"error": str(exc)}

    except TimeoutError:
        summary = "Timed out"
        payload = {"error": f"The tool took longer than {TOOL_TIMEOUT_S} seconds and was stopped."}

    except Exception:
        # Unexpected bug or outage. Log the details for the developer, but give
        # the model a plain message with no internals in it.
        logger.exception("Tool %s failed", name)
        summary = "Failed"
        payload = {"error": "The tool failed unexpectedly."}

    await emit(
        ToolResultEvent(
            call_id=call_id,
            name=name,
            ok=ok,
            summary=summary,
            duration_ms=int((time.perf_counter() - started) * 1000),
        )
    )
    if panel is not None:
        await emit(panel)
    return payload
