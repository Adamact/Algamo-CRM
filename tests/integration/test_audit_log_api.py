"""The Granskningslogg API (#27): permissions, filters, time zone, record changes,
pagination and the CSV export."""

import csv
import io
import json
import uuid
from collections.abc import AsyncIterator, Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest

from crm.entities.registry import REGISTRY, EntityType, FieldSpec

from .conftest import AppConnection
from .tenancy import (
    add_member,
    create_from_template,
    create_org,
    create_user,
    drop_table,
    in_context,
    sign_in,
)

pytestmark = pytest.mark.integration


class Org:
    def __init__(self, org_id: uuid.UUID, slug: str, admin: uuid.UUID) -> None:
        self.id, self.slug, self.admin = org_id, slug, admin

    def url(self, path: str = "") -> str:
        return f"/api/o/{self.slug}/audit-log{path}"


async def _org(owner: AppConnection, role: str = "admin") -> Org:
    slug = f"org-{uuid.uuid4().hex[:10]}"
    org_id = await create_org(owner, "Exempel Granskning AB", slug)
    user = await create_user(owner)
    await add_member(owner, org_id, user, role=role)
    return Org(org_id, slug, user)


@pytest.fixture
async def org(owner_conn: AppConnection, app_conn: AppConnection, client: httpx.AsyncClient):
    value = await _org(owner_conn)
    await sign_in(app_conn, client, value.admin)
    return value


async def _audit(
    owner: AppConnection,
    org: Org,
    action: str,
    at: datetime,
    *,
    actor: uuid.UUID | None = None,
    metadata: dict[str, Any] | None = None,
    target: tuple[str, uuid.UUID] | None = None,
    route: str | None = None,
) -> uuid.UUID:
    async with in_context(owner, org_id=org.id):
        cur = await owner.execute(
            """
            insert into audit_log
                (organization_id, occurred_at, actor_user_id, actor_type, action,
                 target_type, target_id, http_method, route, status_code, metadata)
            values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            returning id
            """,
            (
                org.id,
                at,
                actor,
                "user" if actor else "system",
                action,
                target[0] if target else None,
                target[1] if target else None,
                "PATCH" if route else None,
                route,
                200 if route else None,
                json.dumps(metadata or {}),
            ),
        )
        row = await cur.fetchone()
    assert row is not None
    return row["id"]


async def _set_name(owner: AppConnection, user_id: uuid.UUID, name: str) -> None:
    await owner.execute("update users set display_name = %s where id = %s", (name, user_id))


T0 = datetime(2026, 11, 20, 12, 0, tzinfo=UTC)


async def test_only_owners_and_admins_of_the_org_see_its_log(
    owner_conn: AppConnection, app_conn: AppConnection, client: httpx.AsyncClient
) -> None:
    a, b = await _org(owner_conn), await _org(owner_conn)
    await _audit(owner_conn, a, "org.settings_updated", T0, actor=a.admin)
    await _audit(owner_conn, b, "org.slug_changed", T0, actor=b.admin)

    await sign_in(app_conn, client, a.admin)
    response = await client.get(a.url())
    assert response.status_code == 200
    actions = [item["action"] for item in response.json()["items"]]
    assert actions == ["org.settings_updated"]
    # B's log is not reachable from A's membership.
    assert (await client.get(b.url())).status_code == 404

    for role in ("member", "read_only"):
        user = await create_user(owner_conn)
        await add_member(owner_conn, a.id, user, role=role)
        await sign_in(app_conn, client, user)
        assert (await client.get(a.url())).status_code == 403, role
        assert (await client.post(a.url("/export.csv"), json={})).status_code == 403, role


