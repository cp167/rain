"""The /ws WebSocket endpoint.

One connection per browser tab. The browser sends a ClientEvent; the server
replies with a stream of ServerEvents until it sends DoneEvent.

Right now the "assistant" is a placeholder that echoes the message back one
word at a time. That is deliberate: this step proves the transport and the
event protocol work end to end. The next step swaps the placeholder for a real
Gemini call without changing anything the frontend sees.
"""

from __future__ import annotations

import asyncio
import logging
import time

from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from pydantic import TypeAdapter, ValidationError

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


async def send_event(ws: WebSocket, event: ServerEventUnion) -> None:
    """Serialise and send one event. Single choke point for all outbound data."""
    await ws.send_text(event.model_dump_json())


async def handle_user_message(ws: WebSocket, message: ClientUserMessage) -> None:
    """Produce one assistant turn.

    Placeholder implementation: echoes the user's text word by word with a
    small delay, so the frontend sees a realistic token stream.
    """
    started = time.perf_counter()
    ttft_ms: int | None = None

    await send_event(ws, StateEvent(state="thinking"))

    # Simulate the model's initial latency before the first token arrives.
    await asyncio.sleep(0.3)

    await send_event(ws, StateEvent(state="speaking"))

    reply = f"You said: {message.text}"
    for word in reply.split():
        if ttft_ms is None:
            ttft_ms = int((time.perf_counter() - started) * 1000)
        await send_event(ws, TokenEvent(text=word + " "))
        await asyncio.sleep(0.05)

    total_ms = int((time.perf_counter() - started) * 1000)

    await send_event(ws, MetricsEvent(ttft_ms=ttft_ms, total_ms=total_ms))
    await send_event(ws, StateEvent(state="idle"))
    await send_event(ws, DoneEvent())


@router.websocket("/ws")
async def websocket_endpoint(ws: WebSocket) -> None:
    await ws.accept()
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
                    await send_event(ws, StateEvent(state="idle"))
                    await send_event(ws, DoneEvent())
                continue

            if event.type == "user_message":
                # Ignore a new message while one is still generating; the
                # client should send an interrupt first.
                if current_turn and not current_turn.done():
                    await send_event(ws, ErrorEvent(message="Turn already in progress"))
                    continue
                current_turn = asyncio.create_task(handle_user_message(ws, event))

    except WebSocketDisconnect:
        logger.info("WebSocket disconnected")
    finally:
        if current_turn and not current_turn.done():
            current_turn.cancel()
