"""Membership end dates (#32): "Åtkomst till och med" and the hourly expiry job."""

import uuid
from collections.abc import AsyncIterator
from datetime import UTC, date, datetime
from typing import Any

import httpx
import pytest

from crm.core import clock
from crm.core.db import Database
from crm.tenant.hooks import (
    MembershipDeactivated,
    on_membership_deactivated,
    remove_membership_deactivated_hook,
)
from crm.worker.jobs.membership_expiry import membership_expiry, membership_expiry_sweep

from .conftest import AppConnection, HarnessDatabase
from .tenancy import add_member, create_user, in_context
from .test_members import Org, as_user, make_org, membership_id

pytestmark = pytest.mark.integration

LAST_DAY = date(2026, 12, 10)
# Europe/Stockholm is UTC+1 in December: the 10th ends at 23:00 UTC.
STILL_THE_10TH = datetime(2026, 12, 10, 22, 30, tzinfo=UTC)
THE_11TH = datetime(2026, 12, 10, 23, 30, tzinfo=UTC)


@pytest.fixture
async def org(owner_conn: AppConnection) -> Org:
    return await make_org(owner_conn, "Slutdatum AB")


@pytest.fixture
async def db(test_database: HarnessDatabase) -> AsyncIterator[Database]:
    database = Database(test_database.app_url)
    await database.open()
    try:
        yield database
    finally:
        await database.close()


async def set_until(owner: AppConnection, org_id: uuid.UUID, user: uuid.UUID, day: date) -> None:
    async with in_context(owner, org_id=org_id):
        await owner.execute(
            "update memberships set access_until = %s where organization_id = %s and user_id = %s",
            (day, org_id, user),
        )


async def state(owner: AppConnection, org_id: uuid.UUID, user: uuid.UUID) -> dict[str, Any]:
    async with in_context(owner, org_id=org_id):
        cur = await owner.execute(
            "select status, previous_role, deactivated_by_user_id, access_until"
            " from memberships where organization_id = %s and user_id = %s",
            (org_id, user),
        )
        row = await cur.fetchone()
    assert row is not None
    return row


async def test_the_job_deactivates_once_the_local_date_has_passed_and_only_once(
    owner_conn: AppConnection, db: Database, org: Org
) -> None:
    await set_until(owner_conn, org.id, org.member, LAST_DAY)
    seen: list[MembershipDeactivated] = []

    async def hook(conn: Any, event: MembershipDeactivated) -> None:
        seen.append(event)

    on_membership_deactivated(hook)
    try:
        with clock.freeze(STILL_THE_10TH):
            before = await membership_expiry({"db": db}, org_id=str(org.id))
        assert before == {"deactivated": 0, "last_owner_kept": 0}
        assert (await state(owner_conn, org.id, org.member))["status"] == "active"

        with clock.freeze(THE_11TH):
            first = await membership_expiry({"db": db}, org_id=str(org.id))
            second = await membership_expiry({"db": db}, org_id=str(org.id))
    finally:
        remove_membership_deactivated_hook(hook)

    assert first == {"deactivated": 1, "last_owner_kept": 0}
    assert second == {"deactivated": 0, "last_owner_kept": 0}
    assert await state(owner_conn, org.id, org.member) == {
        "status": "deactivated",
        "previous_role": "member",
        "deactivated_by_user_id": None,
        "access_until": LAST_DAY,
    }
    # The same hooks as a manual deactivation, once, with the system as the actor.
    [event] = seen
    assert (event.organization_id, event.actor_user_id, event.reason) == (
        org.id,
        None,
        "access_until",
    )
    assert event.membership["user_id"] == org.member

    target = await membership_id(owner_conn, org.id, org.member)
    async with in_context(owner_conn, org_id=org.id):
        cur = await owner_conn.execute(
            "select actor_type, actor_user_id, metadata from audit_log"
            " where organization_id = %s and action = 'member.deactivated' and target_id = %s",
            (org.id, target),
        )
        audit = await cur.fetchall()
        cur = await owner_conn.execute(
            "select actor_type, old_value, new_value from record_events"
            " where organization_id = %s and entity_id = %s and field = 'status'",
            (org.id, target),
        )
        history = await cur.fetchall()
    assert audit == [
        {"actor_type": "system", "actor_user_id": None, "metadata": {"reason": "access_until"}}
    ]
    assert history == [{"actor_type": "system", "old_value": "active", "new_value": "deactivated"}]


async def test_the_last_owner_is_never_deactivated(
    owner_conn: AppConnection, db: Database, org: Org
) -> None:
    second_owner = await create_user(owner_conn)
    await add_member(owner_conn, org.id, second_owner, role="owner")
    await set_until(owner_conn, org.id, org.owner, date(2026, 12, 1))
    await set_until(owner_conn, org.id, second_owner, date(2026, 12, 5))

    with clock.freeze(THE_11TH):
        result = await membership_expiry({"db": db}, org_id=str(org.id))
        again = await membership_expiry({"db": db}, org_id=str(org.id))

    # The owner whose date passed first goes; the other is the last one and stays.
    assert result == {"deactivated": 1, "last_owner_kept": 1}
    assert again == {"deactivated": 0, "last_owner_kept": 1}
    assert (await state(owner_conn, org.id, org.owner))["status"] == "deactivated"
    assert (await state(owner_conn, org.id, second_owner))["status"] == "active"


