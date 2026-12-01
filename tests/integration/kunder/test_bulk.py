"""Bulk actions (#44): one transaction, per-record history, audit, undo, limits, isolation."""

import uuid
from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest

from crm.core.db import Database
from integration.conftest import AppConnection, HarnessDatabase
from integration.kunder.test_deals import World, _seeded, deal, stages
from integration.tenancy import in_context
from integration.test_members import Org, as_user

pytestmark = pytest.mark.integration


@pytest.fixture
async def world(owner_conn: AppConnection, test_database: HarnessDatabase) -> AsyncIterator[World]:
    db = Database(test_database.app_url, max_size=2)
    await db.open()
    try:
        yield World(
            await _seeded(owner_conn, db, "Bulk A AB", "sales_b2b"),
            await _seeded(owner_conn, db, "Bulk B AB", "sales_b2b"),
            db,
        )
    finally:
        await db.close()


def unique(prefix: str) -> str:
    return f"{prefix} {uuid.uuid4().hex[:10]}"


async def companies(client: httpx.AsyncClient, org: Org, n: int, **values: Any) -> list[str]:
    ids = []
    for _ in range(n):
        response = await client.post(
            f"/api/o/{org.slug}/companies", json={"name": unique("Bolag"), **values}
        )
        assert response.status_code == 201, response.text
        ids.append(response.json()["company"]["id"])
    return ids


async def bulk(
    client: httpx.AsyncClient,
    org: Org,
    entity: str,
    action: str,
    ids: list[str] | None = None,
    params: dict[str, Any] | None = None,
    snapshot: dict[str, Any] | None = None,
) -> httpx.Response:
    body: dict[str, Any] = {"action": action, "params": params or {}}
    if snapshot is not None:
        body["selection"] = {"filter_snapshot": snapshot}
    elif ids is not None:
        body["selection"] = {"ids": ids}
    return await client.post(f"/api/o/{org.slug}/records/{entity}/bulk", json=body)


async def column(owner: AppConnection, org: Org, table: str, name: str, ids: list[str]) -> dict:
    async with in_context(owner, org_id=org.id):
        cur = await owner.execute(
            f"select id::text as id, {name} as value from {table} where id = any(%s::uuid[])",  # noqa: S608
            (ids,),
        )
        return {row["id"]: row["value"] for row in await cur.fetchall()}


async def test_owner_change_writes_one_history_row_per_record_and_one_audit_entry(
    world: World, client: httpx.AsyncClient, app_conn: AppConnection, owner_conn: AppConnection
) -> None:
    org = world.a
    await as_user(app_conn, client, org.member)
    ids = await companies(client, org, 50)

    response = await bulk(client, org, "company", "set_owner", ids, {"user_id": str(org.admin)})

    assert response.status_code == 200, response.text
    assert response.json()["updated"] == 50 and response.json()["matched"] == 50
    async with in_context(owner_conn, org_id=org.id):
        cur = await owner_conn.execute(
            "select count(*) as n, count(distinct tx_id) as txs from record_events"
            " where organization_id = %s and entity_type = 'company'"
            " and field = 'owner_user_id' and action = 'updated'",
            (org.id,),
        )
        events = await cur.fetchone()
        cur = await owner_conn.execute(
            "select metadata from audit_log where organization_id = %s"
            " and action = 'records.bulk_updated'",
            (org.id,),
        )
        audits = await cur.fetchall()
    assert events == {"n": 50, "txs": 1}
    [audit] = audits
    assert audit["metadata"]["count"] == 50 and len(audit["metadata"]["ids"]) == 50

    # Records that already have the target value are skipped: no new history.
    again = await bulk(client, org, "company", "set_owner", ids, {"user_id": str(org.admin)})
    assert again.json()["updated"] == 0 and again.json()["undo"] is None


async def test_company_owner_change_can_include_contacts_and_open_deals(
    world: World, client: httpx.AsyncClient, app_conn: AppConnection, owner_conn: AppConnection
) -> None:
    org = world.a
    await as_user(app_conn, client, org.member)
    [company] = await companies(client, org, 1)
    by_key = await stages(client, org)
    response = await client.post(
        f"/api/o/{org.slug}/people", json={"first_name": "Per", "company_id": company}
    )
    person = response.json()["person"]["id"]
    open_deal = (await deal(client, org, company_id=company))["id"]
    won_deal = (await deal(client, org, company_id=company, stage_id=by_key["won"]["id"]))["id"]

    response = await bulk(
        client,
        org,
        "company",
        "set_owner",
        [company],
        {"user_id": str(org.admin), "include_related": True},
    )

    assert response.status_code == 200, response.text
    assert (await column(owner_conn, org, "people", "owner_user_id", [person]))[person] == org.admin
    owners = await column(owner_conn, org, "deals", "owner_user_id", [open_deal, won_deal])
    assert owners[open_deal] == org.admin and owners[won_deal] == org.member
    kinds = {item["entity_type"] for item in response.json()["undo"]["items"]}
    assert kinds == {"company", "person", "deal"}


async def test_a_failure_rolls_every_record_back(
    world: World, client: httpx.AsyncClient, app_conn: AppConnection, owner_conn: AppConnection
) -> None:
    org = world.a
    await as_user(app_conn, client, org.member)
    ids = await companies(client, org, 50)
    # Record 37 is gone in the meantime: the whole batch fails.
    await client.delete(f"/api/o/{org.slug}/companies/{ids[36]}")

    response = await bulk(client, org, "company", "set_owner", ids, {"user_id": str(org.admin)})

    assert response.status_code == 404
    owners = await column(owner_conn, org, "companies", "owner_user_id", ids)
    assert set(owners.values()) == {org.member}


