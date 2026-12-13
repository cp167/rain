"""Tools for the user to manage Rain's memory by voice.

Most memories are picked up automatically after a conversation (see
memory.learn). These cover the explicit cases: "remember that...",
"forget that...", "what do you know about me?".
"""

from __future__ import annotations

from typing import Any

import llm
import memory
from tools.base import Tool, ToolContext, ToolError, ToolResult

# How close a memory must be to what the user described for "forget" to
# delete it. Stricter than recall: deleting the wrong thing is worse than
# asking again.
FORGET_MAX_DISTANCE = 0.4


async def remember(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
    text = str(args.get("fact", "")).strip()
    if not 3 <= len(text) <= 400:
        raise ToolError("Say what to remember in one short sentence.")
    saved = await memory.store(ctx.user_id, text, kind=args.get("kind") or "about_user", source="user")
    return ToolResult(data={"remembered": saved.text}, summary=f"Remembered: {text[:50]}")


async def forget(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
    about = str(args.get("about", "")).strip()
    if not about:
        raise ToolError("Say what to forget.")
    [query] = await llm.embed([about], task="RETRIEVAL_QUERY")
    matches = await memory.nearest(ctx.user_id, query, 3)
    if not matches or matches[0][1] > FORGET_MAX_DISTANCE:
        raise ToolError(f"Nothing stored matches '{about}' closely enough to delete.")

    target, _ = matches[0]
    await memory.remove(ctx.user_id, target.id)
    return ToolResult(data={"forgotten": target.text}, summary=f"Forgot: {target.text[:50]}")


async def what_do_you_know(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
    memories = await memory.list_all(ctx.user_id)
    return ToolResult(
        data={"count": len(memories), "memories": [m.text for m in memories[:40]]},
        summary=f"{len(memories)} memories",
    )


TOOLS = [
    Tool(
        name="memory_save",
        description=(
            "Remember something about the user for future conversations, "
            "when they ask you to ('remember that...', 'don't forget...')."
        ),
        parameters={
            "type": "object",
            "properties": {
                "fact": {
                    "type": "string",
                    "description": "One short standalone sentence about the user.",
                },
                "kind": {"type": "string", "enum": memory.MEMORY_KINDS},
            },
            "required": ["fact"],
        },
        handler=remember,
        requires_user=True,
    ),
    Tool(
        name="memory_forget",
        description="Delete something Rain remembers, when the user asks it to forget it.",
        parameters={
            "type": "object",
            "properties": {
                "about": {"type": "string", "description": "What to forget, in a few words."},
            },
            "required": ["about"],
        },
        handler=forget,
        requires_user=True,
    ),
    Tool(
        name="memory_list",
        description="List what Rain remembers about the user, when they ask what it knows.",
        parameters={"type": "object", "properties": {}},
        handler=what_do_you_know,
        requires_user=True,
    ),
]
