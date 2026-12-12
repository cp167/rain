"""iCloud Calendar, through CalDAV.

Apple has no modern calendar API. The only way in is CalDAV: an older,
standard protocol (XML over HTTP) that every calendar server speaks. The
user signs in with their Apple ID and an app-specific password, a separate
password Apple generates for one app, which the user can revoke at any time
without touching their real password.

This file has three parts:
  1. Talking to the CalDAV server (finding calendars, reading and adding
     events), using the `caldav` library.
  2. The /icloud routes the interface uses to connect and disconnect.
  3. Small async helpers the calendar tools call.

The `caldav` library is synchronous: each call waits for the network. To
keep that from freezing the server, every call runs in a worker thread via
asyncio.to_thread, and calendars are searched in parallel.
"""

from __future__ import annotations

import asyncio
import logging
import time
import uuid
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any
from zoneinfo import ZoneInfo

import caldav
from caldav.lib import error as caldav_error
from fastapi import APIRouter, Depends, HTTPException, Request, status
from icalendar import Calendar as ICalendar
from icalendar import Event as ICalEvent
from pydantic import BaseModel, Field
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

import crypto
from auth import current_user
from config import settings
from db import SessionLocal, get_session
from models import ICloudAccount

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/icloud", tags=["icloud"])

# Calendars rarely change, so the list is remembered for a while instead of
# being looked up (three requests to Apple) on every question.
CALENDAR_CACHE_SECONDS = 600

MAX_EVENTS = 25


class ICloudError(Exception):
    """A problem worth telling the user about, in plain words."""


@dataclass
class CalendarInfo:
    name: str
    url: str


@dataclass
class Login:
    apple_id: str
    password: str


# user_id -> (expires_at, calendars)
_calendar_cache: dict[str, tuple[float, list[CalendarInfo]]] = {}


# ---------------------------------------------------------------------------
# 1. CalDAV (synchronous; always called through asyncio.to_thread)
# ---------------------------------------------------------------------------


def _client(login: Login) -> caldav.DAVClient:
    return caldav.DAVClient(
        url=settings.icloud_caldav_url,
        username=login.apple_id,
        password=login.password,
        timeout=10,
    )


def _discover_calendars(login: Login) -> list[CalendarInfo]:
    """Find the user's calendars that can hold events.

    iCloud also keeps old-style reminder lists as CalDAV "calendars" that
    only hold to-dos, so those are left out.
    """
    try:
        principal = _client(login).principal()
        found: list[CalendarInfo] = []
        for calendar in principal.calendars():
            try:
                components = calendar.get_supported_components()
            except Exception:
                components = ["VEVENT"]  # not reported: assume it holds events
            if "VEVENT" in components:
                found.append(CalendarInfo(name=calendar.name or "Calendar", url=str(calendar.url)))
        return found
    except caldav_error.AuthorizationError:
        raise ICloudError(
            "Apple rejected the Apple ID or app-specific password. "
            "Check them, or create a new app-specific password."
        ) from None


def _to_local(value: date | datetime, zone: ZoneInfo) -> tuple[str, bool]:
    """An event time as local ISO text, plus whether it's an all-day date."""
    if isinstance(value, datetime):
        if value.tzinfo is None:
            value = value.replace(tzinfo=zone)  # "floating" time: the user's own
        return value.astimezone(zone).isoformat(), False
    return value.isoformat(), True


def _search_calendar(
    login: Login, calendar: CalendarInfo, start: datetime, end: datetime, zone: ZoneInfo
) -> list[dict[str, Any]]:
    """Events in one calendar between start and end, repeats expanded."""
    # A separate client per thread: the underlying HTTP session isn't meant
    # to be shared between threads running at the same time.
    remote = caldav.Calendar(client=_client(login), url=calendar.url)
    results = remote.search(start=start, end=end, event=True, expand=True)

    events = []
    for result in results:
        component = result.icalendar_component
        dtstart = component.get("dtstart")
        if dtstart is None:
            continue
        start_text, all_day = _to_local(dtstart.dt, zone)

        dtend = component.get("dtend")
        if dtend is not None:
            end_text, _ = _to_local(dtend.dt, zone)
        elif component.get("duration") is not None:
            end_text, _ = _to_local(dtstart.dt + component.get("duration").dt, zone)
        else:
            end_text = start_text

        events.append(
            {
                "title": str(component.get("summary", "(no title)")),
                "start": start_text,
                "end": end_text,
                "all_day": all_day,
                "location": str(component.get("location")) if component.get("location") else None,
                "description": (str(component.get("description") or "")[:300]) or None,
                "calendar": f"iCloud · {calendar.name}",
            }
        )
    return events


def _save_event(login: Login, calendar: CalendarInfo, ics: str) -> None:
    caldav.Calendar(client=_client(login), url=calendar.url).save_event(ics)


# ---------------------------------------------------------------------------
# 2. Connect and disconnect
# ---------------------------------------------------------------------------


class ConnectRequest(BaseModel):
    apple_id: str = Field(min_length=3, max_length=320)
    # Apple's app-specific passwords look like abcd-efgh-ijkl-mnop.
    app_password: str = Field(min_length=8, max_length=64)


