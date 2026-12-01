"""Inställningar → Arbetsdagar (#86): calendar settings, non-working ranges and the
calendar API, against Postgres with row-level security."""

import uuid
from collections.abc import AsyncIterator
from datetime import date
from typing import Any

import httpx
import pytest

import crm.follow_ups  # noqa: F401 - registers the default settings rows for new organizations
from crm.calendar import DEFAULT_CALENDAR_CONFIG
from crm.calendar.org_calendar import get_org_calendar
from crm.core.db import Database
from crm.follow_ups.settings import FollowUpRules, get_follow_up_settings
from crm.tenant.org_creation import NewOrganization, create_organization
from crm.tenant.tx import system_tx
from integration.conftest import AppConnection, HarnessDatabase
from integration.isolation.allowlist import ALLOWLIST
from integration.isolation.schema_checks import table_violations
from integration.tenancy import in_context
from integration.test_members import Org, as_user, make_org

pytestmark = pytest.mark.integration

TABLES = (
    "org_calendar_settings",
    "org_non_working_days",
    "org_follow_up_settings",
    "org_follow_up_stop_stages",
)


@pytest.fixture
async def db(test_database: HarnessDatabase) -> AsyncIterator[Database]:
    database = Database(test_database.app_url, max_size=2)
    await database.open()
    try:
        yield database
    finally:
        await database.close()


@pytest.fixture
async def org(owner_conn: AppConnection) -> Org:
    return await make_org(owner_conn, "Arbetsdagar AB")


def url(org: Org, path: str) -> str:
    return f"/api/o/{org.slug}/{path}"


async def events(owner: AppConnection, org: Org, entity_type: str) -> list[dict[str, Any]]:
    async with in_context(owner, org_id=org.id):
        cur = await owner.execute(
            "select action, field, old_value, new_value, actor_user_id from record_events"
            " where organization_id = %s and entity_type = %s order by occurred_at, id",
            (org.id, entity_type),
        )
        return list(await cur.fetchall())


async def put_calendar(
    client: httpx.AsyncClient, org: Org, expected: str | None, **values: Any
) -> httpx.Response:
    body = {
        "working_weekdays": [1, 2, 3, 4, 5],
        "afton_rules": {},
        "expected_updated_at": expected,
        **values,
    }
    return await client.put(url(org, "settings/calendar"), json=body)


async def test_tables_pass_the_isolation_schema_checks(owner_conn: AppConnection) -> None:
    for table in TABLES:
        found = await table_violations(owner_conn, "public", table)
        # The two one-row-per-organization tables have no soft delete (allowlisted).
        assert [v for v in found if (v.table, v.check) not in ALLOWLIST] == [], table


async def test_a_new_organization_gets_both_default_rows(
    db: Database, owner_conn: AppConnection
) -> None:
    created = await create_organization(
        db,
        NewOrganization(
            name="Ny Kalender AB",
            slug=f"kal-{uuid.uuid4().hex[:8]}",
            template="sales_b2b",
            owner_email="agare@example.com",
        ),
        admin_user_id=None,
    )
    async with in_context(owner_conn, org_id=created.id):
        for table in ("org_calendar_settings", "org_follow_up_settings"):
            cur = await owner_conn.execute(
                f"select id from {table} where organization_id = %s",  # noqa: S608
                (created.id,),
            )
            row = await cur.fetchone()
            assert row is not None and row["id"] == created.id, table
    async with system_tx(db, created.id) as conn:
        org_calendar = await get_org_calendar(conn, created.id, date(2026, 12, 1))
        settings = await get_follow_up_settings(conn, created.id)
    assert org_calendar.calendar.config == DEFAULT_CALENDAR_CONFIG
    assert org_calendar.timezone == "Europe/Stockholm"
    assert settings.rules == FollowUpRules()
    assert (
        settings.rules.auto_follow_up_enabled,
        settings.rules.first_wait_working_days,
        settings.rules.next_wait_working_days,
        settings.rules.max_attempts,
        settings.rules.reply_scope,
        settings.rules.auto_create_for,
        settings.rules.default_owner,
    ) == (True, 4, 4, 3, "company", "crm_outreach", "sender")
    assert settings.stop_stage_ids == frozenset()