async def test_another_organizations_ids_fail_the_whole_batch(
    world: World, client: httpx.AsyncClient, app_conn: AppConnection, owner_conn: AppConnection
) -> None:
    await as_user(app_conn, client, world.b.member)
    [foreign] = await companies(client, world.b, 1, status="lead")
    await as_user(app_conn, client, world.a.member)
    own = await companies(client, world.a, 3)

    response = await bulk(
        client, world.a, "company", "set_status", [*own, foreign], {"value": "customer"}
    )

    assert response.status_code == 404
    assert set((await column(owner_conn, world.a, "companies", "status", own)).values()) == {"lead"}
    assert (await column(owner_conn, world.b, "companies", "status", [foreign]))[foreign] == "lead"


async def test_select_all_matching_resolves_inside_the_organization(
    world: World, client: httpx.AsyncClient, app_conn: AppConnection, owner_conn: AppConnection
) -> None:
    for org in (world.a, world.b):
        await as_user(app_conn, client, org.member)
        await companies(client, org, 3, city="Umeå")
    await as_user(app_conn, client, world.a.member)
    snapshot = {"filters": [{"field": "city", "op": "contains", "value": "Umeå"}]}

    response = await bulk(
        client, world.a, "company", "set_status", params={"value": "partner"}, snapshot=snapshot
    )

    assert response.status_code == 200, response.text
    assert response.json()["matched"] == 3 and response.json()["updated"] == 3
    async with in_context(owner_conn, org_id=world.b.id):
        cur = await owner_conn.execute(
            "select count(*) as n from companies where organization_id = %s and status = 'partner'",
            (world.b.id,),
        )
        assert await cur.fetchone() == {"n": 0}


async def test_status_tags_and_undo(
    world: World, client: httpx.AsyncClient, app_conn: AppConnection, owner_conn: AppConnection
) -> None:
    org = world.a
    await as_user(app_conn, client, org.member)
    ids = await companies(client, org, 3, status="lead")
    # One record already had another status: undo must give it back its own.
    await client.patch(
        f"/api/o/{org.slug}/companies/{ids[0]}",
        json={"changes": [{"field": "status", "expected": "lead", "value": "prospect"}]},
    )
    tag = (await client.post(f"/api/o/{org.slug}/tags", json={"name": "Mässa 2026"})).json()
    tag_id = tag["tag"]["id"]

    status = await bulk(client, org, "company", "set_status", ids, {"value": "customer"})
    tags = await bulk(client, org, "company", "add_tags", ids, {"tag_ids": [tag_id]})
    assert status.json()["updated"] == 3 and tags.json()["updated"] == 3

    # Someone changes record 2 afterwards: its undo is skipped.
    await client.patch(
        f"/api/o/{org.slug}/companies/{ids[1]}",
        json={"changes": [{"field": "status", "expected": "customer", "value": "partner"}]},
    )
    undo = await bulk(
        client, org, "company", "restore_values", params={"items": status.json()["undo"]["items"]}
    )
    assert undo.status_code == 200, undo.text
    assert undo.json()["updated"] == 2 and undo.json()["skipped"] == 1
    statuses = await column(owner_conn, org, "companies", "status", ids)
    assert [statuses[i] for i in ids] == ["prospect", "partner", "lead"]

    undo = await bulk(
        client, org, "company", "restore_values", params={"items": tags.json()["undo"]["items"]}
    )
    assert undo.json()["updated"] == 3
    async with in_context(owner_conn, org_id=org.id):
        cur = await owner_conn.execute(
            "select count(*) as n from company_tags where tag_id = %s and deleted_at is null",
            (tag_id,),
        )
        assert await cur.fetchone() == {"n": 0}


async def test_move_to_a_lost_stage_sets_closed_at_and_the_reason(
    world: World, client: httpx.AsyncClient, app_conn: AppConnection
) -> None:
    org = world.a
    await as_user(app_conn, client, org.member)
    by_key = await stages(client, org)
    ids = [(await deal(client, org, name=unique("Affär")))["id"] for _ in range(4)]

    response = await bulk(
        client,
        org,
        "deal",
        "move_stage",
        ids,
        {"stage_id": by_key["lost"]["id"], "lost_reason": "Valde annan leverantör"},
    )

    assert response.status_code == 200 and response.json()["updated"] == 4
    for deal_id in ids:
        shown = (await client.get(f"/api/o/{org.slug}/deals/{deal_id}")).json()["deal"]
        assert shown["closed_at"] and shown["lost_reason"] == "Valde annan leverantör"
    undo = await bulk(
        client, org, "deal", "restore_values", params={"items": response.json()["undo"]["items"]}
    )
    assert undo.json()["updated"] == 4
    shown = (await client.get(f"/api/o/{org.slug}/deals/{ids[0]}")).json()["deal"]
    assert shown["stage"]["key"] == "new_lead" and shown["closed_at"] is None


async def test_delete_is_soft_and_limits_and_roles(
    world: World, client: httpx.AsyncClient, app_conn: AppConnection, owner_conn: AppConnection
) -> None:
    org = world.a
    await as_user(app_conn, client, org.member)
    ids = await companies(client, org, 2)

    response = await bulk(client, org, "company", "delete", ids)
    assert response.status_code == 200 and response.json()["updated"] == 2
    trash = (await client.get(f"/api/o/{org.slug}/trash")).json()
    assert all(i in str(trash) for i in ids)

    too_many = [str(uuid.uuid4()) for _ in range(2001)]
    response = await bulk(client, org, "company", "set_status", too_many, {"value": "lead"})
    assert response.status_code == 400 and response.json()["error"]["code"] == "bulk_too_many"

    await as_user(app_conn, client, org.reader)
    response = await bulk(client, org, "company", "set_status", ids, {"value": "lead"})
    assert response.status_code == 403
