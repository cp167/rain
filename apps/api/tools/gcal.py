"""Calendars: the user's Google Calendar and, if connected, their iCloud
Calendar. Reading checks both and merges the results; adding goes to one.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import icloud
from scopes import CALENDAR_SCOPE
from tools.base import Tool, ToolContext, ToolError, ToolResult
from tools.google_client import google_request

logger = logging.getLogger(__name__)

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


def _time_range(ctx: ToolContext, args: dict[str, Any]) -> tuple[datetime, datetime]:
    start, _ = _parse_time(args.get("start"), ctx, "start")
    if args.get("end"):
        end, end_had_time = _parse_time(args.get("end"), ctx, "end")
        if not end_had_time:
            end += timedelta(days=1)  # a bare end date means "through that day"
    else:
        end = start + timedelta(days=1)
    if end <= start:
        raise ToolError("'end' must be after 'start'.")
    return start, end


async def _google_events(
    ctx: ToolContext, start: datetime, end: datetime, query: str
) -> list[dict[str, Any]]:
    params: dict[str, Any] = {
        "timeMin": start.isoformat(),
        "timeMax": end.isoformat(),
        "singleEvents": "true",   # expand repeating events into single ones
        "orderBy": "startTime",
        "maxResults": 25,
        "timeZone": ctx.timezone,
    }
    if query:
        params["q"] = query

    body = await google_request(ctx, "GET", EVENTS_URL, scope=CALENDAR_SCOPE, params=params)
    return [
        {
            "title": item.get("summary", "(no title)"),
            "start": _when(item.get("start", {})),
            "end": _when(item.get("end", {})),
            "all_day": "date" in item.get("start", {}),
            "location": item.get("location"),
            "description": (item.get("description") or "")[:300] or None,
            "calendar": "Google",
        }
        for item in body.get("items", [])
    ]


async def list_events(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
    start, end = _time_range(ctx, args)
    query = str(args.get("query", "")).strip()

    try:
        icloud_login = await icloud.get_login(ctx.user_id)
    except icloud.ICloudError as exc:
        raise ToolError(str(exc)) from None

    # Ask Google and iCloud at the same time.
    sources: dict[str, Any] = {"Google": _google_events(ctx, start, end, query)}
    if icloud_login is not None:
        sources["iCloud"] = icloud.list_events(
            ctx.user_id, icloud_login, start, end, _zone(ctx), query
        )
    results = await asyncio.gather(*sources.values(), return_exceptions=True)

    events: list[dict[str, Any]] = []
    problems: dict[str, str] = {}
    for source, result in zip(sources, results):
        if isinstance(result, (ToolError, icloud.ICloudError)):
            problems[source] = str(result)
        elif isinstance(result, BaseException):
            logger.warning("%s calendar failed: %s", source, result)
            problems[source] = f"{source} Calendar couldn't be reached."
        else:
            events.extend(result)

    if problems and not events and len(problems) == len(sources):
        # Every calendar failed: report it as a failure.
        raise ToolError(" ".join(problems.values()))

    events.sort(key=lambda e: e["start"])
    data: dict[str, Any] = {"count": len(events), "events": events}
    if problems:
        # Partly worked: say which calendar couldn't be checked.
        data["could_not_check"] = problems

    noun = "event" if len(events) == 1 else "events"
    checked = " + ".join(s for s in sources if s not in problems) or "none"
    return ToolResult(data=data, summary=f"{len(events)} {noun} ({checked})")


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

    description = str(args.get("description", "")).strip()
    location = str(args.get("location", "")).strip()

    # Which calendar? The one the user named; otherwise iCloud if it's
    # connected (the user's chosen main calendar), otherwise Google.
    try:
        icloud_login = await icloud.get_login(ctx.user_id)
    except icloud.ICloudError as exc:
        raise ToolError(str(exc)) from None
    account = str(args.get("account", "")).strip().lower()
    if account not in ("google", "icloud"):
        account = "icloud" if icloud_login else "google"

    if account == "icloud":
        if icloud_login is None:
            raise ToolError(
                "iCloud isn't connected. Ask the user to click 'Connect iCloud' at the top of the page."
            )
        try:
            calendar_name = await icloud.create_event(
                ctx.user_id, icloud_login, title, start, end,
                description=description, location=location,
                calendar_name=str(args.get("calendar_name", "")),
            )
        except icloud.ICloudError as exc:
            raise ToolError(str(exc)) from None
        return ToolResult(
            data={
                "created": True,
                "calendar": f"iCloud · {calendar_name}",
                "title": title,
                "start": start.isoformat(),
                "end": end.isoformat(),
            },
            summary=f"Added to iCloud: {title}, {start.strftime('%a %d %b, %I:%M %p')}",
        )

    event: dict[str, Any] = {
        "summary": title,
        "start": {"dateTime": start.isoformat(), "timeZone": ctx.timezone},
        "end": {"dateTime": end.isoformat(), "timeZone": ctx.timezone},
    }
    if description:
        event["description"] = description
    if location:
        event["location"] = location

    # No attendees are ever added, so creating an event never emails anyone.
    body = await google_request(
        ctx, "POST", EVENTS_URL, scope=CALENDAR_SCOPE,
        params={"sendUpdates": "none"}, json=event,
    )

    return ToolResult(
        data={
            "created": True,
            "calendar": "Google",
            "event_id": body.get("id"),
            "title": title,
            "start": start.isoformat(),
            "end": end.isoformat(),
            "link": body.get("htmlLink"),
        },
        summary=f"Added to Google: {title}, {start.strftime('%a %d %b, %I:%M %p')}",
    )


TOOLS = [
    Tool(
        name="calendar_list_events",
        description=(
            "List events on the user's calendars (Google, and iCloud if "
            "connected) between two moments. "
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
            "Add an event to one of the user's calendars. Goes to iCloud if "
            "it's connected, otherwise Google, unless the user names one. "
            "Only call this once you know the title, the date and the start "
            "time; if any is missing, ask the user first. Does not invite "
            "anyone else."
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
                "account": {
                    "type": "string",
                    "enum": ["icloud", "google"],
                    "description": "Only if the user says which: their iPhone/iCloud calendar or Google.",
                },
                "calendar_name": {
                    "type": "string",
                    "description": "Only for iCloud, and only if the user names a calendar (e.g. 'Work').",
                },
            },
            "required": ["title", "start"],
        },
        handler=create_event,
        requires_user=True,
    ),
]