async def test_save_records_per_afton_history_and_refuses_a_stale_form(
    client: httpx.AsyncClient, owner_conn: AppConnection, app_conn: AppConnection, org: Org
) -> None:
    await as_user(app_conn, client, org.admin)
    before = await client.get(url(org, "settings/calendar"))
    assert before.status_code == 200
    initial = before.json()
    # An organization from before #86: the defaults, and no row until the first save.
    assert initial["id"] is None and initial["updated_at"] is None and initial["can_edit"]
    assert initial["working_weekdays"] == [1, 2, 3, 4, 5]
    assert initial["afton_rules"]["julafton"] == "non_working"

    first = await put_calendar(client, org, None, afton_rules={"julafton": "working"})
    assert first.status_code == 200, first.text
    saved = first.json()
    assert saved["id"] == str(org.id) and saved["afton_rules"]["julafton"] == "working"

    second = await put_calendar(
        client,
        org,
        saved["updated_at"],
        working_weekdays=[1, 2, 3, 4],
        afton_rules={"julafton": "non_working", "valborgsmassoafton": "non_working"},
    )
    assert second.status_code == 200, second.text

    # A second admin still holding the first version: 409, nothing overwritten.
    stale = await put_calendar(client, org, saved["updated_at"], working_weekdays=[1])
    assert stale.status_code == 409 and stale.json()["error"]["code"] == "stale_write"
    # Saving "no row yet" when there is one is just as stale.
    assert (await put_calendar(client, org, None)).status_code == 409
    now = (await client.get(url(org, "settings/calendar"))).json()
    assert now["working_weekdays"] == [1, 2, 3, 4]

    history = await events(owner_conn, org, "calendar_settings")
    updates = [
        (e["field"], e["old_value"], e["new_value"]) for e in history if e["action"] == "updated"
    ]
    assert ("afton_rules.julafton", "non_working", "working") in updates
    assert ("afton_rules.julafton", "working", "non_working") in updates
    assert ("afton_rules.valborgsmassoafton", "working", "non_working") in updates
    assert ("working_weekdays", [1, 2, 3, 4, 5], [1, 2, 3, 4]) in updates
    assert {e["actor_user_id"] for e in history} == {org.admin}

    async with in_context(owner_conn, org_id=org.id):
        cur = await owner_conn.execute(
            "select metadata from audit_log where organization_id = %s"
            " and action = 'org.settings_updated' order by occurred_at",
            (org.id,),
        )
        audits = [row["metadata"] for row in await cur.fetchall()]
    assert {"section": "calendar", "keys": ["afton_rules.julafton"]} in audits


async def test_invalid_settings_are_rejected(
    client: httpx.AsyncClient, app_conn: AppConnection, org: Org
) -> None:
    await as_user(app_conn, client, org.admin)
    for values in (
        {"working_weekdays": []},
        {"working_weekdays": [0, 1]},
        {"working_weekdays": [8]},
        {"afton_rules": {"paskafton": "working"}},
        {"afton_rules": {"julafton": "maybe"}},
    ):
        response = await put_calendar(client, org, None, **values)
        assert response.status_code == 422, (values, response.text)
    assert (await client.get(url(org, "settings/calendar"))).json()["id"] is None


async def test_members_read_and_admins_edit(
    client: httpx.AsyncClient, app_conn: AppConnection, org: Org
) -> None:
    await as_user(app_conn, client, org.member)
    page = await client.get(url(org, "settings/calendar"))
    assert page.status_code == 200 and page.json()["can_edit"] is False
    assert (await put_calendar(client, org, None)).status_code == 403
    body = {"start_date": "2026-07-06", "end_date": "2026-07-31", "label": "Semester"}
    assert (await client.post(url(org, "settings/calendar/ranges"), json=body)).status_code == 403
    assert (await client.get(url(org, "settings/calendar/ranges"))).status_code == 200
    assert (await client.get(url(org, "calendar/days"))).status_code == 200


async def test_ranges_are_validated_soft_deleted_restored_and_on_the_timeline(
    client: httpx.AsyncClient, owner_conn: AppConnection, app_conn: AppConnection, org: Org
) -> None:
    await as_user(app_conn, client, org.admin)
    ranges = url(org, "settings/calendar/ranges")
    for body, code in (
        ({"start_date": "2026-07-31", "end_date": "2026-07-06", "label": "Bakvänd"}, 422),
        ({"start_date": "2026-06-01", "end_date": "2026-09-30", "label": "För lång"}, 422),
        ({"start_date": "2026-07-06", "end_date": "2026-07-31", "label": "x" * 101}, 422),
        ({"start_date": "2026-07-06", "end_date": "2026-07-31", "label": "  "}, 422),
    ):
        response = await client.post(ranges, json=body)
        assert response.status_code == code, (body, response.text)
        if response.status_code == 422 and body["label"] in ("Bakvänd", "För lång"):
            assert response.json()["error"]["code"] in ("range_end_before_start", "range_too_long")

    created = await client.post(
        ranges,
        json={"start_date": "2026-07-06", "end_date": "2026-07-31", "label": "Industrisemester"},
    )
    assert created.status_code == 201, created.text
    range_id = created.json()["range"]["id"]

    async def july_8() -> dict[str, Any]:
        response = await client.get(
            url(org, "calendar/days"), params={"from": "2026-07-08", "to": "2026-07-08"}
        )
        assert response.status_code == 200, response.text
        return response.json()["days"][0]

    day = await july_8()
    assert day["is_working"] is False
    assert day["reason"] == {"kind": "org", "key": None, "label": "Industrisemester"}

    patched = await client.patch(
        f"{ranges}/{range_id}",
        json={"start_date": "2026-07-13", "end_date": "2026-07-31", "label": "Industrisemester"},
    )
    assert patched.status_code == 200, patched.text
    assert (await july_8())["is_working"] is True

    assert (await client.delete(f"{ranges}/{range_id}")).status_code == 204
    listed = (await client.get(ranges)).json()["ranges"]
    assert listed == []
    with_deleted = (await client.get(ranges, params={"include_deleted": "true"})).json()["ranges"]
    assert [r["id"] for r in with_deleted] == [range_id] and with_deleted[0]["deleted_at"]
    # A deleted range no longer affects the calendar; a second delete is a 404.
    assert (await client.delete(f"{ranges}/{range_id}")).status_code == 404

    restored = await client.post(f"{ranges}/{range_id}/restore")
    assert restored.status_code == 200 and restored.json()["range"]["deleted_at"] is None
    assert (await client.get(ranges)).json()["ranges"][0]["id"] == range_id

    history = [e["action"] for e in await events(owner_conn, org, "non_working_range")]
    assert history[0] == "created" and "deleted" in history and history[-1] == "restored"

    # The settings page's Ändringshistorik shows the range's events once the row exists.
    assert (await put_calendar(client, org, None)).status_code == 200
    timeline = await client.get(url(org, f"timeline/calendar_settings/{org.id}"))
    assert timeline.status_code == 200, timeline.text
    keys = [
        item["payload"]["message_key"]
        for item in timeline.json()["items"]
        if item["kind"] == "child"
    ]
    assert keys[:3] == [
        "settings.child.rangeRestored",
        "settings.child.rangeRemoved",
        "settings.child.rangeAdded",
    ]


