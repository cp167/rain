"""The WebSocket event protocol.

Everything the backend tells the frontend during a turn travels over one
WebSocket as a JSON object with a "type" field. These models define that
contract in one place, so the backend cannot emit an event shape the frontend
does not expect.

Direction is encoded in the class names:
  Client* -> sent by the browser to the server
  Server* -> sent by the server to the browser
"""

from __future__ import annotations

import time
from typing import Annotated, Any, Literal, Union

from pydantic import BaseModel, Field

# ---------------------------------------------------------------------------
# Client -> server
# ---------------------------------------------------------------------------


class ClientUserMessage(BaseModel):
    """A turn started by the user typing (later: speaking)."""

    type: Literal["user_message"] = "user_message"
    text: str
    # The browser's IANA timezone (e.g. "Asia/Kolkata"), so "today" and
    # "3 p.m." mean what the user expects.
    timezone: str | None = None


class ClientInterrupt(BaseModel):
    """User cut the assistant off mid-answer."""

    type: Literal["interrupt"] = "interrupt"


ClientEvent = Annotated[
    Union[ClientUserMessage, ClientInterrupt],
    Field(discriminator="type"),
]


# ---------------------------------------------------------------------------
# Server -> client
# ---------------------------------------------------------------------------

# The assistant's lifecycle. The HUD renders the orb from this.
AssistantState = Literal["idle", "listening", "thinking", "speaking"]


class ServerEvent(BaseModel):
    """Base class: every server event is timestamped on creation."""

    ts: float = Field(default_factory=time.time)


class StateEvent(ServerEvent):
    type: Literal["state"] = "state"
    state: AssistantState


class TokenEvent(ServerEvent):
    """One chunk of the assistant's reply, streamed as it is generated."""

    type: Literal["token"] = "token"
    text: str


class ToolStartEvent(ServerEvent):
    type: Literal["tool_start"] = "tool_start"
    call_id: str
    name: str
    args: dict[str, Any] = Field(default_factory=dict)


class ToolResultEvent(ServerEvent):
    type: Literal["tool_result"] = "tool_result"
    call_id: str
    name: str
    ok: bool
    summary: str
    duration_ms: int


class MemoryHitEvent(ServerEvent):
    """A stored memory that was retrieved and fed into the prompt."""

    type: Literal["memory_hit"] = "memory_hit"
    memory_id: str
    text: str
    score: float


class MetricsEvent(ServerEvent):
    """Per-turn performance numbers, shown in the HUD's metrics strip."""

    type: Literal["metrics"] = "metrics"
    ttft_ms: int | None = None          # time to first token
    total_ms: int | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None
    tool_calls: int = 0
    memory_ms: int | None = None  # time spent looking up memories
    memories_used: int = 0


class ErrorEvent(ServerEvent):
    type: Literal["error"] = "error"
    message: str


class TodoItem(BaseModel):
    id: str
    text: str
    done: bool


class PanelEvent(ServerEvent):
    """Show or close an on-screen panel.

    action "show" opens a panel (or replaces the one showing); "close"
    dismisses it. Panels stay up until closed, by the user saying so or
    clicking the close button. `highlight_id` marks the item that just
    changed, so the interface can animate it.
    """

    type: Literal["panel"] = "panel"
    action: Literal["show", "close"]
    kind: Literal["todos"] | None = None
    title: str | None = None
    items: list[TodoItem] = Field(default_factory=list)
    highlight_id: str | None = None


class HistoryMessage(BaseModel):
    role: Literal["user", "assistant"]
    text: str


class HistoryEvent(ServerEvent):
    """Sent once when the socket opens: the conversation so far, so a
    refreshed page shows what was already said."""

    type: Literal["history"] = "history"
    messages: list[HistoryMessage] = Field(default_factory=list)


class DoneEvent(ServerEvent):
    """The turn is finished; the frontend can re-enable input."""

    type: Literal["done"] = "done"


ServerEventUnion = Union[
    StateEvent,
    PanelEvent,
    HistoryEvent,
    TokenEvent,
    ToolStartEvent,
    ToolResultEvent,
    MemoryHitEvent,
    MetricsEvent,
    ErrorEvent,
    DoneEvent,
]
