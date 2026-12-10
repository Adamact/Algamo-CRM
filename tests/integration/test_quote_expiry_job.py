"""The daily offert expiry job (#121): sent quotes past "Giltig till" expire as the system,
and a sent quote gets one "Följ upp idag" item on its reminder date (working days of the
organization's calendar), which goes away when the quote no longer awaits an answer.
Fictional people and addresses only."""

import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any

import httpx
import pytest

from crm.core import clock
from crm.worker.jobs.quote_expiry import quote_expiry
from integration.conftest import AppConnection
from integration.kunder.test_quote_workflow import person, status
from integration.kunder.test_quotes import (  # noqa: F401 - `world` is a fixture
    World,
    deal,
    err,
    events,
    new_quote,
    ok,
    url,
    world,
)
from integration.tenancy import in_context
from integration.test_members import Org, as_user

pytestmark = pytest.mark.integration

VALID_UNTIL = date(2027, 12, 28)  # a Tuesday


def morning(day: date) -> datetime:
    """06:00 in Stockholm (winter time) on `day`, when the cron runs."""
    return datetime(day.year, day.month, day.day, 5, 0, tzinfo=UTC)


@dataclass
class Member:
    """A signed-in member; `on(day)` signs in again at that (frozen) time, since a session
    started weeks earlier would have timed out."""

    client: httpx.AsyncClient
    conn: AppConnection
    user: uuid.UUID

    @asynccontextmanager
    async def on(self, at: datetime) -> AsyncIterator[httpx.AsyncClient]:
        with clock.freeze(at):
            await as_user(self.conn, self.client, self.user)
            yield self.client


async def run(w: World, org: Org, day: date) -> dict[str, int]:
    with clock.freeze(morning(day)):
        return await quote_expiry({"db": w.db}, org_id=str(org.id))


async def sent_quote(
    member: Member,
    org: Org,
    *,
    valid_until: date | None = VALID_UNTIL,
    contact: str | None = None,
) -> dict[str, Any]:
    """A quote sent on 1 December 2027."""
    async with member.on(datetime(2027, 12, 1, 9, 0, tzinfo=UTC)) as client:
        current = await deal(client, org)
        values: dict[str, Any] = {"valid_until": valid_until.isoformat() if valid_until else None}
        if contact:
            values["contact_person_id"] = contact
        quote = await new_quote(client, org, current["id"], **values)
        return (await ok(await status(client, org, quote, "send")))["quote"]


async def reminders(owner: AppConnection, org: Org, quote_id: str) -> list[dict[str, Any]]:
    async with in_context(owner, org_id=org.id):
        cur = await owner.execute(
            "select * from follow_ups where organization_id = %s and quote_id = %s"
            " order by created_at, id",
            (org.id, quote_id),
        )
        return [dict(r) for r in await cur.fetchall()]


async def queue_rows(member: Member, org: Org, day: date) -> dict[str, dict[str, Any]]:
    """The queue's rows by quote id, as everybody's queue shows them on `day`."""
    async with member.on(morning(day)) as client:
        body = await ok(await client.get(url(org, "follow-ups/queue?owner=all")))
    return {
        row["quote"]["id"]: {**row, "section": section["key"]}
        for section in body["sections"]
        for row in section["rows"]
        if row.get("quote")
    }


async def test_the_reminder_skips_christmas_and_comes_once(
    client: httpx.AsyncClient,
    app_conn: AppConnection,
    owner_conn: AppConnection,
    world: World,  # noqa: F811
) -> None:
    me = Member(client, app_conn, world.a.member)
    contact = await person(owner_conn, world.a, "Åsa", "asa.paminnelse@example.com")
    quote = await sent_quote(me, world.a, contact=contact)

    # N = 3 (the default): not before Wednesday 22 Dec (24-26 Dec and the weekend skipped).
    assert await run(world, world.a, date(2027, 12, 21)) == {"expired": 0, "reminders": 0}
    assert await reminders(owner_conn, world.a, quote["id"]) == []
    assert await run(world, world.a, date(2027, 12, 22)) == {"expired": 0, "reminders": 1}
    assert await run(world, world.a, date(2027, 12, 22)) == {"expired": 0, "reminders": 0}
    assert await run(world, world.a, date(2027, 12, 23)) == {"expired": 0, "reminders": 0}
    [item] = await reminders(owner_conn, world.a, quote["id"])
    assert (item["kind"], item["status"], item["due_date"]) == (
        "quote_expiry",
        "open",
        date(2027, 12, 22),
    )
    assert item["quote_valid_until"] == VALID_UNTIL
    assert str(item["contact_id"]) == contact and item["owner_user_id"] == world.a.member
    # Created by the system (history), never sent: the item prepares work for a person.
    created = [
        e for e in await events(owner_conn, world.a, str(item["id"])) if e["action"] == "created"
    ]
    assert created[0]["actor_type"] == "system"

    rows = await queue_rows(me, world.a, date(2027, 12, 22))
    row = rows[quote["id"]]
    assert row["section"] == "today"
    assert row["quote"]["quote_number"] == quote["quote_number"]
    assert row["quote"]["valid_until"] == "2027-12-28"
    assert row["contact"]["id"] == contact
    assert row["draft"] == {"available": True, "reason": None}

    # "Öppna utkast" prepares "Påminnelse om offert" for the Kontaktperson; nothing is sent.
    async with me.on(morning(date(2027, 12, 22))):
        answer = await ok(
            await client.post(url(world.a, f"follow-ups/{item['id']}/draft"), json={})
        )
    assert (
        answer["clipboard"]["subject_line"] == f"Ämne: Påminnelse: offert {quote['quote_number']}"
    )
    assert "28 december 2027" in answer["clipboard"]["body"]
    assert answer["clipboard"]["recipients"] == "asa.paminnelse@example.com"