async def test_days_marks_julafton_and_limits_the_range(
    client: httpx.AsyncClient, app_conn: AppConnection, org: Org
) -> None:
    await as_user(app_conn, client, org.member)
    days = url(org, "calendar/days")
    response = await client.get(days, params={"from": "2026-12-23", "to": "2026-12-28"})
    assert response.status_code == 200, response.text
    by_date = {d["date"]: d for d in response.json()["days"]}
    assert by_date["2026-12-23"]["is_working"] is True
    assert by_date["2026-12-24"] == {
        "date": "2026-12-24",
        "is_working": False,
        "reason": {"kind": "afton", "key": "julafton", "label": None},
    }
    assert by_date["2026-12-25"]["reason"]["kind"] == "holiday"
    assert by_date["2026-12-28"]["is_working"] is True

    too_many = await client.get(days, params={"from": "2026-01-01", "to": "2027-02-05"})
    assert too_many.status_code == 422 and too_many.json()["error"]["code"] == "too_many_days"
    backwards = await client.get(days, params={"from": "2026-02-01", "to": "2026-01-01"})
    assert backwards.status_code == 422
    # Dates the calendar cannot work with are refused, never a 500 (#194).
    for params in (
        {"from": "9999-12-31"},
        {"from": "0001-01-01"},
        {"from": "9999-12-01", "to": "9999-12-31"},
        {"from": "2199-12-20", "to": "2200-01-10"},
        {"from": "1900-06-01"},
    ):
        out_of_range = await client.get(days, params=params)
        assert out_of_range.status_code == 422, (params, out_of_range.text)
        assert out_of_range.json()["error"]["code"] == "date_out_of_range"
    edge = await client.get(days, params={"from": "2199-12-01", "to": "2199-12-31"})
    assert edge.status_code == 200, edge.text

    holidays = await client.get(url(org, "calendar/holidays"), params={"year": 2026})
    assert holidays.status_code == 200
    julafton = next(h for h in holidays.json()["holidays"] if h["key"] == "julafton")
    assert julafton == {
        "date": "2026-12-24",
        "key": "julafton",
        "kind": "afton",
        "is_working": False,
    }
    assert (
        await client.get(url(org, "calendar/holidays"), params={"year": 1800})
    ).status_code == 422


async def test_one_organizations_ranges_never_affect_another(
    client: httpx.AsyncClient, owner_conn: AppConnection, app_conn: AppConnection, org: Org
) -> None:
    other = await make_org(owner_conn, "Annan Kalender AB")
    await as_user(app_conn, client, org.admin)
    created = await client.post(
        url(org, "settings/calendar/ranges"),
        json={"start_date": "2026-07-06", "end_date": "2026-07-31", "label": "Industrisemester"},
    )
    range_id = created.json()["range"]["id"]

    await as_user(app_conn, client, other.admin)
    day = await client.get(
        url(other, "calendar/days"), params={"from": "2026-07-08", "to": "2026-07-08"}
    )
    assert day.json()["days"][0]["is_working"] is True
    assert (await client.get(url(other, "settings/calendar/ranges"))).json()["ranges"] == []
    base = url(other, f"settings/calendar/ranges/{range_id}")
    body = {"start_date": "2026-07-06", "end_date": "2026-07-07", "label": "Kapad"}
    assert (await client.patch(base, json=body)).status_code == 404
    assert (await client.delete(base)).status_code == 404
    assert (await client.post(f"{base}/restore")).status_code == 404

    await as_user(app_conn, client, org.admin)
    still = (await client.get(url(org, "settings/calendar/ranges"))).json()["ranges"]
    assert [(r["id"], r["label"]) for r in still] == [(range_id, "Industrisemester")]
