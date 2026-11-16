"""Notes: Rain's own small notebook, stored in Postgres.

Each note belongs to one user, so these tools only work when signed in.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import select

from db import SessionLocal
from models import Note
from tools.base import Tool, ToolContext, ToolError, ToolResult

MAX_NOTE_LENGTH = 2000


async def save_note(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
    text = str(args.get("text", "")).strip()
    if not text:
        raise ToolError("The note was empty.")
    if len(text) > MAX_NOTE_LENGTH:
        raise ToolError(f"Notes can be at most {MAX_NOTE_LENGTH} characters.")

    async with SessionLocal() as session:
        note = Note(user_id=ctx.user_id, text=text)
        session.add(note)
        await session.commit()

    preview = text if len(text) <= 60 else text[:57] + "..."
    return ToolResult(
        data={"saved": True, "note_id": note.id, "text": text},
        summary=f"Saved: {preview}",
    )


async def list_notes(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
    query = str(args.get("query", "")).strip()
    try:
        limit = max(1, min(int(args.get("limit", 10)), 50))
    except (TypeError, ValueError):
        limit = 10

    statement = (
        select(Note)
        .where(Note.user_id == ctx.user_id)
        .order_by(Note.created_at.desc())
        .limit(limit)
    )
    if query:
        # Case-insensitive "contains" match. Day 4 replaces this with search
        # by meaning, using embeddings.
        statement = statement.where(Note.text.ilike(f"%{query}%"))

    async with SessionLocal() as session:
        notes = (await session.execute(statement)).scalars().all()

    data = {
        "count": len(notes),
        "notes": [
            {
                "note_id": note.id,
                "text": note.text,
                "created_at": note.created_at.isoformat() if note.created_at else None,
            }
            for note in notes
        ],
    }
    label = f"matching '{query}'" if query else "most recent"
    noun = "note" if len(notes) == 1 else "notes"
    return ToolResult(data=data, summary=f"Found {len(notes)} {noun} ({label})")


TOOLS = [
    Tool(
        name="save_note",
        description=(
            "Save a note for the user to keep. Use when they ask you to note, "
            "jot down, save or remember a piece of information, an idea or a "
            "to-do."
        ),
        parameters={
            "type": "object",
            "properties": {
                "text": {
                    "type": "string",
                    "description": "The note, written so it makes sense on its own later.",
                },
            },
            "required": ["text"],
        },
        handler=save_note,
        requires_user=True,
    ),
    Tool(
        name="list_notes",
        description=(
            "Look up the user's saved notes, newest first. Use when they ask "
            "what they noted, or to find a note about something."
        ),
        parameters={
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "Optional word or phrase the note should contain.",
                },
                "limit": {
                    "type": "integer",
                    "description": "Maximum notes to return, 1 to 50. Default 10.",
                },
            },
        },
        handler=list_notes,
        requires_user=True,
    ),
]
