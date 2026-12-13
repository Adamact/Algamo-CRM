"""Möten (#127) end to end with Graph mocked: what a calendar run stores and leaves out,
delta and resync, throttling and consent, meetings on records and the timeline, one meeting
synced by two members, "Dela med organisationen", "Koppla från kalender" and the card. All
names and addresses are fictional (reserved domains)."""

import uuid
from collections.abc import AsyncIterator, Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
from cryptography.fernet import Fernet
from fastapi import FastAPI

from crm.core.config import Settings, get_settings
from crm.core.db import Database
from crm.mail.fake_provider import FakeMailProvider
from crm.mail.graph.client import GraphError
from crm.mail.registry import register_mail_provider, registered_providers
from crm.mail.scopes import MICROSOFT_CALENDAR_SCOPES
from crm.main import create_app
from crm.meetings.graph import Attendee, CalendarEvent, CalendarPage
from crm.meetings.sync import sync_calendar
from crm.security.csrf import CSRF_HEADER
from integration.conftest import AppConnection, HarnessDatabase
from integration.follow_ups.test_drafts import _connect
from integration.kunder.test_quote_workflow import audit, person
from integration.tenancy import in_context, sign_in
from integration.test_members import Org, make_org

pytestmark = pytest.mark.integration

DELTA = "https://graph.microsoft.com/v1.0/me/calendarView/delta?$deltatoken=klar"
NEXT = "https://graph.microsoft.com/v1.0/me/calendarView/delta?$skiptoken=nasta"
BERTIL = "bertil@kund.example.org"
CECILIA = "cecilia@kund.example.org"


class FakeSource:
    """Pages (or errors) in order; records each request."""

    def __init__(self) -> None:
        self.script: list[CalendarPage | Exception] = []
        self.cursors: list[str | None] = []

    async def list_events(
        self, access_token: str, *, cursor: str | None, start: datetime, end: datetime
    ) -> CalendarPage:
        self.cursors.append(cursor)
        step = self.script.pop(0)
        if isinstance(step, Exception):
            raise step
        return step


def meeting(
    external_id: str,
    *attendees: str,
    organizer: str = "anna.saljare@saljbolaget.example.com",
    days: int = 2,
    **over: Any,
) -> CalendarEvent:
    starts = datetime.now(UTC).replace(microsecond=0) + timedelta(days=days)
    values: dict[str, Any] = {
        "external_id": external_id,
        "ical_uid": f"ical-{external_id}",
        "series_master_id": None,
        "subject": "Genomgång av offert",
        "starts_at": starts,
        "ends_at": starts + timedelta(hours=1),
        "is_all_day": False,
        "is_cancelled": False,
        "is_private": False,
        "is_online_meeting": True,
        "show_as": "busy",
        "organizer": Attendee(organizer, "Anna Säljare", None),
        "attendees": tuple(Attendee(a, None, "accepted") for a in attendees),
        "last_modified_at": None,
    }
    values.update(over)
    return CalendarEvent(**values)


def page(*events: CalendarEvent, removed: tuple[str, ...] = (), more: bool = False) -> CalendarPage:
    return CalendarPage(
        events=events,
        removed_ids=removed,
        next_cursor=NEXT if more else None,
        delta_cursor=None if more else DELTA,
    )


