"""Shared building blocks for tools.

A tool is something Rain can do in the world: look up the weather, save a
note, read a calendar. Each one is described to the model (name, description,
parameters) and backed by an async Python function that does the work.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any


class ToolError(Exception):
    """A failure the model should hear about in plain words.

    Raise this for expected problems ("city not found", "not signed in").
    The message is sent back to the model, which explains it to the user.
    """


@dataclass
class ToolContext:
    """What a tool is allowed to know about the current conversation."""

    user_id: str | None      # None when nobody is signed in
    timezone: str            # IANA name, e.g. "Asia/Kolkata"


@dataclass
class ToolResult:
    """What a tool hands back.

    `data` goes to the model so it can answer the user.
    `summary` is one short line for the interface's tool card.
    """

    data: dict[str, Any]
    summary: str


ToolHandler = Callable[[ToolContext, dict[str, Any]], Awaitable[ToolResult]]


@dataclass
class Tool:
    name: str
    # The model decides when to call a tool from this text alone, so it says
    # what the tool does and when to use it.
    description: str
    # JSON Schema for the arguments.
    parameters: dict[str, Any]
    handler: ToolHandler
    # True when the tool reads or writes a specific person's data.
    requires_user: bool = False
    # Google permissions needed. Empty for tools that don't touch Google.
    required_scopes: list[str] = field(default_factory=list)
