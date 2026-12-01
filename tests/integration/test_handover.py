"""Överlämning (#31) on two fixture ownable tables: preview, handover, history, audit,
permissions, the trash option, concurrent changes, re-runs and the completion hook."""

import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any

import httpx
import pytest
from psycopg import sql

from crm.entities.registry import REGISTRY, EntityType, FieldSpec, Ownable
from crm.tenant.hooks import on_handover_completed, remove_handover_completed_hook

from .conftest import AppConnection
from .tenancy import add_member, create_from_template, create_user, drop_table, in_context
from .test_members import Org, as_user, make_org

pytestmark = pytest.mark.integration


@dataclass(frozen=True)
class World:
    org: Org
    companies: str
    deals: str


async def _ownable(owner: AppConnection, label: str) -> str:
    table = f"ho_{label}_{uuid.uuid4().hex[:6]}"
    await create_from_template(owner, table)
    await owner.execute("select crm_add_owner_column(%s::regclass)", (table,))
    await owner.execute("select crm_track_history(%s::regclass, %s)", (table, table))
    REGISTRY.register(
        EntityType(
            entity_type=table,
            table=table,
            label_key=f"entities.{table}",
            display_sql="name",
            href_template="/o/{org_slug}/test/{id}",
            fields={
                "name": FieldSpec("fields.test.name", "text"),
                "owner_user_id": FieldSpec("fields.common.owner.label", "user"),
            },
            ownable=Ownable(),
            soft_deletable=True,
        )
    )
    return table


@pytest.fixture
async def world(owner_conn: AppConnection) -> AsyncIterator[World]:
    companies, deals = await _ownable(owner_conn, "co"), await _ownable(owner_conn, "deal")
    try:
        yield World(await make_org(owner_conn, "Överlämning AB"), companies, deals)
    finally:
        for table in (companies, deals):
            REGISTRY.unregister(table)
            await drop_table(owner_conn, table)


async def _insert(
    owner: AppConnection, org: uuid.UUID, table: str, owner_id: uuid.UUID, *, deleted: bool = False
) -> uuid.UUID:
    async with in_context(owner, org_id=org):
        cur = await owner.execute(
            sql.SQL(
                "insert into {} (organization_id, name, owner_user_id, deleted_at)"
                " values (%s, %s, %s, case when %s then now() end) returning id"
            ).format(sql.Identifier(table)),
            (org, f"Post {uuid.uuid4().hex[:6]}", owner_id, deleted),
        )
        row = await cur.fetchone()
    assert row is not None
    return row["id"]


async def _owners(owner: AppConnection, org: uuid.UUID, table: str) -> dict[uuid.UUID, Any]:
    async with in_context(owner, org_id=org):
        cur = await owner.execute(
            sql.SQL("select id, owner_user_id from {} where organization_id = %s").format(
                sql.Identifier(table)
            ),
            (org,),
        )
        return {row["id"]: row["owner_user_id"] for row in await cur.fetchall()}


async def _preview(client: httpx.AsyncClient, world: World, user: uuid.UUID, **params: Any):
    return await client.get(
        f"/api/o/{world.org.slug}/handover/preview/{user}", params=params or None
    )


def _records(preview: dict[str, Any], *types: str) -> dict[str, list[str]]:
    return {t["entity_type"]: t["ids"] for t in preview["types"] if t["entity_type"] in types}