async def test_filters_combine_and_requests_are_hidden_by_default(
    org: Org, owner_conn: AppConnection, client: httpx.AsyncClient
) -> None:
    other = await create_user(owner_conn)
    await add_member(owner_conn, org.id, other, role="member")
    await _audit(owner_conn, org, "member.invited", T0, actor=org.admin)
    await _audit(owner_conn, org, "member.invited", T0 + timedelta(minutes=1), actor=other)
    await _audit(owner_conn, org, "org.settings_updated", T0 + timedelta(minutes=2), actor=other)
    await _audit(
        owner_conn,
        org,
        "http.request",
        T0 + timedelta(minutes=3),
        actor=other,
        route="/api/o/{org_slug}/settings/{section}",
    )

    async def actions(params: dict[str, Any]) -> list[str]:
        response = await client.get(org.url(), params=params)
        assert response.status_code == 200, response.text
        return [item["action"] for item in response.json()["items"]]

    assert await actions({}) == ["org.settings_updated", "member.invited", "member.invited"]
    assert await actions({"actor": str(other), "actions": ["member.invited"]}) == ["member.invited"]
    assert (await actions({"include_requests": "true", "actor": str(other)}))[0] == "http.request"
    response = await client.get(org.url(), params={"include_requests": "true"})
    request_item = response.json()["items"][0]
    assert request_item["request"] == {
        "method": "PATCH",
        "route": "/api/o/{org_slug}/settings/{section}",
        "status_code": 200,
    }
    assert (await client.get(org.url(), params={"actions": ["no.such"]})).status_code == 422


async def test_dates_are_whole_days_in_the_org_time_zone(
    org: Org, owner_conn: AppConnection, client: httpx.AsyncClient
) -> None:
    # 23:30 UTC on 29 November is 00:30 on 30 November in Stockholm (UTC+1).
    await _audit(
        owner_conn, org, "org.settings_updated", datetime(2026, 11, 29, 23, 30, tzinfo=UTC)
    )

    async def count(params: dict[str, str]) -> int:
        response = await client.get(org.url(), params=params)
        assert response.status_code == 200
        return len(response.json()["items"])

    assert await count({"from": "2026-11-30", "to": "2026-11-30"}) == 1
    assert await count({"to": "2026-11-29"}) == 0
    assert await count({"from": "2026-12-01"}) == 0
    assert (
        await client.get(org.url(), params={"from": "2026-12-02", "to": "2026-12-01"})
    ).status_code == 422


@pytest.fixture
async def items_table(owner_conn: AppConnection) -> AsyncIterator[str]:
    table = f"al_{uuid.uuid4().hex[:8]}"
    await create_from_template(owner_conn, table)
    try:
        yield table
    finally:
        await drop_table(owner_conn, table)


@pytest.fixture
def example_entity(items_table: str, monkeypatch: pytest.MonkeyPatch) -> Iterator[EntityType]:
    entity = EntityType(
        entity_type="example_item",
        table=items_table,
        label_key="entities.organization",
        display_sql="name",
        href_template="/o/{org_slug}/items/{id}",
        fields={"name": FieldSpec("fields.organization.name", "text")},
        soft_deletable=True,
    )
    monkeypatch.setitem(REGISTRY._types, "example_item", entity)
    yield entity


async def _item(owner: AppConnection, org: Org, table: str, name: str) -> uuid.UUID:
    async with in_context(owner, org_id=org.id, user_id=org.admin):
        cur = await owner.execute(
            f"insert into {table} (organization_id, name) values (%s, %s) returning id",  # noqa: S608
            (org.id, name),
        )
        row = await cur.fetchone()
    assert row is not None
    return row["id"]


async def test_record_changes_merge_in_time_order_and_targets_resolve(
    org: Org, owner_conn: AppConnection, client: httpx.AsyncClient, example_entity: EntityType
) -> None:
    table = example_entity.table
    kept = await _item(owner_conn, org, table, "Älvsbyn Exempel AB")
    trashed = await _item(owner_conn, org, table, "Åsele Exempel AB")
    async with in_context(owner_conn, org_id=org.id, user_id=org.admin):
        await owner_conn.execute(
            f"update {table} set name = 'Älvsbyn Exempel Nord AB' where id = %s",  # noqa: S608
            (kept,),
        )
        await owner_conn.execute(
            f"update {table} set deleted_at = now() where id = %s",  # noqa: S608
            (trashed,),
        )
    future = datetime.now(UTC) + timedelta(hours=1)
    gone = uuid.uuid4()
    await _audit(owner_conn, org, "records.exported", future, target=("example_item", kept))
    await _audit(
        owner_conn,
        org,
        "member.handover",
        future - timedelta(seconds=1),
        target=("example_item", gone),
        metadata={"to_user_id": str(org.admin), "record_count": 1},
    )

    response = await client.get(org.url(), params={"include_record_events": "true"})
    assert response.status_code == 200
    items = response.json()["items"]
    stamps = [item["occurred_at"] for item in items]
    assert stamps == sorted(stamps, reverse=True)
    records = [item for item in items if item["kind"] == "record"]
    # Created twice, updated once, deleted once: one row per saved change set.
    assert sorted(r["action"] for r in records if r["target"]["type"] == "example_item") == [
        "created",
        "created",
        "deleted",
        "updated",
    ]
    update = next(r for r in records if r["action"] == "updated")
    assert update["fields"] == [{"field": "name", "label_key": "fields.organization.name"}]
    assert update["target"] == {
        "type": "example_item",
        "id": str(kept),
        "label_key": "entities.organization",
        "name": "Älvsbyn Exempel Nord AB",
        "state": "exists",
        "href": f"/o/{org.slug}/items/{kept}",
    }
    deleted = next(r for r in records if r["action"] == "deleted")
    assert deleted["target"]["state"] == "deleted" and deleted["target"]["href"] is None
    handover = next(i for i in items if i["action"] == "member.handover")
    assert handover["target"]["state"] == "missing"

    without = await client.get(org.url())
    assert all(item["kind"] == "audit" for item in without.json()["items"])


