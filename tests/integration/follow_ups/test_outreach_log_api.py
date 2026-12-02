"""Logging outreach and replies by hand, and the follow-up story on the timeline (#88)."""

import uuid
from datetime import UTC, datetime
from typing import Any

import httpx
import pytest

from crm.core import clock
from crm.core.db import Database
from integration.conftest import AppConnection
from integration.follow_ups.test_engine import World, build_world, follow_ups
from integration.tenancy import in_context, sign_in

pytestmark = pytest.mark.integration

# Monday 30 November 2026, 09:00 in Stockholm.
MONDAY = datetime(2026, 11, 30, 8, 0, tzinfo=UTC)
LATER = datetime(2026, 11, 30, 10, 0, tzinfo=UTC)


@pytest.fixture
async def world(owner_conn: AppConnection) -> World:
    return await build_world(owner_conn)


async def slug_of(owner: AppConnection, org: uuid.UUID) -> str:
    async with in_context(owner, org_id=org):
        cur = await owner.execute("select slug from organizations where id = %s", (org,))
        row = await cur.fetchone()
    assert row is not None
    slug: str = row["slug"]
    return slug


async def as_user(app: AppConnection, client: httpx.AsyncClient, user: uuid.UUID) -> None:
    client.cookies.clear()
    await sign_in(app, client, user)


async def timeline(
    client: httpx.AsyncClient, slug: str, entity: str, record: uuid.UUID
) -> list[dict[str, Any]]:
    response = await client.get(f"/api/o/{slug}/timeline/{entity}/{record}")
    assert response.status_code == 200, response.text
    return [
        item["payload"] | {"actor": item["actor"]["user_id"] if item.get("actor") else None}
        for item in response.json()["items"]
        if item["kind"] == "follow_up"
    ]


async def test_log_a_call_then_a_reply_and_read_the_story_on_the_timeline(
    client: httpx.AsyncClient, owner_conn: AppConnection, app_conn: AppConnection, world: World
) -> None:
    slug = await slug_of(owner_conn, world.org)
    with clock.freeze(MONDAY):
        await as_user(app_conn, client, world.member)
        logged = await client.post(
            f"/api/o/{slug}/people/{world.anna}/outreach-log",
            json={"channel": "phone", "deal_id": str(world.deal), "subject": " Ringde om avtal "},
        )
    assert logged.status_code == 200, logged.text
    body = logged.json()
    assert body["follow_up"] == {
        "id": body["follow_up"]["id"],
        "kind": "no_reply",
        "attempt_number": 1,
        "due_date": "2026-12-04",
    }

    async with in_context(owner_conn, org_id=world.org):
        cur = await owner_conn.execute(
            "select type, channel, source, recipient_role, subject, user_id, deal_id,"
            " company_id, occurred_at from outreach_events where id = %s",
            (body["event_id"],),
        )
        assert await cur.fetchone() == {
            "type": "sent",
            "channel": "phone",
            "source": "manual",
            "recipient_role": "to",
            "subject": "Ringde om avtal",
            "user_id": world.member,
            "deal_id": world.deal,
            "company_id": world.company,
            "occurred_at": MONDAY,
        }

    with clock.freeze(datetime(2026, 12, 2, 9, 0, tzinfo=UTC)):
        await as_user(app_conn, client, world.member)
        # The reply came yesterday: an earlier date is stored as noon that day.
        replied = await client.post(
            f"/api/o/{slug}/people/{world.anna}/reply-log",
            json={"date": "2026-12-01", "channel": "linkedin"},
        )
        assert replied.status_code == 200, replied.text
        assert replied.json()["occurred_at"] == "2026-12-01T12:00:00+01:00"
        assert replied.json()["follow_up"] is None
        entries = await timeline(client, slug, "person", world.anna)
        on_deal = await timeline(client, slug, "deal", world.deal)
        on_company = await timeline(client, slug, "company", world.company)

    [row] = await follow_ups(owner_conn, world.org)
    assert (row["status"], row["resolution"]) == ("replied", "replied")
    story = [(e["event"], e["actor"]) for e in entries]
    assert sorted(story) == sorted(
        [
            ("closed", str(world.member)),
            ("reply_logged", str(world.member)),
            ("scheduled", str(world.member)),
            ("outreach_logged", str(world.member)),
        ]
    )
    by_event = {e["event"]: e for e in entries}
    assert by_event["outreach_logged"] | {"actor": None} == {
        "event": "outreach_logged",
        "event_id": body["event_id"],
        "channel": "phone",
        "subject": "Ringde om avtal",
        "voided": False,
        "actor": None,
    }
    assert (by_event["scheduled"]["attempt"], by_event["scheduled"]["due_date"]) == (
        1,
        "2026-12-04",
    )
    assert by_event["reply_logged"]["channel"] == "linkedin"
    assert by_event["closed"]["resolution"] == "replied"
    # The deal shows what named it (the logged call and its follow-up); the company all.
    assert sorted(e["event"] for e in on_deal) == ["closed", "outreach_logged", "scheduled"]
    assert len(on_company) == 4


