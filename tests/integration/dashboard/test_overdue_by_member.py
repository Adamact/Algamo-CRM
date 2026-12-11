"""Översikt (#97): Försenade uppföljningar per användare and the "Att följa upp idag" tile
agree with the "Följ upp idag" queue (#90) filtered per member; ages are working days;
inactive members are flagged; another organization never shows up."""

import uuid
from datetime import UTC, date, datetime
from typing import Any

import httpx
import pytest

from crm.core import clock
from integration.conftest import AppConnection
from integration.tenancy import add_member, create_user, in_context, sign_in
from integration.test_members import Org, make_org

pytestmark = pytest.mark.integration

# Thursday 3 December 2026, 09:00 in Stockholm.
THURSDAY = datetime(2026, 12, 3, 8, 0, tzinfo=UTC)
TODAY = date(2026, 12, 3)


async def person(
    owner: AppConnection, org: uuid.UUID, first: str, deleted: bool = False
) -> uuid.UUID:
    async with in_context(owner, org_id=org):
        cur = await owner.execute(
            "insert into people (organization_id, first_name, last_name, outreach_status,"
            " deleted_at) values (%s, %s, 'Öberg', 'contacted', case when %s then now() end)"
            " returning id",
            (org, first, deleted),
        )
        row = await cur.fetchone()
    assert row is not None
    found: uuid.UUID = row["id"]
    return found


async def follow_up(
    owner: AppConnection, org: uuid.UUID, contact: uuid.UUID, user: uuid.UUID, due: date
) -> None:
    async with in_context(owner, org_id=org):
        await owner.execute(
            "insert into follow_ups (organization_id, contact_id, owner_user_id, kind, due_date,"
            " original_due_date) values (%s, %s, %s, 'manual', %s, %s)",
            (org, contact, user, due, due),
        )


async def task(
    owner: AppConnection,
    org: uuid.UUID,
    user: uuid.UUID | None,
    due: date | None,
    *,
    done: bool = False,
    deleted: bool = False,
) -> None:
    async with in_context(owner, org_id=org):
        await owner.execute(
            "insert into tasks (organization_id, title, assignee_user_id, due_date, status,"
            " completed_at, deleted_at) values (%s, 'Ring Åsa', %s, %s,"
            " case when %s then 'done' else 'todo' end, case when %s then now() end,"
            " case when %s then now() end)",
            (org, user, due, done, done, deleted),
        )


async def name_user(owner: AppConnection, user: uuid.UUID, name: str) -> None:
    await owner.execute("update users set display_name = %s where id = %s", (name, user))


async def build(owner: AppConnection, name: str) -> tuple[Org, uuid.UUID]:
    """Follow-ups and tasks for the member, the admin, the Läsare and a deactivated member."""
    org = await make_org(owner, name)
    gone = await create_user(owner)
    await add_member(owner, org.id, gone, role="member", status="deactivated")
    for user, display in (
        (org.owner, "Åsa Öhman"),
        (org.admin, "Björn Sjöström"),
        (org.member, "Märta Ekström"),
        (org.reader, "Måns Lövgren"),
        (gone, "Sara Nordström"),
    ):
        await name_user(owner, user, display)
    anna = await person(owner, org.id, "Anna")
    removed = await person(owner, org.id, "Bo", deleted=True)
    # Märta: three overdue (the oldest before a weekend), one today, one upcoming.
    for due in (date(2026, 11, 27), date(2026, 12, 1), date(2026, 12, 2)):
        await follow_up(owner, org.id, anna, org.member, due)
    await follow_up(owner, org.id, anna, org.member, TODAY)
    await follow_up(owner, org.id, anna, org.member, date(2026, 12, 7))
    # A contact in the Papperskorg: not in the queue, not here.
    await follow_up(owner, org.id, removed, org.member, date(2026, 11, 2))
    # Björn: one overdue, two overdue tasks.
    await follow_up(owner, org.id, anna, org.admin, date(2026, 12, 2))
    await task(owner, org.id, org.admin, date(2026, 11, 30))
    await task(owner, org.id, org.admin, date(2026, 12, 2))
    # Tasks that do not count: due today, done, deleted, no assignee, no date.
    await task(owner, org.id, org.admin, TODAY)
    await task(owner, org.id, org.admin, date(2026, 11, 20), done=True)
    await task(owner, org.id, org.admin, date(2026, 11, 20), deleted=True)
    await task(owner, org.id, None, date(2026, 11, 20))
    await task(owner, org.id, org.admin, None)
    # Sara left with two overdue follow-ups; Måns (Läsare) has one only for today.
    await follow_up(owner, org.id, anna, gone, date(2026, 11, 30))
    await follow_up(owner, org.id, anna, gone, date(2026, 12, 1))
    await follow_up(owner, org.id, anna, org.reader, TODAY)
    # Åsa: nothing overdue, nothing today: no row.
    await follow_up(owner, org.id, anna, org.owner, date(2026, 12, 10))
    return org, gone


async def get(client: httpx.AsyncClient, path: str, **params: str) -> dict[str, Any]:
    response = await client.get(path, params=params)
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


def section(queue: dict[str, Any], key: str) -> dict[str, Any]:
    found: dict[str, Any] = next(s for s in queue["sections"] if s["key"] == key)
    return found