@pytest.fixture(autouse=True)
def _keys(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setenv("TOKEN_ENCRYPTION_KEYS", Fernet.generate_key().decode())
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.fixture
async def calendar_app(
    test_database: HarnessDatabase, monkeypatch: pytest.MonkeyPatch
) -> AsyncIterator[tuple[FastAPI, FakeMailProvider]]:
    monkeypatch.setenv("DATABASE_URL", test_database.app_url)
    monkeypatch.setenv("MICROSOFT_CLIENT_ID", "00000000-1111-2222-3333-444444444444")
    monkeypatch.setenv("MICROSOFT_CLIENT_SECRET", "fiktiv-klienthemlighet")
    get_settings.cache_clear()
    provider = FakeMailProvider(messages=[])
    provider.granted_scopes = MICROSOFT_CALENDAR_SCOPES
    previous = registered_providers().get("microsoft")
    register_mail_provider("microsoft", lambda _settings: provider)  # type: ignore[arg-type,return-value]
    application = create_app()
    application.state.rate_limit_namespace = f"crm:test:{uuid.uuid4().hex}"
    try:
        async with application.router.lifespan_context(application):
            yield application, provider
    finally:
        if previous is not None:
            register_mail_provider("microsoft", previous)
        get_settings.cache_clear()


@dataclass
class Setup:
    app: FastAPI
    provider: FakeMailProvider
    db: Database
    owner: AppConnection
    app_conn: AppConnection
    org: Org
    other: Org
    client: httpx.AsyncClient
    mailbox: uuid.UUID
    source: FakeSource = field(default_factory=FakeSource)

    @property
    def settings(self) -> Settings:
        settings: Settings = self.app.state.settings
        return settings

    def url(self, path: str, org: Org | None = None) -> str:
        return f"/api/o/{(org or self.org).slug}/{path}"

    async def mailbox_for(self, user: uuid.UUID, org: Org | None = None) -> uuid.UUID:
        org = org or self.org
        mailbox = await _connect(self.app_conn, self.settings, user, org.id)
        async with in_context(self.owner, user_id=user):
            await self.owner.execute(
                "update mail_accounts set granted_scopes = %s where id = %s",
                (list(MICROSOFT_CALENDAR_SCOPES), mailbox),
            )
        async with in_context(self.owner, org_id=org.id, user_id=user):
            await self.owner.execute(
                "update mail_account_org_links set calendar_enabled = true"
                " where organization_id = %s and mail_account_id = %s",
                (org.id, mailbox),
            )
        return mailbox

    async def sync(
        self, *pages: CalendarPage | Exception, user: uuid.UUID | None = None, mailbox=None
    ) -> str:
        self.source.script = list(pages)
        return await sync_calendar(
            self.db,
            self.settings,
            self.provider,  # type: ignore[arg-type]
            self.source,
            mailbox or self.mailbox,
            user or self.org.member,
        )

    async def rows(self, query: str, params: tuple[Any, ...]) -> list[dict[str, Any]]:
        async with in_context(self.owner, org_id=self.org.id):
            cur = await self.owner.execute(query.encode(), params)
            return [dict(r) for r in await cur.fetchall()]

    async def state(self, mailbox: uuid.UUID | None = None) -> dict[str, Any]:
        async with in_context(self.owner, user_id=self.org.member):
            cur = await self.owner.execute(
                "select status, last_error, retry_after, failure_count, delta_link_enc"
                " from calendar_sync_states where mail_account_id = %s",
                (mailbox or self.mailbox,),
            )
            row = await cur.fetchone()
        assert row is not None
        return dict(row)

    async def upcoming(self, entity_type: str, entity_id: str) -> list[dict[str, Any]]:
        answer = await self.client.get(self.url(f"records/{entity_type}/{entity_id}/meetings"))
        assert answer.status_code == 200, answer.text
        found: list[dict[str, Any]] = answer.json()["meetings"]
        return found


@pytest.fixture
async def setup(
    calendar_app: tuple[FastAPI, FakeMailProvider],
    test_database: HarnessDatabase,
    app_conn: AppConnection,
    owner_conn: AppConnection,
) -> AsyncIterator[Setup]:
    app, provider = calendar_app
    db = Database(test_database.app_url, max_size=10)
    await db.open()
    org = await make_org(owner_conn, "Kalender A AB")
    other = await make_org(owner_conn, "Kalender B AB")
    client = httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://test",
        headers={**CSRF_HEADER, "Origin": app.state.settings.app_base_url},
    )
    try:
        async with client:
            await sign_in(app_conn, client, org.member)
            s = Setup(app, provider, db, owner_conn, app_conn, org, other, client, uuid.uuid4())
            s.mailbox = await s.mailbox_for(org.member)
            yield s
    finally:
        await db.close()


async def _company_with(setup: Setup, *people: str) -> str:
    async with in_context(setup.owner, org_id=setup.org.id):
        cur = await setup.owner.execute(
            "insert into companies (organization_id, name, status)"
            " values (%s, 'Kundbolaget AB', 'lead') returning id",
            (setup.org.id,),
        )
        row = await cur.fetchone()
        assert row is not None
        for found in people:
            await setup.owner.execute(
                "update people set company_id = %s where id = %s", (row["id"], found)
            )
    return str(row["id"])