async def test_logging_from_a_deal_and_what_is_refused(
    client: httpx.AsyncClient, owner_conn: AppConnection, app_conn: AppConnection, world: World
) -> None:
    slug = await slug_of(owner_conn, world.org)
    with clock.freeze(MONDAY):
        await as_user(app_conn, client, world.member)
        from_deal = await client.post(
            f"/api/o/{slug}/deals/{world.deal}/outreach-log",
            json={"channel": "email", "contact_id": str(world.bo)},
        )
        future = await client.post(
            f"/api/o/{slug}/people/{world.anna}/outreach-log",
            json={"date": "2026-12-01", "channel": "phone"},
        )
        unknown_channel = await client.post(
            f"/api/o/{slug}/people/{world.anna}/outreach-log", json={"channel": "fax"}
        )
        missing = await client.post(
            f"/api/o/{slug}/people/{uuid.uuid4()}/outreach-log", json={"channel": "phone"}
        )
        no_contact = await client.post(
            f"/api/o/{slug}/deals/{world.deal}/outreach-log", json={"channel": "phone"}
        )
    assert from_deal.status_code == 200, from_deal.text
    assert future.status_code == 422
    assert (future.json()["error"]["field"], future.json()["error"]["reason"]) == (
        "date",
        "future",
    )
    assert (unknown_channel.status_code, missing.status_code, no_contact.status_code) == (
        422,
        404,
        422,
    )
    [row] = await follow_ups(owner_conn, world.org)
    assert (row["contact_id"], row["deal_id"]) == (world.bo, world.deal)

    # A contact in the Papperskorg, and a Läsare, cannot log.
    async with in_context(owner_conn, org_id=world.org):
        await owner_conn.execute(
            "update people set deleted_at = now() where id = %s", (world.cilla,)
        )
    with clock.freeze(MONDAY):
        deleted = await client.post(
            f"/api/o/{slug}/people/{world.cilla}/outreach-log", json={"channel": "phone"}
        )
    assert deleted.status_code == 404
    async with in_context(owner_conn, org_id=world.org):
        await owner_conn.execute(
            "update memberships set role = 'read_only' where organization_id = %s and user_id = %s",
            (world.org, world.member),
        )
    await as_user(app_conn, client, world.member)
    reader = await client.post(
        f"/api/o/{slug}/people/{world.anna}/outreach-log", json={"channel": "phone"}
    )
    assert reader.status_code == 403


async def test_another_organizations_records_are_not_found_and_nothing_is_written(
    client: httpx.AsyncClient, owner_conn: AppConnection, app_conn: AppConnection, world: World
) -> None:
    other = await build_world(owner_conn, "En annan organisation AB")
    slug = await slug_of(owner_conn, world.org)
    await as_user(app_conn, client, world.member)
    for path, body in (
        (f"people/{other.anna}/outreach-log", {"channel": "phone"}),
        (f"people/{other.anna}/reply-log", {"channel": "phone"}),
        (f"people/{world.anna}/outreach-log", {"channel": "phone", "deal_id": str(other.deal)}),
        (f"deals/{other.deal}/outreach-log", {"channel": "phone", "contact_id": str(other.anna)}),
        (f"deals/{world.deal}/outreach-log", {"channel": "phone", "contact_id": str(other.anna)}),
        (f"deals/{other.deal}/outreach-log", {"channel": "phone", "contact_id": str(world.anna)}),
    ):
        response = await client.post(f"/api/o/{slug}/{path}", json=body)
        assert response.status_code == 404, (path, response.text)
    for org in (world.org, other.org):
        async with in_context(owner_conn, org_id=org):
            cur = await owner_conn.execute(
                "select count(*) as n from outreach_events where organization_id = %s", (org,)
            )
            assert await cur.fetchone() == {"n": 0}

    # The timeline of a record shows only its own organization's entries.
    other_slug = await slug_of(owner_conn, other.org)
    await as_user(app_conn, client, other.member)
    assert (
        await client.post(
            f"/api/o/{other_slug}/people/{other.anna}/outreach-log", json={"channel": "phone"}
        )
    ).status_code == 200
    await as_user(app_conn, client, world.member)
    assert await timeline(client, slug, "person", world.anna) == []
    assert (await client.get(f"/api/o/{slug}/timeline/person/{other.anna}")).status_code == 404