async def test_handover_moves_every_selected_type_with_history_and_one_audit_row(
    client: httpx.AsyncClient, app_conn: AppConnection, owner_conn: AppConnection, world: World
) -> None:
    org = world.org
    companies = [await _insert(owner_conn, org.id, world.companies, org.member) for _ in range(3)]
    deals = [await _insert(owner_conn, org.id, world.deals, org.member) for _ in range(2)]
    other = await _insert(owner_conn, org.id, world.companies, org.admin)
    trashed = await _insert(owner_conn, org.id, world.companies, org.member, deleted=True)

    await as_user(app_conn, client, org.admin)
    preview = (await _preview(client, world, org.member)).json()
    counts = {t["entity_type"]: t["count"] for t in preview["types"]}
    assert counts[world.companies] == 3 and counts[world.deals] == 2  # trash excluded

    response = await client.post(
        f"/api/o/{org.slug}/handover",
        json={
            "from_user_id": str(org.member),
            "to_user_id": str(org.owner),
            "records": _records(preview, world.companies, world.deals),
            "note": "Sponsorn förväntar sig logga på bilen före juni.",
        },
    )
    assert response.status_code == 200, response.text
    assert response.json()["moved"] == 5 and response.json()["skipped"] == 0

    owners = await _owners(owner_conn, org.id, world.companies)
    assert {owners[c] for c in companies} == {org.owner}
    assert owners[other] == org.admin and owners[trashed] == org.member
    assert {(await _owners(owner_conn, org.id, world.deals))[d] for d in deals} == {org.owner}

    async with in_context(owner_conn, org_id=org.id):
        cur = await owner_conn.execute(
            "select source, field, old_value, new_value from record_events"
            " where organization_id = %s and entity_id = %s and action = 'updated'",
            (org.id, companies[0]),
        )
        events = await cur.fetchall()
        cur = await owner_conn.execute(
            "select metadata, actor_user_id from audit_log where organization_id = %s"
            " and action = 'member.handover'",
            (org.id,),
        )
        audits = await cur.fetchall()
    assert [(e["source"], e["field"]) for e in events] == [("handover", "owner_user_id")]
    assert events[0]["old_value"] == str(org.member) and events[0]["new_value"] == str(org.owner)
    [audit] = audits
    assert audit["actor_user_id"] == org.admin
    assert audit["metadata"]["counts"] == {world.companies: 3, world.deals: 2}
    assert audit["metadata"]["record_count"] == 5
    assert audit["metadata"]["note"].startswith("Sponsorn")

    # The timeline names both people for the handover entry.
    timeline = await client.get(f"/api/o/{org.slug}/timeline/{world.companies}/{companies[0]}")
    item = timeline.json()["items"][0]
    assert item["source"] == "handover"
    assert {str(org.member), str(org.owner)} <= set(timeline.json()["users"])

    # The receiver's member row shows "Senaste överlämning".
    members = (await client.get(f"/api/o/{org.slug}/members?status=active")).json()["members"]
    receiver = next(m for m in members if m["user_id"] == str(org.owner))
    assert receiver["last_handover"]["note"].startswith("Sponsorn")
    assert receiver["last_handover"]["record_count"] == 5


async def test_members_hand_over_only_their_own_records(
    client: httpx.AsyncClient, app_conn: AppConnection, owner_conn: AppConnection, world: World
) -> None:
    org = world.org
    await _insert(owner_conn, org.id, world.companies, org.admin)
    mine = await _insert(owner_conn, org.id, world.companies, org.member)
    await as_user(app_conn, client, org.member)

    assert (await _preview(client, world, org.admin)).status_code == 403
    own = (await _preview(client, world, org.member)).json()
    counts = {t["entity_type"]: t["count"] for t in own["types"]}
    assert counts[world.companies] + counts[world.deals] == 1

    response = await client.post(
        f"/api/o/{org.slug}/handover",
        json={
            "from_user_id": str(org.member),
            "to_user_id": str(org.admin),
            "records": {world.companies: [str(mine)]},
        },
    )
    assert response.json()["moved"] == 1
    await as_user(app_conn, client, org.reader)
    assert (await _preview(client, world, org.reader)).status_code == 403


@pytest.mark.parametrize("target", ["reader", "deactivated", "same"])
async def test_readers_deactivated_and_the_giver_cannot_receive(
    client: httpx.AsyncClient,
    app_conn: AppConnection,
    owner_conn: AppConnection,
    world: World,
    target: str,
) -> None:
    org = world.org
    record = await _insert(owner_conn, org.id, world.companies, org.member)
    receiver = {"reader": org.reader, "same": org.member}.get(target)
    if target == "deactivated":
        receiver = await create_user(owner_conn)
        await add_member(owner_conn, org.id, receiver, status="deactivated")
    await as_user(app_conn, client, org.admin)

    response = await client.post(
        f"/api/o/{org.slug}/handover",
        json={
            "from_user_id": str(org.member),
            "to_user_id": str(receiver),
            "records": {world.companies: [str(record)]},
        },
    )
    assert response.status_code == 422
    assert (await _owners(owner_conn, org.id, world.companies))[record] == org.member