async def test_expired_quotes_are_marked_by_the_system_once(
    client: httpx.AsyncClient,
    app_conn: AppConnection,
    owner_conn: AppConnection,
    world: World,  # noqa: F811
) -> None:
    me = Member(client, app_conn, world.a.member)
    quote = await sent_quote(me, world.a, valid_until=date(2027, 12, 10))
    forever = await sent_quote(me, world.a, valid_until=None)
    # The last valid day is still valid.
    assert (await run(world, world.a, date(2027, 12, 10)))["expired"] == 0
    assert await run(world, world.a, date(2027, 12, 11)) == {"expired": 1, "reminders": 0}
    history = await events(owner_conn, world.a, quote["id"])
    before = len(history)
    change = [e for e in history if e["field"] == "status"][-1]
    assert (change["old_value"], change["new_value"]) == ("sent", "expired")
    assert (change["actor_type"], change["actor_user_id"]) == ("system", None)
    # A second run the same day changes nothing.
    assert await run(world, world.a, date(2027, 12, 11)) == {"expired": 0, "reminders": 0}
    assert len(await events(owner_conn, world.a, quote["id"])) == before
    await as_user(app_conn, client, world.a.member)
    expired = (await ok(await client.get(url(world.a, f"quotes/{quote['id']}"))))["quote"]
    assert expired["status"] == "expired"
    assert expired["allowed_actions"] == ["send", "new_version"]
    # Without a "Giltig till" a quote never expires and gets no reminder.
    assert (await ok(await client.get(url(world.a, f"quotes/{forever['id']}"))))["quote"][
        "status"
    ] == "sent"
    assert await reminders(owner_conn, world.a, forever["id"]) == []
    async with in_context(owner_conn, org_id=world.a.id):
        cur = await owner_conn.execute(
            "select actor_type, actor_user_id, metadata from audit_log where organization_id = %s"
            " and action = 'quote.status_changed' and target_id = %s"
            " and metadata ->> 'action' = 'expire'",
            (world.a.id, quote["id"]),
        )
        rows = [dict(r) for r in await cur.fetchall()]
    assert rows == [
        {
            "actor_type": "system",
            "actor_user_id": None,
            "metadata": {"action": "expire", "from": "sent", "to": "expired"},
        }
    ]
    # The Affär timeline shows the change, by the system.
    on_deal = await ok(await client.get(url(world.a, f"timeline/deal/{quote['deal_id']}")))
    [item] = [
        i
        for i in on_deal["items"]
        if i["kind"] == "child"
        and i["payload"]["message_key"] == "kunder.child.quoteStatus.expired"
    ]
    assert item["actor"]["type"] == "system"