async def test_signals_final_review_and_voided_entries_on_the_timeline(
    client: httpx.AsyncClient,
    owner_conn: AppConnection,
    app_conn: AppConnection,
    test_database: Any,
    world: World,
) -> None:
    from crm.follow_ups import engine
    from crm.tenant.tx import system_tx

    slug = await slug_of(owner_conn, world.org)
    async with in_context(owner_conn, org_id=world.org):
        await owner_conn.execute(
            "insert into org_follow_up_settings (id, organization_id, max_attempts)"
            " values (%s, %s, 1) on conflict (organization_id) do update set max_attempts = 1",
            (world.org, world.org),
        )
    db = Database(test_database.app_url)
    await db.open()
    try:
        async with system_tx(db, world.org) as conn:
            first = await engine.record_outreach_sent(
                conn, world.org, contact_id=world.cilla, occurred_at=MONDAY,
                actor_user_id=world.member, channel="phone",
            )  # fmt: skip
        async with in_context(owner_conn, org_id=world.org):
            cur = await owner_conn.execute(
                "insert into outreach_events (organization_id, contact_id, type, occurred_at,"
                " source) values (%s, %s, 'auto_reply', %s, 'graph') returning id",
                (world.org, world.cilla, MONDAY.replace(hour=9)),
            )
            signal = await cur.fetchone()
        assert signal is not None
        async with system_tx(db, world.org) as conn:
            await engine.apply_outreach_event(conn, world.org, signal["id"])
            await engine.record_outreach_sent(
                conn, world.org, contact_id=world.cilla, occurred_at=LATER,
                actor_user_id=world.member, channel="linkedin",
            )  # fmt: skip
            await engine.void_outreach_event(conn, world.org, first, world.admin, "Fel kontakt")
    finally:
        await db.close()

    await as_user(app_conn, client, world.member)
    entries = await timeline(client, slug, "person", world.cilla)
    events = sorted(e["event"] for e in entries)
    # The first follow-up was closed by the second send (no entry of its own); the second
    # send used up the attempts.
    assert events == [
        "auto_reply",
        "final_review",
        "outreach_logged",
        "outreach_logged",
        "scheduled",
        "voided",
    ]
    final = next(e for e in entries if e["event"] == "final_review")
    assert final["attempts"] == 1
    voided = next(e for e in entries if e["event"] == "voided")
    assert (voided["reason"], voided["voided_type"], voided["actor"]) == (
        "Fel kontakt",
        "sent",
        str(world.admin),
    )
    struck = [e["voided"] for e in entries if e["event"] == "outreach_logged"]
    assert sorted(struck) == [False, True]


async def test_only_the_member_who_logged_it_or_an_admin_may_void(
    client: httpx.AsyncClient, owner_conn: AppConnection, app_conn: AppConnection, world: World
) -> None:
    slug = await slug_of(owner_conn, world.org)
    await as_user(app_conn, client, world.member)
    events = []
    for contact in (world.anna, world.cilla):
        logged = await client.post(
            f"/api/o/{slug}/people/{contact}/outreach-log", json={"channel": "phone"}
        )
        events.append(logged.json()["event_id"])
    # Logging an outreach moves the contact from Ej kontaktad to Kontaktad, like a
    # detected send.
    async with in_context(owner_conn, org_id=world.org):
        cur = await owner_conn.execute(
            "select outreach_status, last_contacted_at is not null as contacted from people"
            " where id = %s",
            (world.anna,),
        )
        assert await cur.fetchone() == {"outreach_status": "contacted", "contacted": True}

    await as_user(app_conn, client, world.other_member)
    refused = await client.post(
        f"/api/o/{slug}/outreach-events/{events[0]}/void", json={"reason": "inte min"}
    )
    assert refused.status_code == 403
    assert [r["status"] for r in await follow_ups(owner_conn, world.org)] == ["open", "open"]

    await as_user(app_conn, client, world.admin)
    by_admin = await client.post(
        f"/api/o/{slug}/outreach-events/{events[0]}/void", json={"reason": "Fel kontakt"}
    )
    await as_user(app_conn, client, world.member)
    by_creator = await client.post(
        f"/api/o/{slug}/outreach-events/{events[1]}/void", json={"reason": "Fel dag"}
    )
    assert (by_admin.status_code, by_creator.status_code) == (200, 200)
    assert {r["resolution"] for r in await follow_ups(owner_conn, world.org)} == {
        "cancelled_by_user"
    }