async def test_pages_follow_the_cursor_with_filters_kept(
    org: Org, owner_conn: AppConnection, client: httpx.AsyncClient
) -> None:
    for minute in range(60):
        await _audit(owner_conn, org, "member.invited", T0 + timedelta(minutes=minute))
        await _audit(owner_conn, org, "org.settings_updated", T0 + timedelta(minutes=minute))

    seen: list[str] = []
    cursor: str | None = None
    pages = 0
    while True:
        params: dict[str, Any] = {"actions": ["member.invited"]}
        if cursor:
            params["cursor"] = cursor
        body = (await client.get(org.url(), params=params)).json()
        pages += 1
        seen += [item["id"] for item in body["items"]]
        assert {item["action"] for item in body["items"]} == {"member.invited"}
        cursor = body["next_cursor"]
        if not cursor:
            break
    assert pages == 2 and len(seen) == 60 == len(set(seen))
    assert (await client.get(org.url(), params={"cursor": "nonsense"})).status_code == 400


async def test_export_is_excel_friendly_safe_and_audited(
    org: Org, owner_conn: AppConnection, client: httpx.AsyncClient
) -> None:
    await _set_name(owner_conn, org.admin, "Åsa Ödmark")
    attacker = await create_user(owner_conn)
    await add_member(owner_conn, org.id, attacker, role="member")
    await _set_name(owner_conn, attacker, '=HYPERLINK("https://example.com")')
    await _audit(
        owner_conn,
        org,
        "member.invited",
        datetime(2026, 11, 29, 23, 30, tzinfo=UTC),
        actor=attacker,
        metadata={"note": '=HYPERLINK("https://example.com")'},
    )
    await _audit(owner_conn, org, "org.settings_updated", T0, actor=org.admin)

    response = await client.post(
        org.url("/export.csv"),
        json={"from": "2026-11-01", "actions": [], "include_requests": False},
    )
    assert response.status_code == 200, response.text
    assert response.headers["content-type"].startswith("text/csv")
    assert response.headers["x-crm-export-truncated"] == "false"
    raw = response.content
    assert raw.startswith("﻿".encode())
    text = raw.decode("utf-8-sig")
    rows = list(csv.reader(io.StringIO(text), delimiter=";"))
    assert rows[0][:5] == ["occurred_at", "actor", "actor_type", "actor_status", "action"]
    by_action = {row[4]: row for row in rows[1:]}
    invited = by_action["member.invited"]
    assert invited[0] == "2026-11-30 00:30:00"  # organization time zone
    assert invited[1] == '\'=HYPERLINK("https://example.com")'
    assert json.loads(invited[-1]) == {"note": '=HYPERLINK("https://example.com")'}
    assert by_action["org.settings_updated"][1] == "Åsa Ödmark"

    async with in_context(owner_conn, org_id=org.id):
        cur = await owner_conn.execute(
            "select actor_user_id, metadata from audit_log"
            " where organization_id = %s and action = 'audit.exported'",
            (org.id,),
        )
        exported = await cur.fetchall()
    assert len(exported) == 1
    assert exported[0]["actor_user_id"] == org.admin
    assert exported[0]["metadata"]["row_count"] == 2
    assert exported[0]["metadata"]["filter"]["from"] == "2026-11-01"