async def test_the_sweep_handles_every_organization_and_records_its_heartbeat(
    owner_conn: AppConnection, db: Database, org: Org
) -> None:
    other = await make_org(owner_conn, "Slutdatum B AB")
    await set_until(owner_conn, org.id, org.member, LAST_DAY)
    await set_until(owner_conn, other.id, other.admin, LAST_DAY)
    await set_until(owner_conn, other.id, other.reader, date(2027, 6, 30))

    with clock.freeze(THE_11TH):
        result = await membership_expiry_sweep({"db": db})

    assert result["organizations"] >= 2 and result["deactivated"] >= 2
    assert (await state(owner_conn, org.id, org.member))["status"] == "deactivated"
    assert (await state(owner_conn, other.id, other.admin))["status"] == "deactivated"
    assert (await state(owner_conn, other.id, other.reader))["status"] == "active"
    assert (await state(owner_conn, other.id, other.member))["status"] == "active"
    cur = await owner_conn.execute(
        "select expected_interval_minutes, last_succeeded_at is not null as ok"
        " from job_heartbeats where job_name = 'membership_expiry'"
    )
    assert await cur.fetchone() == {"expected_interval_minutes": 60, "ok": True}


async def test_an_admin_sets_and_clears_the_date_with_history(
    client: httpx.AsyncClient, owner_conn: AppConnection, app_conn: AppConnection, org: Org
) -> None:
    target = await membership_id(owner_conn, org.id, org.member)
    url = f"/api/o/{org.slug}/members/{target}"

    await as_user(app_conn, client, org.member)
    assert (await client.patch(url, json={"access_until": "2027-06-30"})).status_code == 403

    with clock.freeze(STILL_THE_10TH):
        await as_user(app_conn, client, org.admin)
        past = await client.patch(url, json={"access_until": "2026-12-09"})
        today = await client.patch(url, json={"access_until": "2026-12-10"})
    assert past.status_code == 422
    assert past.json()["error"]["fields"] == {"access_until": "date_past"}
    assert (today.status_code, today.json()["access_until"]) == (200, "2026-12-10")

    await as_user(app_conn, client, org.admin)
    later = await client.patch(url, json={"access_until": "2027-06-30"})
    assert later.json()["access_until"] == "2027-06-30"
    listed = (await client.get(f"/api/o/{org.slug}/members")).json()["members"]
    assert {m["access_until"] for m in listed if m["id"] == str(target)} == {"2027-06-30"}

    # A title-only patch leaves the date alone; null clears it.
    assert (await client.patch(url, json={"title": "Sponsoransvarig"})).json()[
        "access_until"
    ] == "2027-06-30"
    assert (await client.patch(url, json={"access_until": None})).json()["access_until"] is None

    async with in_context(owner_conn, org_id=org.id):
        cur = await owner_conn.execute(
            "select old_value, new_value, actor_user_id from record_events"
            " where entity_id = %s and field = 'access_until' order by occurred_at",
            (target,),
        )
        history = await cur.fetchall()
    assert [(h["old_value"], h["new_value"]) for h in history] == [
        (None, "2026-12-10"),
        ("2026-12-10", "2027-06-30"),
        ("2027-06-30", None),
    ]
    assert {h["actor_user_id"] for h in history} == {org.admin}

    # Only an owner sets an owner's date.
    owner_membership = await membership_id(owner_conn, org.id, org.owner)
    refused = await client.patch(
        f"/api/o/{org.slug}/members/{owner_membership}", json={"access_until": "2027-06-30"}
    )
    assert refused.status_code == 403


async def test_reactivating_clears_a_passed_date(
    client: httpx.AsyncClient,
    owner_conn: AppConnection,
    app_conn: AppConnection,
    db: Database,
    org: Org,
) -> None:
    await set_until(owner_conn, org.id, org.member, LAST_DAY)
    with clock.freeze(THE_11TH):
        await membership_expiry({"db": db}, org_id=str(org.id))
    target = await membership_id(owner_conn, org.id, org.member)

    await as_user(app_conn, client, org.admin)
    inactive = await client.patch(
        f"/api/o/{org.slug}/members/{target}", json={"access_until": "2027-06-30"}
    )
    assert (inactive.status_code, inactive.json()["error"]["code"]) == (409, "membership_inactive")
    response = await client.post(f"/api/o/{org.slug}/members/{target}/reactivate")
    assert response.status_code == 200, response.text

    assert await state(owner_conn, org.id, org.member) == {
        "status": "active",
        "previous_role": None,
        "deactivated_by_user_id": None,
        "access_until": None,
    }
    with clock.freeze(THE_11TH):
        assert (await membership_expiry({"db": db}, org_id=str(org.id)))["deactivated"] == 0


async def test_the_banner_summary_is_for_admins_and_counts_fourteen_days(
    client: httpx.AsyncClient, owner_conn: AppConnection, app_conn: AppConnection, org: Org
) -> None:
    await set_until(owner_conn, org.id, org.member, date(2026, 12, 10))  # today
    await set_until(owner_conn, org.id, org.reader, date(2026, 12, 24))  # day 14
    await set_until(owner_conn, org.id, org.admin, date(2026, 12, 25))  # day 15
    await set_until(owner_conn, org.id, org.owner, date(2026, 12, 1))  # passed, last owner
    url = f"/api/o/{org.slug}/members/expiry"

    for user in (org.member, org.reader):
        await as_user(app_conn, client, user)
        assert (await client.get(url)).status_code == 403

    with clock.freeze(STILL_THE_10TH):
        await as_user(app_conn, client, org.admin)
        summary = await client.get(url)
    assert summary.json() == {"expiring": 2, "overdue_owners": 1, "within_days": 14}
