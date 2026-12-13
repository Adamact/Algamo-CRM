"""Reading Outlook calendars (#127) with Graph mocked: calendarView delta pages, removed
items, series, seven-digit fractions, the cursor's host, and the scopes asked for. All
names and addresses are fictional (reserved domains)."""

from datetime import UTC, datetime

import httpx
import pytest

from crm.mail.errors import ForbiddenMailScopeError
from crm.mail.graph.client import GraphError
from crm.mail.scopes import (
    CALENDAR_SCOPE,
    MICROSOFT_CALENDAR_SCOPES,
    MICROSOFT_MAIL_SCOPES,
    build_scope_param,
    has_calendar_scope,
)
from crm.meetings.graph import (
    CALENDAR_PREFER,
    GraphCalendarSource,
    UnexpectedCalendarCursor,
    parse_event,
    parse_page,
)
from crm.security.forbidden_scopes import FORBIDDEN_MAIL_SCOPES, is_forbidden_scope

START = datetime(2026, 3, 1, tzinfo=UTC)
END = datetime(2026, 6, 1, tzinfo=UTC)
NEXT = "https://graph.microsoft.com/v1.0/me/calendarView/delta?$skiptoken=nasta"
DELTA = "https://graph.microsoft.com/v1.0/me/calendarView/delta?$deltatoken=klar"


def item(**over: object) -> dict[str, object]:
    base: dict[str, object] = {
        "id": "AAMk-1",
        "iCalUId": "040000008200E-1",
        "type": "singleInstance",
        "subject": "Genomgång av offert",
        "start": {"dateTime": "2026-03-30T08:00:00.0000000", "timeZone": "UTC"},
        "end": {"dateTime": "2026-03-30T09:00:00.0000000", "timeZone": "UTC"},
        "isAllDay": False,
        "isCancelled": False,
        "sensitivity": "normal",
        "isOnlineMeeting": True,
        "showAs": "busy",
        "organizer": {"emailAddress": {"name": "Anna Berg", "address": "Anna@Example.com"}},
        "attendees": [
            {
                "emailAddress": {"name": "Bertil Öberg", "address": "bertil@kund.example.org"},
                "status": {"response": "accepted"},
            },
            {"emailAddress": {"name": "Rum 3"}},
        ],
        "lastModifiedDateTime": "2026-03-01T10:00:00.1234567Z",
    }
    base.update(over)
    return base


def test_an_event_is_read_in_utc_with_lower_cased_addresses() -> None:
    event = parse_event(item())
    assert event is not None
    assert event.starts_at == datetime(2026, 3, 30, 8, tzinfo=UTC)
    assert event.ends_at == datetime(2026, 3, 30, 9, tzinfo=UTC)
    assert event.last_modified_at == datetime(2026, 3, 1, 10, 0, 0, 123456, tzinfo=UTC)
    assert event.organizer is not None and event.organizer.email == "anna@example.com"
    # An attendee without an address (a room) is left out.
    assert [a.email for a in event.attendees] == ["bertil@kund.example.org"]
    assert event.attendees[0].response == "accepted"
    assert event.is_online_meeting and not event.is_private


def test_private_and_confidential_are_marked_private() -> None:
    for level in ("private", "confidential", "Private"):
        event = parse_event(item(sensitivity=level))
        assert event is not None and event.is_private


def test_a_page_skips_series_masters_and_collects_removed_items() -> None:
    page = parse_page(
        {
            "value": [
                item(id="occ-1", type="occurrence", seriesMasterId="master-1"),
                item(id="master-1", type="seriesMaster"),
                {"id": "gone-1", "@removed": {"reason": "deleted"}},
                item(id="", subject="utan id"),
                "inte ett objekt",
            ],
            "@odata.nextLink": NEXT,
        }
    )
    assert [e.external_id for e in page.events] == ["occ-1"]
    assert page.events[0].series_master_id == "master-1"
    assert page.removed_ids == ("gone-1",)
    assert page.next_cursor == NEXT and page.delta_cursor is None

    last = parse_page({"value": [], "@odata.deltaLink": DELTA})
    assert last.next_cursor is None and last.delta_cursor == DELTA


