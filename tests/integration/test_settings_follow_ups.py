"""Inställningar → Uppföljning (#86): follow-up rules, stop stages and the preview."""

from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any

import httpx
import pytest

from crm.core import clock
from crm.core.db import Database
from crm.kunder.templates import seed_kunder_defaults
from crm.tenant.tx import system_tx
from integration.conftest import AppConnection, HarnessDatabase
from integration.tenancy import in_context
from integration.test_members import Org, as_user, make_org

pytestmark = pytest.mark.integration

RULES = {
    "auto_follow_up_enabled": True,
    "first_wait_working_days": 4,
    "next_wait_working_days": 4,
    "max_attempts": 3,
    "reply_scope": "company",
    "auto_create_for": "crm_outreach",
    "default_owner": "sender",
}


@dataclass(frozen=True)
class World:
    a: Org
    b: Org


@pytest.fixture
async def world(owner_conn: AppConnection, test_database: HarnessDatabase) -> AsyncIterator[World]:
    a = await make_org(owner_conn, "Uppföljning A AB")
    b = await make_org(owner_conn, "Uppföljning B AB")
    db = Database(test_database.app_url, max_size=1)
    await db.open()
    try:
        for org in (a, b):
            async with system_tx(db, org.id) as conn:
                await seed_kunder_defaults(conn, org.id, "sales_b2b")
    finally:
        await db.close()
    yield World(a, b)


def url(org: Org, path: str = "settings/follow-ups") -> str:
    return f"/api/o/{org.slug}/{path}"


async def stages(owner: AppConnection, org: Org) -> dict[str, dict[str, Any]]:
    async with in_context(owner, org_id=org.id):
        cur = await owner.execute(
            "select id, key, category from pipeline_stages"
            " where organization_id = %s and deleted_at is null",
            (org.id,),
        )
        return {row["key"]: row for row in await cur.fetchall()}


async def put(
    client: httpx.AsyncClient, org: Org, expected: str | None, **values: Any
) -> httpx.Response:
    body = {**RULES, "stop_stage_ids": [], "expected_updated_at": expected, **values}
    return await client.put(url(org), json=body)


async def test_defaults_save_history_and_stale_forms(
    client: httpx.AsyncClient, owner_conn: AppConnection, app_conn: AppConnection, world: World
) -> None:
    org = world.a
    await as_user(app_conn, client, org.admin)
    initial = (await client.get(url(org))).json()
    assert {k: initial[k] for k in RULES} == RULES
    assert initial["id"] is None and initial["stop_stage_ids"] == [] and initial["can_edit"]

    saved = await put(client, org, None, max_attempts=5, reply_scope="person")
    assert saved.status_code == 200, saved.text
    body = saved.json()
    assert body["max_attempts"] == 5 and body["reply_scope"] == "person"
    assert body["id"] == str(org.id) and body["updated_by"]["id"] == str(org.admin)

    stale = await put(client, org, None, max_attempts=2)
    assert stale.status_code == 409 and stale.json()["error"]["code"] == "stale_write"
    again = await put(
        client,
        org,
        body["updated_at"],
        max_attempts=5,
        reply_scope="person",
        first_wait_working_days=6,
    )
    assert again.status_code == 200
    late = await put(client, org, body["updated_at"], max_attempts=1)
    assert late.status_code == 409
    assert (await client.get(url(org))).json()["max_attempts"] == 5

    async with in_context(owner_conn, org_id=org.id):
        cur = await owner_conn.execute(
            "select field, old_value, new_value from record_events"
            " where organization_id = %s and entity_type = 'follow_up_settings'"
            " and action = 'updated'",
            (org.id,),
        )
        changes = {(r["field"], r["old_value"], r["new_value"]) for r in await cur.fetchall()}
    assert changes == {
        ("max_attempts", 3, 5),
        ("reply_scope", "company", "person"),
        ("first_wait_working_days", 4, 6),
    }


@pytest.mark.parametrize(
    "values",
    [
        {"first_wait_working_days": 0},
        {"first_wait_working_days": 31},
        {"next_wait_working_days": 0},
        {"next_wait_working_days": 31},
        {"max_attempts": 0},
        {"max_attempts": 11},
        {"reply_scope": "domain"},
        {"auto_create_for": "everything"},
        {"default_owner": "nobody"},
    ],
)
async def test_invalid_rules_are_rejected(
    client: httpx.AsyncClient, app_conn: AppConnection, world: World, values: dict[str, Any]
) -> None:
    await as_user(app_conn, client, world.a.admin)
    response = await put(client, world.a, None, **values)
    assert response.status_code == 422, response.text
    assert (await client.get(url(world.a))).json()["id"] is None


