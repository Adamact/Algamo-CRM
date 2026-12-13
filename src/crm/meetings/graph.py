"""Microsoft Graph calendarView delta (#127): read-only.

    page = await source.list_events(access_token, cursor=None, start=..., end=...)

- An initial pass asks `/me/calendarView/delta?startDateTime=…&endDateTime=…`; a stored
  nextLink or deltaLink continues (only Graph's own host is ever called).
- `Prefer: IdType="ImmutableId", odata.maxpagesize=50, outlook.timezone="UTC"`: ids survive
  moves, times are UTC.
- calendarView expands series: each occurrence is its own event with `seriesMasterId`
  and its own iCalUId. `@removed` entries are deletions (or occurrences that left the
  window); the sync soft-deletes them.
- calendarView delta supports no `$select` or `$filter`; Calendars.ReadBasic returns no
  bodies, and the parser never reads one.
"""

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Protocol
from urllib.parse import urlsplit

import httpx

from crm.mail.graph.client import GRAPH_BASE, GraphClient

CALENDAR_PREFER = {"Prefer": 'IdType="ImmutableId", odata.maxpagesize=50, outlook.timezone="UTC"'}


@dataclass(frozen=True)
class Attendee:
    email: str
    name: str | None
    response: str | None


@dataclass(frozen=True)
class CalendarEvent:
    external_id: str
    ical_uid: str | None
    series_master_id: str | None
    subject: str | None
    starts_at: datetime
    ends_at: datetime
    is_all_day: bool
    is_cancelled: bool
    is_private: bool
    is_online_meeting: bool
    show_as: str | None
    organizer: Attendee | None
    attendees: tuple[Attendee, ...]
    last_modified_at: datetime | None


@dataclass(frozen=True)
class CalendarPage:
    events: tuple[CalendarEvent, ...]
    removed_ids: tuple[str, ...] = ()
    next_cursor: str | None = None
    delta_cursor: str | None = None


class CalendarSource(Protocol):
    async def list_events(
        self,
        access_token: str,
        *,
        cursor: str | None,
        start: datetime,
        end: datetime,
    ) -> CalendarPage: ...


class UnexpectedCalendarCursor(ValueError):
    """A stored cursor that is not a Graph URL; never followed."""


def _graph_url(cursor: str) -> str:
    parts = urlsplit(cursor)
    base = urlsplit(GRAPH_BASE)
    if parts.scheme != "https" or parts.netloc != base.netloc:
        raise UnexpectedCalendarCursor("cursor is not a Graph URL")
    return cursor


def _iso(moment: datetime) -> str:
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _moment(value: object) -> datetime | None:
    """Graph's dateTimeTimeZone (UTC by the Prefer header), or an ISO timestamp. A zone
    name other than UTC would be Windows-style and unreadable here, so a naive time is
    read as UTC, which is what was asked for."""
    raw = value.get("dateTime") if isinstance(value, dict) else value
    if not raw:
        return None
    text = str(raw).replace("Z", "+00:00")
    head, dot, tail = text.partition(".")
    if dot:
        # Graph gives seven fractional digits; Python reads at most six.
        digits = len(tail) - len(tail.lstrip("0123456789"))
        text = f"{head}.{tail[: min(digits, 6)]}{tail[digits:]}" if digits else head + tail
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def _attendee(entry: object) -> Attendee | None:
    if not isinstance(entry, dict):
        return None
    email = entry.get("emailAddress") or {}
    address = str(email.get("address") or "").strip().lower()
    if "@" not in address:
        return None
    status = entry.get("status") or {}
    response = status.get("response") if isinstance(status, dict) else None
    name = email.get("name")
    return Attendee(address, str(name)[:300] if name else None, str(response) if response else None)


def parse_event(item: dict[str, Any]) -> CalendarEvent | None:
    starts = _moment(item.get("start"))
    ends = _moment(item.get("end"))
    if not item.get("id") or starts is None or ends is None:
        return None
    attendees = tuple(a for a in (_attendee(e) for e in item.get("attendees") or []) if a)
    subject = item.get("subject")
    return CalendarEvent(
        external_id=str(item["id"]),
        ical_uid=str(item["iCalUId"]) if item.get("iCalUId") else None,
        series_master_id=str(item["seriesMasterId"]) if item.get("seriesMasterId") else None,
        subject=str(subject)[:500] if subject else None,
        starts_at=starts,
        ends_at=max(ends, starts),
        is_all_day=bool(item.get("isAllDay")),
        is_cancelled=bool(item.get("isCancelled")),
        is_private=str(item.get("sensitivity") or "").lower() in ("private", "confidential"),
        is_online_meeting=bool(item.get("isOnlineMeeting")),
        show_as=str(item["showAs"])[:40] if item.get("showAs") else None,
        organizer=_attendee(item.get("organizer")),
        attendees=attendees,
        last_modified_at=_moment(item.get("lastModifiedDateTime")),
    )


def parse_page(payload: dict[str, Any]) -> CalendarPage:
    events: list[CalendarEvent] = []
    removed: list[str] = []
    for item in payload.get("value") or []:
        if not isinstance(item, dict) or not item.get("id"):
            continue
        if "@removed" in item:
            removed.append(str(item["id"]))
            continue
        # A series master is not shown; calendarView returns its occurrences.
        if str(item.get("type") or "") == "seriesMaster":
            continue
        event = parse_event(item)
        if event is not None:
            events.append(event)
    next_link = payload.get("@odata.nextLink")
    return CalendarPage(
        events=tuple(events),
        removed_ids=tuple(removed),
        next_cursor=str(next_link) if next_link else None,
        delta_cursor=None if next_link else payload.get("@odata.deltaLink"),
    )


class GraphCalendarSource:
    def __init__(
        self,
        transport: httpx.AsyncBaseTransport | None = None,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self._transport = transport
        self._sleep = sleep

    async def list_events(
        self,
        access_token: str,
        *,
        cursor: str | None,
        start: datetime,
        end: datetime,
    ) -> CalendarPage:
        async with GraphClient(access_token, transport=self._transport, sleep=self._sleep) as graph:
            if cursor:
                payload = await graph.get_json(_graph_url(cursor), headers=CALENDAR_PREFER)
            else:
                payload = await graph.get_json(
                    "/me/calendarView/delta",
                    headers=CALENDAR_PREFER,
                    startDateTime=_iso(start),
                    endDateTime=_iso(end),
                )
        return parse_page(payload)


_source: CalendarSource | None = None


def get_calendar_source() -> CalendarSource:
    global _source
    if _source is None:
        _source = GraphCalendarSource()
    return _source


def set_calendar_source(source: CalendarSource | None) -> None:
    """Tests install a fake source; None restores Graph."""
    global _source
    _source = source
