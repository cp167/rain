"""To-do lists, stored in Rain's own database.

Every change also sends a panel to the screen (see PanelEvent), so the user
sees the list update as Rain talks: the new item slides in, a finished one
is crossed off. The panel stays up until the user asks Rain to close it, or
clicks its close button.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import select

from db import SessionLocal
from events import PanelEvent, TodoItem
from models import Todo
from tools.base import Tool, ToolContext, ToolError, ToolResult

MAX_TEXT = 300
MAX_SHOWN = 20


def _today(ctx: ToolContext) -> date:
    try:
        zone = ZoneInfo(ctx.timezone)
    except (ZoneInfoNotFoundError, ValueError):
        zone = ZoneInfo("UTC")
    return datetime.now(zone).date()


def _parse_date(value: Any) -> date | None:
    text = str(value or "").strip()
    if not text:
        return None
    try:
        return date.fromisoformat(text[:10])
    except ValueError:
        raise ToolError(f"'date' must look like 2026-12-11, not '{text}'.") from None


def _day_label(day: date | None, ctx: ToolContext) -> str:
    """'Today', 'Tomorrow', or 'Mon 14 Dec' for the panel title."""
    if day is None:
        return "Anytime"
    today = _today(ctx)
    if day == today:
        return "Today"
    if day == today + timedelta(days=1):
        return "Tomorrow"
    if day == today - timedelta(days=1):
        return "Yesterday"
    return day.strftime("%a %d %b")


def _title(day: date | None, ctx: ToolContext) -> str:
    # With no day, the panel shows every open item, so it says so.
    return f"To-do · {_day_label(day, ctx)}" if day else "To-do · Everything open"


async def _items_for(user_id: str, day: date | None) -> list[Todo]:
    """Everything on one day's list (open items first), or all open items."""
    async with SessionLocal() as session:
        statement = select(Todo).where(Todo.user_id == user_id)
        if day is not None:
            statement = statement.where(Todo.due_date == day)
        else:
            statement = statement.where(Todo.done.is_(False))
        statement = statement.order_by(Todo.done, Todo.due_date.nulls_last(), Todo.created_at)
        return list((await session.execute(statement.limit(MAX_SHOWN))).scalars().all())


def _panel(items: list[Todo], title: str, highlight: str | None = None) -> PanelEvent:
    return PanelEvent(
        action="show",
        kind="todos",
        title=title,
        items=[TodoItem(id=t.id, text=t.text, done=t.done) for t in items],
        highlight_id=highlight,
    )


def _describe(items: list[Todo]) -> list[dict[str, Any]]:
    return [
        {
            "todo_id": t.id,
            "text": t.text,
            "date": t.due_date.isoformat() if t.due_date else None,
            "done": t.done,
        }
        for t in items
    ]


async def _find(user_id: str, args: dict[str, Any]) -> Todo:
    """The to-do the model means, by id, or by a few words from it."""
    todo_id = str(args.get("todo_id", "")).strip()
    words = str(args.get("text", "")).strip().lower()

    async with SessionLocal() as session:
        if todo_id:
            todo = await session.get(Todo, todo_id)
            if todo is None or todo.user_id != user_id:
                raise ToolError("No to-do with that id. Use todo_list to see the ids.")
            return todo
        if not words:
            raise ToolError("Say which to-do: give its todo_id or some words from it.")

        candidates = (
            await session.execute(
                select(Todo).where(Todo.user_id == user_id, Todo.text.ilike(f"%{words}%"))
            )
        ).scalars().all()

    open_ones = [t for t in candidates if not t.done] or list(candidates)
    if not open_ones:
        raise ToolError(f"No to-do matches '{words}'.")
    if len(open_ones) > 1:
        options = "; ".join(f"{t.text} ({t.id})" for t in open_ones[:5])
        raise ToolError(f"More than one to-do matches. Ask which one: {options}")
    return open_ones[0]


# ---------------------------------------------------------------------------
# Tools
# ---------------------------------------------------------------------------