def test_a_bad_time_drops_the_event() -> None:
    assert parse_event(item(start={"dateTime": "inte en tid"})) is None
    assert parse_event(item(end=None)) is None


def transport(seen: list[httpx.Request], status: int = 200, body: object = None):
    def handle(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if status != 200:
            return httpx.Response(status, json={"error": {"code": "SyncStateNotFound"}})
        return httpx.Response(200, json=body or {"value": [item()], "@odata.deltaLink": DELTA})

    return httpx.MockTransport(handle)


async def _no_sleep(_: float) -> None:
    return None


async def test_the_first_request_asks_for_the_window_in_utc_with_immutable_ids() -> None:
    seen: list[httpx.Request] = []
    source = GraphCalendarSource(transport=transport(seen), sleep=_no_sleep)
    page = await source.list_events("fiktiv-token", cursor=None, start=START, end=END)
    assert len(page.events) == 1 and page.delta_cursor == DELTA
    request = seen[0]
    assert request.method == "GET"
    assert request.url.path == "/v1.0/me/calendarView/delta"
    assert request.url.params["startDateTime"] == "2026-03-01T00:00:00Z"
    assert request.url.params["endDateTime"] == "2026-06-01T00:00:00Z"
    assert request.headers["Prefer"] == CALENDAR_PREFER["Prefer"]
    assert 'IdType="ImmutableId"' in request.headers["Prefer"]


async def test_a_cursor_is_followed_only_on_graph() -> None:
    seen: list[httpx.Request] = []
    source = GraphCalendarSource(transport=transport(seen), sleep=_no_sleep)
    await source.list_events("fiktiv-token", cursor=NEXT, start=START, end=END)
    assert str(seen[0].url).startswith("https://graph.microsoft.com/v1.0/me/calendarView/delta")
    for bad in (
        "https://angripare.example.net/v1.0/me/calendarView/delta",
        "http://graph.microsoft.com/v1.0/me/calendarView/delta",
    ):
        with pytest.raises(UnexpectedCalendarCursor):
            await source.list_events("fiktiv-token", cursor=bad, start=START, end=END)
    assert len(seen) == 1


async def test_an_expired_delta_link_comes_back_as_410() -> None:
    source = GraphCalendarSource(transport=transport([], status=410), sleep=_no_sleep)
    with pytest.raises(GraphError) as raised:
        await source.list_events("fiktiv-token", cursor=DELTA, start=START, end=END)
    assert raised.value.status == 410


def test_the_calendar_scope_reads_only() -> None:
    assert CALENDAR_SCOPE.endswith("/Calendars.ReadBasic")
    assert (*MICROSOFT_MAIL_SCOPES, CALENDAR_SCOPE) == MICROSOFT_CALENDAR_SCOPES
    # The authorization request accepts it; any calendar write scope is refused (R1).
    assert "Calendars.ReadBasic" in build_scope_param(MICROSOFT_CALENDAR_SCOPES)
    writes = [s for s in FORBIDDEN_MAIL_SCOPES if s.lower().startswith("calendars.")]
    assert writes
    for scope in writes:
        assert is_forbidden_scope(scope)
        assert is_forbidden_scope("https://graph.microsoft.com/" + scope)
        with pytest.raises(ForbiddenMailScopeError):
            build_scope_param((*MICROSOFT_MAIL_SCOPES, "https://graph.microsoft.com/" + scope))
    assert not is_forbidden_scope("Calendars.ReadBasic")
    assert not is_forbidden_scope("Calendars.Read")


def test_a_grant_counts_with_read_basic_or_read() -> None:
    assert has_calendar_scope([*MICROSOFT_MAIL_SCOPES, CALENDAR_SCOPE])
    assert has_calendar_scope(["https://graph.microsoft.com/Calendars.Read"])
    assert has_calendar_scope(["Calendars.ReadBasic"])
    assert not has_calendar_scope(MICROSOFT_MAIL_SCOPES)
