"""Google Calendar: read the user's schedule and add events to it."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from scopes import CALENDAR_SCOPE
from tools.base import Tool, ToolContext, ToolError, ToolResult
from tools.google_client import google_request

EVENTS_URL = "https://www.googleapis.com/calendar/v3/calendars/primary/events"


def _zone(ctx: ToolContext) -> ZoneInfo:
    try:
        return ZoneInfo(ctx.timezone)
    except (ZoneInfoNotFoundError, ValueError):
        return ZoneInfo("UTC")


def _parse_time(value: Any, ctx: ToolContext, field: str) -> tuple[datetime, bool]:
    """Turn the model's date or date-time text into a datetime.

    Returns (moment, had_time). A value with no timezone is taken to be in
    the user's own timezone, which is what people mean when they say "3 p.m.".
    """
    text = str(value or "").strip()
    if not text:
        raise ToolError(f"'{field}' is missing.")
    try:
        moment = datetime.fromisoformat(text)
    except ValueError:
        raise ToolError(
            f"'{field}' must look like 2026-11-17 or 2026-11-17T15:00:00, not '{text}'."
        ) from None

    had_time = "T" in text or " " in text
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=_zone(ctx))
    return moment, had_time


def _when(point: dict[str, Any]) -> str:
    """An event's start or end: a date-time, or just a date if all-day."""
    return point.get("dateTime") or point.get("date") or ""


async def list_events(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
    start, _ = _parse_time(args.get("start"), ctx, "start")

    if args.get("end"):
        end, end_had_time = _parse_time(args.get("end"), ctx, "end")
        if not end_had_time:
            end += timedelta(days=1)  # a bare end date means "through that day"
    else:
        end = start + timedelta(days=1)

    if end <= start:
        raise ToolError("'end' must be after 'start'.")

    params: dict[str, Any] = {
        "timeMin": start.isoformat(),
        "timeMax": end.isoformat(),
        "singleEvents": "true",   # expand repeating events into single ones
        "orderBy": "startTime",
        "maxResults": 25,
        "timeZone": ctx.timezone,
    }
    if query := str(args.get("query", "")).strip():
        params["q"] = query

    body = await google_request(ctx, "GET", EVENTS_URL, scope=CALENDAR_SCOPE, params=params)

    events = [
        {
            "event_id": item.get("id"),
            "title": item.get("summary", "(no title)"),
            "start": _when(item.get("start", {})),
            "end": _when(item.get("end", {})),
            "all_day": "date" in item.get("start", {}),
            "location": item.get("location"),
            "description": (item.get("description") or "")[:300] or None,
        }
        for item in body.get("items", [])
    ]

    noun = "event" if len(events) == 1 else "events"
    return ToolResult(
        data={"count": len(events), "events": events},
        summary=f"{len(events)} {noun}",
    )


async def create_event(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
    title = str(args.get("title", "")).strip()
    if not title:
        raise ToolError("The event needs a title.")

    start, start_had_time = _parse_time(args.get("start"), ctx, "start")
    if not start_had_time:
        raise ToolError("'start' needs a time as well as a date, like 2026-11-17T15:00:00.")

    if args.get("end"):
        end, _ = _parse_time(args.get("end"), ctx, "end")
    else:
        end = start + timedelta(hours=1)
    if end <= start:
        raise ToolError("'end' must be after 'start'.")

    event: dict[str, Any] = {
        "summary": title,
        "start": {"dateTime": start.isoformat(), "timeZone": ctx.timezone},
        "end": {"dateTime": end.isoformat(), "timeZone": ctx.timezone},
    }
    if description := str(args.get("description", "")).strip():
        event["description"] = description
    if location := str(args.get("location", "")).strip():
        event["location"] = location

    # No attendees are ever added, so creating an event never emails anyone.
    body = await google_request(
        ctx, "POST", EVENTS_URL, scope=CALENDAR_SCOPE,
        params={"sendUpdates": "none"}, json=event,
    )

    return ToolResult(
        data={
            "created": True,
            "event_id": body.get("id"),
            "title": title,
            "start": start.isoformat(),
            "end": end.isoformat(),
            "link": body.get("htmlLink"),
        },
        summary=f"Added: {title}, {start.strftime('%a %d %b, %I:%M %p')}",
    )


TOOLS = [
    Tool(
        name="calendar_list_events",
        description=(
            "List events on the user's Google Calendar between two moments. "
            "Use for questions about their schedule, meetings, plans, or "
            "whether they are free. Work out the dates from the current date "
            "given in your instructions."
        ),
        parameters={
            "type": "object",
            "properties": {
                "start": {
                    "type": "string",
                    "description": (
                        "Start of the range in the user's local time, ISO format: "
                        "2026-11-17 or 2026-11-17T09:00:00."
                    ),
                },
                "end": {
                    "type": "string",
                    "description": (
                        "End of the range, same format. A date alone includes that "
                        "whole day. Defaults to one day after start."
                    ),
                },
                "query": {
                    "type": "string",
                    "description": "Optional text the event should contain.",
                },
            },
            "required": ["start"],
        },
        handler=list_events,
        requires_user=True,
    ),
    Tool(
        name="calendar_create_event",
        description=(
            "Add an event to the user's Google Calendar. Only call this once "
            "you know the title, the date and the start time; if any is "
            "missing, ask the user first. Does not invite anyone else."
        ),
        parameters={
            "type": "object",
            "properties": {
                "title": {"type": "string", "description": "Name of the event."},
                "start": {
                    "type": "string",
                    "description": "Start in the user's local time: 2026-11-17T15:00:00.",
                },
                "end": {
                    "type": "string",
                    "description": "End, same format. Defaults to one hour after start.",
                },
                "description": {"type": "string", "description": "Optional details."},
                "location": {"type": "string", "description": "Optional place."},
            },
            "required": ["title", "start"],
        },
        handler=create_event,
        requires_user=True,
    ),
]