async def test_stop_stages_history_foreign_and_deleted_stages(
    client: httpx.AsyncClient, owner_conn: AppConnection, app_conn: AppConnection, world: World
) -> None:
    org = world.a
    mine, theirs = await stages(owner_conn, org), await stages(owner_conn, world.b)
    open_stages = [s for s in mine.values() if s["category"] == "open"]
    won = next(s for s in mine.values() if s["category"] == "won")
    first, second = str(open_stages[0]["id"]), str(open_stages[1]["id"])
    await as_user(app_conn, client, org.admin)

    # Another organization's stage, or a won stage: 400 and nothing stored.
    foreign = await put(
        client, org, None, stop_stage_ids=[first, str(next(iter(theirs.values()))["id"])]
    )
    assert foreign.status_code == 400 and foreign.json()["error"]["code"] == "invalid_stage"
    assert (await put(client, org, None, stop_stage_ids=[str(won["id"])])).status_code == 400
    assert (await client.get(url(org))).json()["id"] is None

    saved = await put(client, org, None, stop_stage_ids=[first, second])
    assert saved.status_code == 200, saved.text
    assert saved.json()["stop_stage_ids"] == sorted([first, second])
    swapped = await put(client, org, saved.json()["updated_at"], stop_stage_ids=[second])
    assert swapped.status_code == 200 and swapped.json()["stop_stage_ids"] == [second]

    async with in_context(owner_conn, org_id=org.id):
        cur = await owner_conn.execute(
            "select e.action, s.stage_id from record_events e"
            " join org_follow_up_stop_stages s on s.id = e.entity_id"
            " where e.organization_id = %s and e.entity_type = 'follow_up_stop_stage'"
            " and e.action in ('created', 'deleted') order by e.occurred_at, e.id",
            (org.id,),
        )
        history = [(r["action"], str(r["stage_id"])) for r in await cur.fetchall()]
    assert sorted(history) == sorted([("created", first), ("created", second), ("deleted", first)])

    timeline = await client.get(url(org, f"timeline/follow_up_settings/{org.id}"))
    keys = {i["payload"]["message_key"] for i in timeline.json()["items"] if i["kind"] == "child"}
    assert keys == {"settings.child.stopStageAdded", "settings.child.stopStageRemoved"}
    params = [i["payload"]["params"] for i in timeline.json()["items"] if i["kind"] == "child"]
    # Template stages and pipelines are named in the reader's language (#134).
    assert all(p["stage_system_key"].startswith("stages.") for p in params)
    assert all(p["pipeline_system_key"] == "pipelines.sales_b2b" for p in params)

    # A deleted stage is no longer a stop stage.
    async with in_context(owner_conn, org_id=org.id):
        await owner_conn.execute(
            "update pipeline_stages set deleted_at = now() where organization_id = %s and id = %s",
            (org.id, second),
        )
    assert (await client.get(url(org))).json()["stop_stage_ids"] == []


async def test_preview_counts_working_days_over_christmas(
    client: httpx.AsyncClient, app_conn: AppConnection, world: World
) -> None:
    await as_user(app_conn, client, world.a.member)
    preview = url(world.a, "settings/follow-ups/preview")
    response = await client.get(preview, params={"sent_on": "2026-12-23"})
    assert response.status_code == 200, response.text
    # 24 Dec julafton, 25-26 jul, 31 Dec nyårsafton and 1 Jan off: the 4th working day
    # after Wednesday 23 December is Monday 4 January.
    assert response.json() == {
        "sent_on": "2026-12-23",
        "due_on": "2027-01-04",
        "first_wait_working_days": 4,
        "auto_follow_up_enabled": True,
    }
    # Without sent_on: today in the organization's time zone.
    today = await client.get(preview)
    assert today.json()["sent_on"] == clock.today().isoformat()
    explicit = await client.get(
        url(world.a, "settings/follow-ups/preview"), params={"sent_on": "2026-11-30"}
    )
    assert explicit.json()["due_on"] == "2026-12-04"
    # Dates the calendar cannot work with are refused, never a 500 (#194).
    for sent_on in ("9999-12-31", "0001-01-01", "2200-06-01"):
        out_of_range = await client.get(preview, params={"sent_on": sent_on})
        assert out_of_range.status_code == 422, (sent_on, out_of_range.text)
        assert out_of_range.json()["error"]["code"] == "date_out_of_range"
    edge = await client.get(preview, params={"sent_on": "2199-12-30"})
    assert edge.status_code == 200, edge.text


async def test_non_admins_read_only(
    client: httpx.AsyncClient, app_conn: AppConnection, world: World
) -> None:
    for user in (world.a.member, world.a.reader):
        await as_user(app_conn, client, user)
        page = await client.get(url(world.a))
        assert page.status_code == 200 and page.json()["can_edit"] is False
        assert (await put(client, world.a, None)).status_code == 403