@router.post("/connect")
async def connect(
    body: ConnectRequest,
    request: Request,
    session: AsyncSession = Depends(get_session),
) -> dict[str, object]:
    user = await current_user(request, session)
    login = Login(apple_id=body.apple_id.strip(), password=body.app_password.strip())

    # Check the details actually work before saving them.
    try:
        calendars = await asyncio.to_thread(_discover_calendars, login)
    except ICloudError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from None
    except Exception:
        logger.exception("iCloud connect failed")
        raise HTTPException(
            status.HTTP_502_BAD_GATEWAY, "Couldn't reach iCloud. Try again in a minute."
        ) from None

    existing = (
        await session.execute(select(ICloudAccount).where(ICloudAccount.user_id == user.id))
    ).scalar_one_or_none()
    account = existing or ICloudAccount(user_id=user.id)
    account.apple_id = login.apple_id
    account.app_password_enc = crypto.encrypt(login.password)
    session.add(account)
    await session.commit()

    _calendar_cache[user.id] = (time.monotonic() + CALENDAR_CACHE_SECONDS, calendars)
    return {"connected": True, "calendars": [c.name for c in calendars]}


@router.delete("/connect")
async def disconnect(
    request: Request,
    session: AsyncSession = Depends(get_session),
) -> dict[str, bool]:
    user = await current_user(request, session)
    await session.execute(delete(ICloudAccount).where(ICloudAccount.user_id == user.id))
    await session.commit()
    _calendar_cache.pop(user.id, None)
    return {"connected": False}


# ---------------------------------------------------------------------------
# 3. Helpers for the calendar tools
# ---------------------------------------------------------------------------


async def get_login(user_id: str | None) -> Login | None:
    """The user's iCloud login, or None if iCloud isn't connected."""
    if user_id is None:
        return None
    async with SessionLocal() as session:
        account = (
            await session.execute(select(ICloudAccount).where(ICloudAccount.user_id == user_id))
        ).scalar_one_or_none()
    if account is None:
        return None
    password = crypto.try_decrypt(account.app_password_enc)
    if password is None:
        raise ICloudError("Rain's saved iCloud login can't be read any more. Reconnect iCloud.")
    return Login(apple_id=account.apple_id, password=password)


async def _calendars(user_id: str, login: Login) -> list[CalendarInfo]:
    cached = _calendar_cache.get(user_id)
    if cached and cached[0] > time.monotonic():
        return cached[1]
    calendars = await asyncio.to_thread(_discover_calendars, login)
    _calendar_cache[user_id] = (time.monotonic() + CALENDAR_CACHE_SECONDS, calendars)
    return calendars


async def list_events(
    user_id: str, login: Login, start: datetime, end: datetime, zone: ZoneInfo, query: str = ""
) -> list[dict[str, Any]]:
    calendars = await _calendars(user_id, login)

    # Search every calendar at the same time rather than one after another.
    batches = await asyncio.gather(
        *(asyncio.to_thread(_search_calendar, login, c, start, end, zone) for c in calendars),
        return_exceptions=True,
    )

    events: list[dict[str, Any]] = []
    for calendar, batch in zip(calendars, batches):
        if isinstance(batch, caldav_error.AuthorizationError):
            _calendar_cache.pop(user_id, None)
            raise ICloudError("Apple rejected Rain's iCloud login. It may have been revoked; reconnect iCloud.")
        if isinstance(batch, BaseException):
            logger.warning("iCloud calendar %r failed: %s", calendar.name, batch)
            continue
        events.extend(batch)

    if query:
        needle = query.lower()
        events = [
            e for e in events
            if needle in " ".join(str(e.get(k) or "") for k in ("title", "location", "description")).lower()
        ]

    events.sort(key=lambda e: e["start"])
    return events[:MAX_EVENTS]


async def create_event(
    user_id: str,
    login: Login,
    title: str,
    start: datetime,
    end: datetime,
    description: str = "",
    location: str = "",
    calendar_name: str = "",
) -> str:
    """Add an event and return the name of the calendar it went into."""
    calendars = await _calendars(user_id, login)
    if not calendars:
        raise ICloudError("No iCloud calendar that can hold events was found.")

    # The named calendar if asked for; otherwise iCloud's usual default
    # ("Calendar" or "Home"); otherwise the first one.
    wanted = calendar_name.strip().lower()
    by_name = {c.name.lower(): c for c in calendars}
    if wanted and wanted not in by_name:
        names = ", ".join(c.name for c in calendars)
        raise ICloudError(f"There's no iCloud calendar called '{calendar_name}'. The calendars are: {names}.")
    target = by_name.get(wanted) or by_name.get("calendar") or by_name.get("home") or calendars[0]

    event = ICalEvent()
    event.add("uid", f"{uuid.uuid4()}@rain")
    event.add("dtstamp", datetime.now(UTC))
    # Stored in UTC, which every CalDAV server accepts; iCloud shows it in
    # the user's local time.
    event.add("dtstart", start.astimezone(UTC))
    event.add("dtend", end.astimezone(UTC))
    event.add("summary", title)
    if description:
        event.add("description", description)
    if location:
        event.add("location", location)

    wrapper = ICalendar()
    wrapper.add("prodid", "-//Rain//EN")
    wrapper.add("version", "2.0")
    wrapper.add_component(event)

    await asyncio.to_thread(_save_event, login, target, wrapper.to_ical().decode())
    return target.name