async def test_a_meeting_with_a_contact_is_stored_and_the_rest_left_out(setup: Setup) -> None:
    bertil = await person(setup.owner, setup.org, "Bertil", BERTIL)
    cecilia = await person(setup.owner, setup.org, "Cecilia", CECILIA)
    company = await _company_with(setup, bertil, cecilia)

    status = await setup.sync(
        page(
            meeting("m-kund", BERTIL),
            meeting("m-privat", BERTIL, is_private=True, subject="Läkarbesök"),
            # Only colleagues at the mailbox owner's own domain: internal, never stored.
            meeting("m-intern", "kollega@example.com", organizer="chef@example.com"),
            more=True,
        ),
        page(meeting("m-okand", "okand@annan.example.net"), removed=("m-finns-inte",)),
    )
    assert status == "synced"
    assert setup.source.cursors == [None, NEXT]
    stored = await setup.rows(
        "select external_id, subject from calendar_events where organization_id = %s"
        " and deleted_at is null order by external_id",
        (setup.org.id,),
    )
    assert [r["external_id"] for r in stored] == ["m-kund", "m-okand"]
    participants = await setup.rows(
        "select p.email, p.person_id, p.is_organizer, p.response_status"
        " from calendar_event_participants p join calendar_events e on e.id = p.event_id"
        " where e.external_id = 'm-kund' and p.organization_id = %s order by p.email",
        (setup.org.id,),
    )
    assert [(p["email"], p["person_id"]) for p in participants] == [
        ("anna.saljare@saljbolaget.example.com", None),
        (BERTIL, uuid.UUID(bertil)),
    ]
    assert participants[1]["response_status"] == "accepted"
    assert (await setup.state())["status"] == "synced"

    # The contact, its company and the timeline show it; the other contact has none.
    [shown] = await setup.upcoming("person", bertil)
    assert shown["subject"] == "Genomgång av offert" and shown["is_online_meeting"]
    assert [m["id"] for m in await setup.upcoming("company", company)] == [shown["id"]]
    assert await setup.upcoming("person", cecilia) == []
    timeline = await setup.client.get(setup.url(f"timeline/person/{bertil}"))
    assert ("meeting", shown["id"]) in [(i["kind"], i["id"]) for i in timeline.json()["items"]]

    # The next run continues from the delta link; a removed meeting disappears.
    assert await setup.sync(page(removed=("m-kund",))) == "synced"
    assert setup.source.cursors[-1] == DELTA
    assert await setup.upcoming("person", bertil) == []


async def test_another_organizations_contact_is_not_found(setup: Setup) -> None:
    theirs = await person(setup.owner, setup.other, "Bertil", BERTIL)
    answer = await setup.client.get(setup.url(f"records/person/{theirs}/meetings"))
    assert answer.status_code == 404
    answer = await setup.client.get(setup.url(f"records/note/{theirs}/meetings"))
    assert answer.status_code == 404


async def test_one_meeting_synced_by_two_members_shows_once(setup: Setup) -> None:
    bertil = await person(setup.owner, setup.org, "Bertil", BERTIL)
    second = await setup.mailbox_for(setup.org.admin)
    assert await setup.sync(page(meeting("anna-kopia", BERTIL, ical_uid="ical-gemensam"))) == (
        "synced"
    )
    assert (
        await setup.sync(
            page(meeting("adam-kopia", BERTIL, ical_uid="ical-gemensam")),
            user=setup.org.admin,
            mailbox=second,
        )
        == "synced"
    )
    [shown] = await setup.upcoming("person", bertil)
    assert {m["id"] for m in shown["members"]} >= {str(setup.org.member), str(setup.org.admin)}


async def test_a_series_shows_its_next_occurrence_in_upcoming(setup: Setup) -> None:
    bertil = await person(setup.owner, setup.org, "Bertil", BERTIL)
    occurrences = [
        meeting(f"vecka-{i}", BERTIL, days=1 + 7 * i, series_master_id="serie-1") for i in range(3)
    ]
    assert await setup.sync(page(*occurrences)) == "synced"
    [shown] = await setup.upcoming("person", bertil)
    assert shown["recurring"]
    assert shown["starts_at"] == occurrences[0].starts_at.isoformat()


