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

from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from google.genai import errors as genai_errors
from google.genai import types
from pydantic import TypeAdapter, ValidationError

import agent
import llm
from db import SessionLocal
from events import (
    ClientEvent,
    ClientUserMessage,
    DoneEvent,
    ErrorEvent,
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


async def handle_user_message(
    ws: WebSocket,
    message: ClientUserMessage,
    history: list[types.Content],
    user_id: str | None,
    user_name: str | None,
) -> None:
    """Produce one assistant turn and stream it to the browser."""

    async def emit(event: ServerEventUnion) -> None:
        await send_event(ws, event)

    ctx = ToolContext(user_id=user_id, timezone=message.timezone or "UTC")
    turn = agent.Turn()

    # Remember where this turn starts. If it fails or is interrupted halfway,
    # everything added after this point is removed, so history never keeps a
    # tool request without its result (the API rejects that).
    checkpoint = len(history)
    history.append(llm.user_turn(message.text))

    await emit(StateEvent(state="thinking"))

    try:
        await agent.run_turn(history, ctx, user_name, emit, turn)

    except asyncio.CancelledError:
        # User interrupted. Keep the question and whatever was said out loud,
        # so the model knows what it had already committed to.
        del history[checkpoint:]
        history.append(llm.user_turn(message.text))
        if turn.text.strip():
            history.append(llm.model_turn(turn.text))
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
        )
    )
    await emit(StateEvent(state="idle"))
    await emit(DoneEvent())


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

    try:
        user_id, user_name = await _identify(ws)
    except Exception:
        # Database hiccup: carry on signed out rather than refusing to talk.
        logger.exception("Could not look up the signed-in user")
        user_id, user_name = None, None

    await send_event(ws, StateEvent(state="idle"))

    history: list[types.Content] = []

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
                current_turn = asyncio.create_task(
                    handle_user_message(ws, event, history, user_id, user_name)
                )

    except WebSocketDisconnect:
        logger.info("WebSocket disconnected")
    finally:
        if current_turn and not current_turn.done():
            current_turn.cancel()