async def test_rows_match_the_queue_filtered_per_member(
    client: httpx.AsyncClient, owner_conn: AppConnection, app_conn: AppConnection
) -> None:
    org, gone = await build(owner_conn, "Uppföljning per person AB")
    with clock.freeze(THURSDAY):
        await sign_in(app_conn, client, org.member)
        base = f"/api/o/{org.slug}"
        body = await get(client, f"{base}/dashboard/overdue-by-member")
        assert body["today"] == "2026-12-03"
        rows = body["members"]
        assert [
            (r["name"], r["overdue"], r["today"], r["overdue_tasks"], r["active"]) for r in rows
        ] == [
            ("Märta Ekström", 3, 1, 0, True),
            ("Sara Nordström", 2, 0, 0, False),
            ("Björn Sjöström", 1, 0, 2, True),
            ("Måns Lövgren", 0, 1, 0, False),
        ]
        assert rows[0]["initials"] == "ME"
        for row in rows:
            queue = await get(
                client, f"{base}/follow-ups/queue", owner=row["user_id"], section="overdue"
            )
            overdue = section(queue, "overdue")
            assert row["overdue"] == overdue["count"], row["name"]
            assert row["today"] == section(queue, "today")["count"], row["name"]
            ages = [r["overdue_working_days"] for r in overdue["rows"]]
            assert row["oldest_working_days"] == (max(ages) if ages else None), row["name"]
        # Friday 27 November to Thursday 3 December: four working days, not six.
        assert rows[0]["oldest_working_days"] == 4
        assert rows[3]["oldest_working_days"] is None

        # Ansvarig narrows the table to one member.
        mine = await get(client, f"{base}/dashboard/overdue-by-member", owner="me")
        assert [r["user_id"] for r in mine["members"]] == [str(org.member)]
        sara = await get(client, f"{base}/dashboard/overdue-by-member", owner=str(gone))
        assert [r["name"] for r in sara["members"]] == ["Sara Nordström"]
        owner_only = await get(client, f"{base}/dashboard/overdue-by-member", owner=str(org.owner))
        assert owner_only["members"] == []


async def test_att_folja_upp_idag_matches_the_queue(
    client: httpx.AsyncClient, owner_conn: AppConnection, app_conn: AppConnection
) -> None:
    org, gone = await build(owner_conn, "Följ upp idag AB")
    with clock.freeze(THURSDAY):
        await sign_in(app_conn, client, org.member)
        base = f"/api/o/{org.slug}"
        for owner in ("me", "all", str(org.admin), str(gone)):
            kpis = await get(client, f"{base}/dashboard/kpis", owner=owner)
            queue = await get(client, f"{base}/follow-ups/queue", owner=owner)
            assert kpis["follow_ups_overdue"] == section(queue, "overdue")["count"], owner
            assert kpis["follow_ups_today"] == section(queue, "today")["count"], owner
        mine = await get(client, f"{base}/dashboard/kpis", owner="me")
        assert (mine["follow_ups_overdue"], mine["follow_ups_today"]) == (3, 1)
        # "Alla" leaves Sara's (no longer an owner) and Måns's (Läsare) out, as the queue
        # shows them under "Utan aktiv ansvarig".
        everybody = await get(client, f"{base}/dashboard/kpis")
        assert (everybody["follow_ups_overdue"], everybody["follow_ups_today"]) == (4, 1)


async def test_kontakta_inte_is_left_out_as_in_the_queue(
    client: httpx.AsyncClient, owner_conn: AppConnection, app_conn: AppConnection
) -> None:
    """A person who objected (#112) is not in "Följ upp idag", so not in its tile either."""
    org, _ = await build(owner_conn, "Kontakta inte AB")
    objected = await person(owner_conn, org.id, "Ebba")
    async with in_context(owner_conn, org_id=org.id):
        await owner_conn.execute(
            "update people set do_not_contact = true where id = %s", (objected,)
        )
    await follow_up(owner_conn, org.id, objected, org.member, date(2026, 12, 1))
    await follow_up(owner_conn, org.id, objected, org.member, date(2026, 12, 3))
    with clock.freeze(THURSDAY):
        await sign_in(app_conn, client, org.member)
        base = f"/api/o/{org.slug}"
        kpis = await get(client, f"{base}/dashboard/kpis", owner="me")
        queue = await get(client, f"{base}/follow-ups/queue", owner="me")
        assert kpis["follow_ups_overdue"] == section(queue, "overdue")["count"] == 3
        assert kpis["follow_ups_today"] == section(queue, "today")["count"] == 1


async def test_another_organization_never_shows_up(
    client: httpx.AsyncClient, owner_conn: AppConnection, app_conn: AppConnection
) -> None:
    a, _ = await build(owner_conn, "Ängsbacka AB")
    b, _ = await build(owner_conn, "Ängsbacka AB")
    # B's members, with B's names, get far more overdue follow-ups than anybody in A.
    contact = await person(owner_conn, b.id, "Åsa")
    for day in range(1, 30):
        await follow_up(owner_conn, b.id, contact, b.member, date(2026, 11, day))
    with clock.freeze(THURSDAY):
        await sign_in(app_conn, client, a.admin)
        body = await get(client, f"/api/o/{a.slug}/dashboard/overdue-by-member")
        a_users = {str(a.owner), str(a.admin), str(a.member), str(a.reader)}
        b_users = {str(b.owner), str(b.admin), str(b.member), str(b.reader)}
        ids = {row["user_id"] for row in body["members"]}
        assert ids and not ids & b_users
        assert ids - a_users == {next(iter(ids - a_users))}  # only Sara, A's former member
        assert body["members"][0]["overdue"] == 3
        foreign = await get(
            client, f"/api/o/{a.slug}/dashboard/overdue-by-member", owner=str(b.member)
        )
        assert foreign["members"] == []
        kpis = await get(client, f"/api/o/{a.slug}/dashboard/kpis", owner=str(b.member))
        assert (kpis["follow_ups_overdue"], kpis["follow_ups_today"]) == (0, 0)