async def test_an_expired_delta_link_reads_the_window_again(setup: Setup) -> None:
    await person(setup.owner, setup.org, "Bertil", BERTIL)
    assert await setup.sync(page(meeting("m-1", BERTIL))) == "synced"
    status = await setup.sync(GraphError(410, "SyncStateNotFound"), page(meeting("m-1", BERTIL)))
    assert status == "synced"
    assert setup.source.cursors[-2:] == [DELTA, None]


async def test_throttling_consent_and_sign_in_end_a_run(setup: Setup) -> None:
    assert await setup.sync(GraphError(429, "TooManyRequests", retry_after=120)) == "throttled"
    state = await setup.state()
    assert state["retry_after"] is not None and state["retry_after"] > datetime.now(UTC)

    async with in_context(setup.owner, user_id=setup.org.member):
        await setup.owner.execute(
            "update calendar_sync_states set retry_after = null where mail_account_id = %s",
            (setup.mailbox,),
        )
    assert await setup.sync(GraphError(403, "ErrorAccessDenied")) == "needs_consent"
    assert (await setup.state())["status"] == "needs_consent"

    unauthorized = GraphError(401, "InvalidAuthenticationToken")
    assert await setup.sync(unauthorized, unauthorized) == "needs_reauth"
    async with in_context(setup.owner, user_id=setup.org.member):
        cur = await setup.owner.execute(
            "select status from mail_accounts where id = %s", (setup.mailbox,)
        )
        row = await cur.fetchone()
    assert row is not None and row["status"] == "needs_reauth"


async def test_without_the_calendar_scope_nothing_is_read(setup: Setup) -> None:
    async with in_context(setup.owner, user_id=setup.org.member):
        await setup.owner.execute(
            "update mail_accounts set granted_scopes = %s where id = %s",
            (list(MICROSOFT_CALENDAR_SCOPES[:-1]), setup.mailbox),
        )
    assert await setup.sync() == "needs_consent"
    assert setup.source.cursors == []


async def test_time_only_keeps_no_subjects(setup: Setup) -> None:
    bertil = await person(setup.owner, setup.org, "Bertil", BERTIL)
    assert await setup.sync(page(meeting("m-1", BERTIL))) == "synced"
    answer = await setup.client.put(setup.url("calendar/share"), json={"share": "time_only"})
    assert answer.status_code == 200, answer.text
    assert answer.json()["calendar"]["share"] == "time_only"
    [shown] = await setup.upcoming("person", bertil)
    assert shown["subject"] is None
    # A later run stores no subject either.
    assert await setup.sync(page(meeting("m-2", BERTIL, days=3))) == "synced"
    subjects = await setup.rows(
        "select subject from calendar_events where organization_id = %s", (setup.org.id,)
    )
    assert [r["subject"] for r in subjects] == [None, None]
    [changed] = await audit(setup.owner, setup.org, "calendar.share_changed")
    assert changed["metadata"]["share"] == "time_only"

    bad = await setup.client.put(setup.url("calendar/share"), json={"share": "allt"})
    assert bad.status_code == 422


async def test_disconnecting_keeps_or_removes_the_meetings(setup: Setup) -> None:
    bertil = await person(setup.owner, setup.org, "Bertil", BERTIL)
    assert await setup.sync(page(meeting("m-1", BERTIL))) == "synced"
    card = (await setup.client.get(setup.url("mail/account"))).json()
    assert card["calendar"]["consented"] and card["calendar"]["enabled"]
    assert card["calendar"]["status"] == "synced"

    answer = await setup.client.post(
        setup.url("calendar/disconnect"), json={"keep_meetings": False}
    )
    assert answer.status_code == 200, answer.text
    assert answer.json()["removed"] == 1
    assert answer.json()["calendar"]["enabled"] is False
    assert await setup.upcoming("person", bertil) == []
    [logged] = await audit(setup.owner, setup.org, "calendar.disconnected")
    assert logged["metadata"]["keep_meetings"] is False

    again = await setup.client.post(setup.url("calendar/disconnect"), json={})
    assert again.status_code == 409
    # Turned off here, the calendar is not read for this organization.
    assert await setup.sync() == "no_links"
