"""The /ws WebSocket endpoint.

One connection per browser tab. The browser sends a ClientEvent; the server
replies with a stream of ServerEvents until it sends DoneEvent.

This file is only the transport: it reads messages, starts and cancels
turns, and keeps the conversation history. The thinking happens in agent.py.

Conversation history is held in memory per connection for now. It moves to
Postgres on Day 4, when memory is added.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from dataclasses import dataclass

from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from google.genai import errors as genai_errors
from google.genai import types
from pydantic import TypeAdapter, ValidationError

import agent
import llm
from db import SessionLocal
import conversations
import memory
import user_profile
from events import (
    ClientEvent,
    ClientUserMessage,
    DoneEvent,
    ErrorEvent,
    HistoryEvent,
    HistoryMessage,
    MemoryHitEvent,
    MetricsEvent,
    ServerEventUnion,
    StateEvent,
)
from models import User
from tools.base import ToolContext

logger = logging.getLogger(__name__)
router = APIRouter()

# Parses raw JSON into whichever ClientEvent subclass matches its "type".
client_event_adapter: TypeAdapter[ClientEvent] = TypeAdapter(ClientEvent)


async def send_event(ws: WebSocket, event: ServerEventUnion) -> None:
    """Serialise and send one event. Single choke point for all outbound data."""
    await ws.send_text(event.model_dump_json())


@dataclass
class Connection:
    """Who is on this socket, and which saved conversation it continues."""

    user_id: str | None = None
    user_name: str | None = None
    conversation_id: str | None = None


# Background jobs (saving, learning memories) run after the reply is sent.
# asyncio only keeps weak references to tasks, so they're held here until
# they finish, or they could be garbage-collected halfway through.
_background: set[asyncio.Task] = set()


def _in_background(coro) -> None:
    task = asyncio.create_task(coro)
    _background.add(task)
    task.add_done_callback(_background.discard)


async def _after_turn(conn: Connection, user_text: str, reply: str, recalled: list[str]) -> None:
    """Save the exchange, learn from it, and update the speaking style."""
    if conn.user_id is None:
        return
    try:
        if conn.conversation_id:
            await conversations.save_exchange(conn.conversation_id, user_text, reply)
    except Exception:
        logger.exception("Saving the conversation failed")
    await memory.learn(conn.user_id, user_text, reply, already_known=recalled)
    await user_profile.note_message(conn.user_id)


async def _personal_context(
    conn: Connection, text: str
) -> tuple[agent.Personal | None, list[memory.Recalled]]:
    """Profile and relevant memories for this message, fetched together.

    If either lookup fails, the reply still goes ahead without it: a missing
    memory is better than no answer.
    """
    if conn.user_id is None:
        return None, []
    profile, recalled = await asyncio.gather(
        user_profile.get(conn.user_id),
        memory.recall(conn.user_id, text),
        return_exceptions=True,
    )
    if isinstance(profile, BaseException):
        logger.warning("Profile lookup failed: %s", profile)
        profile = None
    if isinstance(recalled, BaseException):
        logger.warning("Memory recall failed: %s", recalled)
        recalled = []
    personal = agent.Personal(
        preferred_name=profile.preferred_name if profile else None,
        style=profile.style_summary if profile else None,
        memories=[r.text for r in recalled],
    )
    return personal, recalled


async def handle_user_message(
    ws: WebSocket,
    message: ClientUserMessage,
    history: list[types.Content],
    conn: Connection,
) -> None:
    """Produce one assistant turn and stream it to the browser."""

    async def emit(event: ServerEventUnion) -> None:
        await send_event(ws, event)

    ctx = ToolContext(user_id=conn.user_id, timezone=message.timezone or "UTC")
    turn = agent.Turn()

    # Remember where this turn starts. If it fails or is interrupted halfway,
    # everything added after this point is removed, so history never keeps a
    # tool request without its result (the API rejects that).
    checkpoint = len(history)
    history.append(llm.user_turn(message.text))

    await emit(StateEvent(state="thinking"))

    # Look up what Rain knows that's relevant, and show it in the interface.
    memory_started = time.perf_counter()
    personal, recalled = await _personal_context(conn, message.text)
    memory_ms = int((time.perf_counter() - memory_started) * 1000)
    for item in recalled:
        await emit(MemoryHitEvent(memory_id=item.id, text=item.text, score=item.score))

    try:
        await agent.run_turn(history, ctx, conn.user_name, emit, turn, personal)

    except asyncio.CancelledError:
        # User interrupted. Keep the question and whatever was said out loud,
        # so the model knows what it had already committed to.
        del history[checkpoint:]
        history.append(llm.user_turn(message.text))
        if turn.text.strip():
            history.append(llm.model_turn(turn.text))
        _in_background(_after_turn(conn, message.text, turn.text, [r.text for r in recalled]))
        raise

    except Exception as exc:
        logger.exception("Turn failed")
        del history[checkpoint:]
        await emit(ErrorEvent(message=_explain(exc)))
        await emit(StateEvent(state="idle"))
        await emit(DoneEvent())
        return

    agent.trim_history(history)

    await emit(
        MetricsEvent(
            ttft_ms=turn.ttft_ms,
            total_ms=turn.elapsed_ms,
            input_tokens=turn.input_tokens,
            output_tokens=turn.output_tokens,
            tool_calls=turn.tool_calls,
            memory_ms=memory_ms,
            memories_used=len(recalled),
        )
    )
    await emit(StateEvent(state="idle"))
    await emit(DoneEvent())

    # Only after the reply is complete: save it and learn from it.
    _in_background(_after_turn(conn, message.text, turn.text, [r.text for r in recalled]))


def _explain(exc: Exception) -> str:
    """A short, specific message for the interface when a turn fails."""
    if isinstance(exc, genai_errors.APIError):
        if exc.code in (401, 403):
            return "Gemini rejected the API key. Check GOOGLE_API_KEY in .env (see the server log)."
        if exc.code == 404:
            return "Gemini doesn't recognise the model name. Check GEMINI_MODEL in .env."
        if exc.code == 429:
            return "Gemini's rate limit was hit. Wait a minute and try again."
    if isinstance(exc, TimeoutError):
        return "Gemini took too long to answer. Try again."
    return "Something went wrong. Try again."


def _seed_history(earlier: list[tuple[str, str]]) -> list[types.Content]:
    """Saved messages as model history. Back-to-back messages from the same
    side (a reply that failed, say) are joined, since the model expects
    the two sides to alternate."""
    seeded: list[types.Content] = []
    for role, text in earlier:
        if seeded and seeded[-1].role == role:
            previous = seeded[-1].parts[0].text or ""
            seeded[-1] = types.Content(role=role, parts=[types.Part(text=f"{previous}\n{text}")])
        else:
            seeded.append(llm.user_turn(text) if role == "user" else llm.model_turn(text))
    return seeded


async def _identify(ws: WebSocket) -> tuple[str | None, str | None]:
    """Who is on the other end of this socket?

    The WebSocket handshake carries the same signed session cookie as normal
    requests, so sign-in state is read the same way as in auth.py.
    """
    user_id = ws.session.get("user_id")
    if not user_id:
        return None, None

    async with SessionLocal() as session:
        user = await session.get(User, user_id)

    if user is None:
        return None, None
    return user.id, user.name


@router.websocket("/ws")
async def websocket_endpoint(ws: WebSocket) -> None:
    await ws.accept()

    conn = Connection()
    history: list[types.Content] = []
    try:
        conn.user_id, conn.user_name = await _identify(ws)
        if conn.user_id:
            conn.conversation_id, earlier = await conversations.resume_or_start(conn.user_id)
            history = _seed_history(earlier)
            await send_event(
                ws,
                HistoryEvent(
                    messages=[
                        HistoryMessage(role="user" if role == "user" else "assistant", text=text)
                        for role, text in earlier
                    ]
                ),
            )
    except Exception:
        # Database hiccup: carry on without saved history rather than
        # refusing to talk.
        logger.exception("Could not load the user or their conversation")

    await send_event(ws, StateEvent(state="idle"))

    # Tracks the turn currently being generated, so an interrupt can cancel it.
    current_turn: asyncio.Task[None] | None = None

    try:
        while True:
            raw = await ws.receive_text()

            try:
                event = client_event_adapter.validate_json(raw)
            except ValidationError as exc:
                logger.warning("Rejected malformed client event: %s", exc)
                await send_event(ws, ErrorEvent(message="Malformed event"))
                continue

            if event.type == "interrupt":
                if current_turn and not current_turn.done():
                    current_turn.cancel()
                    # Wait for the cancelled turn to finish tidying history
                    # before accepting the next message.
                    with contextlib.suppress(asyncio.CancelledError):
                        await current_turn
                    await send_event(ws, StateEvent(state="idle"))
                    await send_event(ws, DoneEvent())
                continue

            if event.type == "user_message":
                # Ignore a new message while one is still generating; the
                # client should send an interrupt first.
                if current_turn and not current_turn.done():
                    await send_event(ws, ErrorEvent(message="Turn already in progress"))
                    continue
                current_turn = asyncio.create_task(handle_user_message(ws, event, history, conn))

    except WebSocketDisconnect:
        logger.info("WebSocket disconnected")
    finally:
        if current_turn and not current_turn.done():
            current_turn.cancel()