async def test_trash_is_included_only_on_request(
    client: httpx.AsyncClient, app_conn: AppConnection, owner_conn: AppConnection, world: World
) -> None:
    org = world.org
    trashed = await _insert(owner_conn, org.id, world.companies, org.member, deleted=True)
    await as_user(app_conn, client, org.admin)

    body = {
        "from_user_id": str(org.member),
        "to_user_id": str(org.admin),
        "records": {world.companies: [str(trashed)]},
    }
    assert (await client.post(f"/api/o/{org.slug}/handover", json=body)).json()["moved"] == 0
    with_trash = (await _preview(client, world, org.member, include_deleted="true")).json()
    assert _records(with_trash, world.companies) == {world.companies: [str(trashed)]}
    moved = await client.post(f"/api/o/{org.slug}/handover", json={**body, "include_deleted": True})
    assert moved.json()["moved"] == 1


async def test_changed_records_are_skipped_and_a_rerun_is_a_no_op(
    client: httpx.AsyncClient, app_conn: AppConnection, owner_conn: AppConnection, world: World
) -> None:
    org = world.org
    records = [await _insert(owner_conn, org.id, world.companies, org.member) for _ in range(3)]
    await as_user(app_conn, client, org.admin)
    preview = (await _preview(client, world, org.member)).json()

    # Someone reassigns one record between the preview and the handover.
    async with in_context(owner_conn, org_id=org.id):
        await owner_conn.execute(
            sql.SQL("update {} set owner_user_id = %s where id = %s").format(
                sql.Identifier(world.companies)
            ),
            (org.admin, records[0]),
        )
    body = {
        "from_user_id": str(org.member),
        "to_user_id": str(org.owner),
        "records": _records(preview, world.companies),
    }
    first = (await client.post(f"/api/o/{org.slug}/handover", json=body)).json()
    assert (first["moved"], first["skipped"]) == (2, 1)
    assert (await _owners(owner_conn, org.id, world.companies))[records[0]] == org.admin

    again = (await client.post(f"/api/o/{org.slug}/handover", json=body)).json()
    assert (again["moved"], again["skipped"]) == (0, 3)
    async with in_context(owner_conn, org_id=org.id):
        cur = await owner_conn.execute(
            "select count(*) as n from audit_log where organization_id = %s"
            " and action = 'member.handover'",
            (org.id,),
        )
        assert (await cur.fetchone())["n"] == 1


async def test_another_organizations_records_and_members_are_untouched(
    client: httpx.AsyncClient, app_conn: AppConnection, owner_conn: AppConnection, world: World
) -> None:
    org = world.org
    other = await make_org(owner_conn, "Annan Överlämning AB")
    # The admin of org A is a member of org B too, and owns a record there.
    await add_member(owner_conn, other.id, org.admin, role="member")
    theirs = await _insert(owner_conn, other.id, world.companies, org.admin)
    await as_user(app_conn, client, org.admin)

    assert (await _preview(client, world, other.member)).status_code == 404
    response = await client.post(
        f"/api/o/{org.slug}/handover",
        json={
            "from_user_id": str(org.admin),
            "to_user_id": str(org.owner),
            "records": {world.companies: [str(theirs)]},
        },
    )
    assert response.json()["moved"] == 0
    assert (await _owners(owner_conn, other.id, world.companies))[theirs] == org.admin


async def test_the_completion_hook_runs_in_the_same_transaction(
    client: httpx.AsyncClient, app_conn: AppConnection, owner_conn: AppConnection, world: World
) -> None:
    org = world.org
    record = await _insert(owner_conn, org.id, world.companies, org.member)
    seen: list[Any] = []

    async def hook(conn: Any, ctx: Any, summary: Any) -> None:
        cur = await conn.execute(
            sql.SQL("select owner_user_id from {} where id = %s").format(
                sql.Identifier(world.companies)
            ),
            (record,),
        )
        seen.append(((await cur.fetchone())["owner_user_id"], summary.counts, summary.note))

    on_handover_completed(hook)
    try:
        await as_user(app_conn, client, org.admin)
        await client.post(
            f"/api/o/{org.slug}/handover",
            json={
                "from_user_id": str(org.member),
                "to_user_id": str(org.owner),
                "records": {world.companies: [str(record)]},
                "note": "Tack!",
            },
        )
    finally:
        remove_handover_completed_hook(hook)
    assert seen == [(org.owner, {world.companies: 1}, "Tack!")]