async def add_todo(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
    text = str(args.get("text", "")).strip()
    if not text:
        raise ToolError("The to-do was empty.")
    if len(text) > MAX_TEXT:
        raise ToolError(f"To-dos can be at most {MAX_TEXT} characters.")
    day = _parse_date(args.get("date"))

    async with SessionLocal() as session:
        todo = Todo(user_id=ctx.user_id, text=text, due_date=day)
        session.add(todo)
        await session.commit()

    items = await _items_for(ctx.user_id, day)
    label = _day_label(day, ctx)
    return ToolResult(
        data={"added": True, "todo_id": todo.id, "list": label, "items": _describe(items)},
        summary=f"Added to {label}: {text[:50]}",
        panel=_panel(items, _title(day, ctx), highlight=todo.id),
    )


async def list_todos(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
    day = _parse_date(args.get("date"))
    items = await _items_for(ctx.user_id, day)
    title = _title(day, ctx)
    noun = "item" if len(items) == 1 else "items"
    return ToolResult(
        data={"count": len(items), "items": _describe(items)},
        summary=f"{len(items)} {noun}",
        panel=_panel(items, title),
    )


async def complete_todo(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
    todo = await _find(ctx.user_id, args)
    async with SessionLocal() as session:
        todo = await session.get(Todo, todo.id)
        todo.done = True
        todo.completed_at = datetime.now(UTC)
        await session.commit()

    items = await _items_for(ctx.user_id, todo.due_date)
    if todo.due_date is None:
        items = [todo, *items]  # keep it visible, crossed off, for a moment
    return ToolResult(
        data={"completed": True, "todo_id": todo.id, "text": todo.text},
        summary=f"Done: {todo.text[:50]}",
        panel=_panel(items, _title(todo.due_date, ctx), highlight=todo.id),
    )


async def remove_todo(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
    todo = await _find(ctx.user_id, args)
    async with SessionLocal() as session:
        await session.delete(await session.get(Todo, todo.id))
        await session.commit()

    items = await _items_for(ctx.user_id, todo.due_date)
    return ToolResult(
        data={"removed": True, "text": todo.text},
        summary=f"Removed: {todo.text[:50]}",
        panel=_panel(items, _title(todo.due_date, ctx)),
    )


async def close_panel(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
    return ToolResult(
        data={"closed": True},
        summary="Closed",
        panel=PanelEvent(action="close"),
    )


_DATE_PARAM = {
    "type": "string",
    "description": (
        "The day, as 2026-12-11, worked out from the current date in your "
        "instructions ('tomorrow', 'Friday'). Leave out for no particular day."
    ),
}

_WHICH_PARAMS = {
    "todo_id": {"type": "string", "description": "The todo_id, if known from an earlier result."},
    "text": {"type": "string", "description": "Otherwise, a few words from the to-do."},
}

TOOLS = [
    Tool(
        name="todo_add",
        description=(
            "Add a task to the user's to-do list, for a given day or none. Use "
            "for 'add X to my to-do list', 'I need to do X tomorrow', 'put X on "
            "my list'. Shows the list on screen."
        ),
        parameters={
            "type": "object",
            "properties": {
                "text": {"type": "string", "description": "The task, short and clear."},
                "date": _DATE_PARAM,
            },
            "required": ["text"],
        },
        handler=add_todo,
        requires_user=True,
    ),
    Tool(
        name="todo_list",
        description=(
            "Show the user's to-do list for a day, or everything still open if "
            "no day is given. Shows the list on screen."
        ),
        parameters={"type": "object", "properties": {"date": _DATE_PARAM}},
        handler=list_todos,
        requires_user=True,
    ),
    Tool(
        name="todo_complete",
        description="Tick off a to-do as done.",
        parameters={"type": "object", "properties": _WHICH_PARAMS},
        handler=complete_todo,
        requires_user=True,
    ),
    Tool(
        name="todo_remove",
        description="Delete a to-do the user no longer wants on the list.",
        parameters={"type": "object", "properties": _WHICH_PARAMS},
        handler=remove_todo,
        requires_user=True,
    ),
    Tool(
        name="close_panel",
        description=(
            "Close whatever panel is showing on screen (such as the to-do "
            "list). Use when the user says to close, hide or dismiss it, or "
            "that they're done with it ('okay, you can close this')."
        ),
        parameters={"type": "object", "properties": {}},
        handler=close_panel,
    ),
]