async def test_the_reminder_goes_when_the_quote_no_longer_awaits_an_answer(
    client: httpx.AsyncClient,
    app_conn: AppConnection,
    owner_conn: AppConnection,
    world: World,  # noqa: F811
) -> None:
    me = Member(client, app_conn, world.a.member)
    accept, withdraw, done, later, expire = [await sent_quote(me, world.a) for _ in range(5)]
    assert (await run(world, world.a, date(2027, 12, 22)))["reminders"] == 5
    day = morning(date(2027, 12, 22))

    async with me.on(day):
        current = (await ok(await client.get(url(world.a, f"quotes/{accept['id']}"))))["quote"]
        await ok(await status(client, world.a, current, "accept"))
        current = (await ok(await client.get(url(world.a, f"quotes/{withdraw['id']}"))))["quote"]
        await ok(await status(client, world.a, current, "withdraw"))
        # "Klar" on the item itself.
        [item] = await reminders(owner_conn, world.a, done["id"])
        await ok(
            await client.post(
                url(world.a, f"follow-ups/{item['id']}/complete"),
                json={"expected_updated_at": item["updated_at"].isoformat()},
            )
        )
        # A later "Giltig till".
        current = (await ok(await client.get(url(world.a, f"quotes/{later['id']}"))))["quote"]
        await ok(
            await client.patch(
                url(world.a, f"quotes/{later['id']}"),
                json={
                    "values": {"valid_until": "2028-01-20"},
                    "expected_updated_at": current["updated_at"],
                },
            )
        )
    for quote, resolution in ((accept, "quote_closed"), (withdraw, "quote_closed")):
        [item] = await reminders(owner_conn, world.a, quote["id"])
        assert (item["status"], item["resolution"]) == ("cancelled", resolution)
    [item] = await reminders(owner_conn, world.a, done["id"])
    assert (item["status"], item["resolution"]) == ("done", "manual_done")
    [item] = await reminders(owner_conn, world.a, later["id"])
    assert (item["status"], item["resolution"]) == ("cancelled", "quote_closed")

    # The next days: "Klar" is not undone, and the later date is not due yet.
    assert (await run(world, world.a, date(2027, 12, 23)))["reminders"] == 0
    rows = await queue_rows(me, world.a, date(2027, 12, 23))
    assert set(rows) == {expire["id"]}

    # Expired, then re-sent with a later date: the old item goes, a new one comes on the
    # new reminder date.
    # The quote marked "Klar" (still sent) and this one expire; the later one does not.
    assert (await run(world, world.a, date(2027, 12, 29)))["expired"] == 2
    [item] = await reminders(owner_conn, world.a, expire["id"])
    assert (item["status"], item["resolution"]) == ("cancelled", "quote_closed")
    async with me.on(morning(date(2027, 12, 29))):
        current = (await ok(await client.get(url(world.a, f"quotes/{expire['id']}"))))["quote"]
        await ok(await status(client, world.a, current, "send", valid_until="2028-02-15"))
    # Tuesday 15 Feb 2028: Monday 14, Friday 11 and Thursday 10 Feb.
    assert (await run(world, world.a, date(2028, 2, 9)))["reminders"] == 0
    assert (await run(world, world.a, date(2028, 2, 10)))["reminders"] == 1
    items = await reminders(owner_conn, world.a, expire["id"])
    assert [(i["quote_valid_until"], i["status"]) for i in items] == [
        (VALID_UNTIL, "cancelled"),
        (date(2028, 2, 15), "open"),
    ]


async def test_without_or_with_a_removed_kontaktperson(
    client: httpx.AsyncClient,
    app_conn: AppConnection,
    owner_conn: AppConnection,
    world: World,  # noqa: F811
) -> None:
    me = Member(client, app_conn, world.a.member)
    without = await sent_quote(me, world.a)
    contact = await person(owner_conn, world.a, "Bo", "bo.borttagen@example.com")
    removed = await sent_quote(me, world.a, contact=contact)
    async with in_context(owner_conn, org_id=world.a.id):
        await owner_conn.execute("update people set deleted_at = now() where id = %s", (contact,))
    assert (await run(world, world.a, date(2027, 12, 22)))["reminders"] == 2
    rows = await queue_rows(me, world.a, date(2027, 12, 22))
    # No Kontaktperson: the item is there, with "Välj mottagare" instead of a To.
    assert rows[without["id"]]["contact"] is None
    assert rows[without["id"]]["draft"] == {"available": False, "reason": "choose_recipient"}
    # A removed one: "Kontaktpersonen är borttagen", no draft.
    assert rows[removed["id"]]["contact"] is None
    assert rows[removed["id"]]["quote"]["contact_deleted"] is True
    assert rows[removed["id"]]["draft"] == {"available": False, "reason": "contact_deleted"}
    for quote, code in ((without, "choose_recipient"), (removed, "contact_deleted")):
        [item] = await reminders(owner_conn, world.a, quote["id"])
        async with me.on(morning(date(2027, 12, 22))):
            response = await client.post(url(world.a, f"follow-ups/{item['id']}/draft"), json={})
        assert (response.status_code, err(response)["code"]) == (422, code)


async def test_each_organization_uses_its_own_setting(
    client: httpx.AsyncClient,
    app_conn: AppConnection,
    owner_conn: AppConnection,
    world: World,  # noqa: F811
) -> None:
    admin = Member(client, app_conn, world.b.admin)
    await as_user(app_conn, client, world.b.admin)
    await ok(
        await client.patch(
            url(world.b, "settings/sections/quotes"), json={"expiry_reminder_working_days": 0}
        )
    )
    in_b = await sent_quote(admin, world.b)
    me = Member(client, app_conn, world.a.member)
    in_a = await sent_quote(me, world.a)
    # A keeps the default 3; B's 0 means the last valid day.
    assert (await run(world, world.a, date(2027, 12, 22)))["reminders"] == 1
    assert (await run(world, world.b, date(2027, 12, 22)))["reminders"] == 0
    assert (await run(world, world.b, date(2027, 12, 28)))["reminders"] == 1
    assert len(await reminders(owner_conn, world.a, in_a["id"])) == 1
    assert len(await reminders(owner_conn, world.b, in_b["id"])) == 1
    # Each organization's queue holds only its own.
    assert set(await queue_rows(me, world.a, date(2027, 12, 28))) == {in_a["id"]}
