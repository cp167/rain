"""The /ws WebSocket endpoint.

One connection per browser tab. The browser sends a ClientEvent; the server
replies with a stream of ServerEvents until it sends DoneEvent.

Conversation history is held in memory per connection for now. It moves to
Postgres on Day 4, when memory is added.
"""

from __future__ import annotations

import asyncio
import logging
import time

from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from google.genai import types
from pydantic import TypeAdapter, ValidationError

import llm
from events import (
    ClientEvent,
    ClientUserMessage,
    DoneEvent,
    ErrorEvent,
    MetricsEvent,
    ServerEventUnion,
    StateEvent,
    TokenEvent,
)

logger = logging.getLogger(__name__)
router = APIRouter()

# Parses raw JSON into whichever ClientEvent subclass matches its "type".
client_event_adapter: TypeAdapter[ClientEvent] = TypeAdapter(ClientEvent)

# Keep the last N turns so the prompt doesn't grow without bound.
MAX_HISTORY_TURNS = 20


async def send_event(ws: WebSocket, event: ServerEventUnion) -> None:
    """Serialise and send one event. Single choke point for all outbound data."""
    await ws.send_text(event.model_dump_json())


async def handle_user_message(
    ws: WebSocket,
    message: ClientUserMessage,
    history: list[types.Content],
) -> None:
    """Produce one assistant turn and stream it to the browser."""
    started = time.perf_counter()
    ttft_ms: int | None = None
    spoke = False
    reply_parts: list[str] = []

    history.append(llm.user_turn(message.text))

    await send_event(ws, StateEvent(state="thinking"))

    try:
        async for chunk in llm.stream_reply(history):
            if chunk.text:
                if ttft_ms is None:
                    ttft_ms = int((time.perf_counter() - started) * 1000)
                if not spoke:
                    await send_event(ws, StateEvent(state="speaking"))
                    spoke = True
                reply_parts.append(chunk.text)
                await send_event(ws, TokenEvent(text=chunk.text))
            else:
                await send_event(
                    ws,
                    MetricsEvent(
                        ttft_ms=ttft_ms,
                        total_ms=int((time.perf_counter() - started) * 1000),
                        input_tokens=chunk.input_tokens,
                        output_tokens=chunk.output_tokens,
                    ),
                )

    except asyncio.CancelledError:
        # User interrupted. Keep whatever was said so the model knows what it
        # had already committed to, then let the cancellation propagate.
        if reply_parts:
            history.append(llm.model_turn("".join(reply_parts)))
        raise

    except Exception:
        logger.exception("LLM call failed")
        history.pop()  # don't keep a user turn that got no reply
        await send_event(ws, ErrorEvent(message="Something went wrong. Try again."))
        await send_event(ws, StateEvent(state="idle"))
        await send_event(ws, DoneEvent())
        return

    history.append(llm.model_turn("".join(reply_parts)))
    del history[:-MAX_HISTORY_TURNS]

    await send_event(ws, StateEvent(state="idle"))
    await send_event(ws, DoneEvent())


@router.websocket("/ws")
async def websocket_endpoint(ws: WebSocket) -> None:
    await ws.accept()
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
                    handle_user_message(ws, event, history)
                )

    except WebSocketDisconnect:
        logger.info("WebSocket disconnected")
    finally:
        if current_turn and not current_turn.done():
            current_turn.cancel()
