"""The record timeline API (#22) against the real history trigger and record_events."""

import json
import uuid
from collections.abc import AsyncIterator, Iterator
from datetime import datetime, timedelta
from typing import Any

import httpx
import pytest

from crm.entities.registry import REGISTRY, EntityType, FieldSpec
from crm.timeline.sources import SourceQuery, TimelineItem, register_timeline_source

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

_tx = iter(range(9_000_000, 99_999_999))


class Org:
    def __init__(self, org_id: uuid.UUID, slug: str, user: uuid.UUID) -> None:
        self.id, self.slug, self.user = org_id, slug, user


async def _org(owner: AppConnection, role: str = "member") -> Org:
    slug = f"org-{uuid.uuid4().hex[:10]}"
    org_id = await create_org(owner, "Exempel Tidslinje AB", slug)
    user = await create_user(owner)
    await add_member(owner, org_id, user, role=role)
    return Org(org_id, slug, user)


@pytest.fixture
async def org(owner_conn: AppConnection, app_conn: AppConnection, client: httpx.AsyncClient):
    value = await _org(owner_conn)
    await sign_in(app_conn, client, value.user)
    return value


@pytest.fixture
async def items_table(owner_conn: AppConnection) -> AsyncIterator[str]:
    table = f"tl_{uuid.uuid4().hex[:8]}"
    await create_from_template(owner_conn, table)
    try:
        yield table
    finally:
        await drop_table(owner_conn, table)


@pytest.fixture
def example_entity(items_table: str, monkeypatch: pytest.MonkeyPatch) -> Iterator[EntityType]:
    """`example_item` (the template's entity type) registered for this test only."""
    entity = EntityType(
        entity_type="example_item",
        table=items_table,
        label_key="entities.organization",
        display_sql="name",
        href_template="/o/{org_slug}/items/{id}",
        fields={
            "name": FieldSpec("fields.organization.name", "text"),
            "created_by_user_id": FieldSpec("fields.membership.user", "user"),
        },
    )
    monkeypatch.setitem(REGISTRY._types, "example_item", entity)
    yield entity


async def _create_item(owner: AppConnection, org: Org, table: str, name: str) -> uuid.UUID:
    async with in_context(owner, org_id=org.id, user_id=org.user):
        cur = await owner.execute(
            f"insert into {table} (organization_id, name) values (%s, %s) returning id",  # noqa: S608
            (org.id, name),
        )
        row = await cur.fetchone()
    assert row is not None
    return row["id"]


async def _event(
    owner: AppConnection,
    org: Org,
    entity_id: uuid.UUID,
    at: datetime,
    action: str = "updated",
    field: str | None = None,
    old: Any = None,
    new: Any = None,
    *,
    actor: uuid.UUID | None = None,
    actor_type: str = "user",
    source: str = "ui",
    tx: int | None = None,
) -> uuid.UUID:
    """A synthetic record_events row at a chosen time (the trigger always uses now())."""
    async with in_context(owner, org_id=org.id):
        cur = await owner.execute(
            """
            insert into record_events
                (organization_id, entity_type, entity_id, action, field, old_value, new_value,
                 actor_type, actor_user_id, source, tx_id, occurred_at)
            values (%s, 'example_item', %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            returning id
            """,
            (
                org.id,
                entity_id,
                action,
                field,
                None if old is None else json.dumps(old),
                None if new is None else json.dumps(new),
                actor_type,
                actor if actor_type == "user" else None,
                source,
                tx if tx is not None else next(_tx),
                at,
            ),
        )
        row = await cur.fetchone()
    assert row is not None
    return row["id"]


async def _now(owner: AppConnection) -> datetime:
    cur = await owner.execute("select now() as now")
    row = await cur.fetchone()
    assert row is not None
    return row["now"]


def _url(org: Org, entity_type: str, entity_id: uuid.UUID) -> str:
    return f"/api/o/{org.slug}/timeline/{entity_type}/{entity_id}"


async def test_create_merged_updates_delete_restore_gives_five_items(
    client: httpx.AsyncClient, owner_conn: AppConnection, org: Org, example_entity: EntityType
) -> None:
    item = await _create_item(owner_conn, org, example_entity.table, "Exempel")
    t0 = await _now(owner_conn)
    u = org.user
    await _event(
        owner_conn,
        org,
        item,
        t0 + timedelta(minutes=1),
        field="name",
        old="Exempel",
        new="Demo",
        actor=u,
    )
    await _event(
        owner_conn,
        org,
        item,
        t0 + timedelta(minutes=5),
        field="name",
        old="Demo",
        new="Demo AB",
        actor=u,
    )
    await _event(
        owner_conn,
        org,
        item,
        t0 + timedelta(minutes=20),
        field="name",
        old="Demo AB",
        new="Demo 2 AB",
        actor=u,
    )
    await _event(owner_conn, org, item, t0 + timedelta(minutes=25), "deleted", actor=u)
    await _event(owner_conn, org, item, t0 + timedelta(minutes=30), "restored", actor=u)

    response = await client.get(_url(org, "example_item", item))

    assert response.status_code == 200
    body = response.json()
    assert [i["payload"]["action"] for i in body["items"]] == [
        "restored",
        "deleted",
        "updated",
        "updated",
        "created",
    ]
    merged = body["items"][3]
    assert merged["payload"]["changes"] == [{"field": "name", "old": "Exempel", "new": "Demo AB"}]
    assert merged["payload"]["event_count"] == 2
    assert body["items"][2]["payload"]["changes"] == [
        {"field": "name", "old": "Demo AB", "new": "Demo 2 AB"}
    ]
    assert body["items"][0]["actor"] == {
        "type": "user",
        "user_id": str(u),
        "name": "Test Person",
        "inactive": False,
        "unknown": False,
        "integration": None,
    }
    assert body["next_cursor"] is None


async def test_pages_have_no_duplicates_or_gaps_with_identical_timestamps(
    client: httpx.AsyncClient, owner_conn: AppConnection, org: Org, example_entity: EntityType
) -> None:
    item = await _create_item(owner_conn, org, example_entity.table, "Många händelser")
    t0 = await _now(owner_conn)
    expected = set()
    for i in range(130):
        # Blocks of ten events share one timestamp.
        at = t0 + timedelta(minutes=1 + i // 10)
        expected.add(
            str(
                await _event(
                    owner_conn, org, item, at, "deleted" if i % 2 else "restored", actor=org.user
                )
            )
        )

    seen: list[str] = []
    cursor = None
    pages = 0
    while True:
        params = {"limit": "50", **({"cursor": cursor} if cursor else {})}
        body = (await client.get(_url(org, "example_item", item), params=params)).json()
        seen += [i["id"] for i in body["items"]]
        pages += 1
        cursor = body["next_cursor"]
        if not cursor:
            break

    assert pages == 3
    assert len(seen) == len(set(seen)) == 131  # 130 events + "created"
    assert expected <= set(seen)


async def test_a_registered_source_is_interleaved_by_time(
    client: httpx.AsyncClient, owner_conn: AppConnection, org: Org, example_entity: EntityType
) -> None:
    item = await _create_item(owner_conn, org, example_entity.table, "Med anteckningar")
    t0 = await _now(owner_conn)
    await _event(owner_conn, org, item, t0 + timedelta(minutes=30), "deleted", actor=org.user)
    note_id = uuid.uuid4()

    async def notes(query: SourceQuery) -> list[TimelineItem]:
        assert query.entity_id == item and query.organization_id == org.id
        return [
            TimelineItem(
                kind="fixture_note",
                id=note_id,
                occurred_at=t0 + timedelta(minutes=10),
                actor_type="user",
                actor_user_id=org.user,
                source="ui",
                payload={"text": "Ringde och bokade demo"},
            )
        ]

    unregister = register_timeline_source("fixture_note", notes)
    try:
        body = (await client.get(_url(org, "example_item", item))).json()
    finally:
        unregister()

    assert [i["kind"] for i in body["items"]] == ["history", "fixture_note", "history"]
    assert body["items"][1]["payload"] == {"text": "Ringde och bokade demo"}
    assert body["items"][1]["actor"]["name"] == "Test Person"


async def test_actor_and_user_field_names_are_resolved(
    client: httpx.AsyncClient, owner_conn: AppConnection, org: Org, example_entity: EntityType
) -> None:
    item = await _create_item(owner_conn, org, example_entity.table, "Aktörer")
    t0 = await _now(owner_conn)
    former = await create_user(owner_conn)
    await add_member(owner_conn, org.id, former, status="deactivated")
    gone = uuid.uuid4()  # a user id that no longer exists (erased)
    await _event(
        owner_conn,
        org,
        item,
        t0 + timedelta(minutes=1),
        "deleted",
        actor_type="system",
        source="system",
    )
    await _event(owner_conn, org, item, t0 + timedelta(minutes=2), "restored", actor=former)
    await _event(owner_conn, org, item, t0 + timedelta(minutes=3), "deleted", actor=gone)
    await _event(
        owner_conn, org, item, t0 + timedelta(minutes=4),
        field="created_by_user_id", old=str(former), new=str(org.user), actor=org.user,
    )  # fmt: skip

    body = (await client.get(_url(org, "example_item", item))).json()
    actors = [i["actor"] for i in body["items"]]

    assert actors[1] == {
        "type": "user",
        "user_id": str(gone),
        "name": None,
        "inactive": True,
        "unknown": True,
        "integration": None,
    }
    assert actors[2]["inactive"] is True and actors[2]["name"] == "Test Person"
    assert actors[3] == {
        "type": "system",
        "user_id": None,
        "name": None,
        "inactive": False,
        "unknown": False,
        "integration": None,
    }
    assert body["users"][str(former)]["inactive"] is True
    assert body["users"][str(org.user)] == {
        "name": "Test Person",
        "inactive": False,
        "unknown": False,
    }


async def test_another_organizations_record_is_not_found(
    client: httpx.AsyncClient, owner_conn: AppConnection, org: Org, example_entity: EntityType
) -> None:
    other = await _org(owner_conn)
    their_item = await _create_item(owner_conn, other, example_entity.table, "Deras")

    their_org = await client.get(_url(org, "organization", other.id))
    their_record = await client.get(_url(org, "example_item", their_item))
    via_their_slug = await client.get(_url(other, "organization", other.id))

    assert their_org.status_code == their_record.status_code == via_their_slug.status_code == 404


async def test_read_only_member_sees_the_organization_timeline(
    client: httpx.AsyncClient, owner_conn: AppConnection, app_conn: AppConnection
) -> None:
    reader = await _org(owner_conn, role="read_only")
    await sign_in(app_conn, client, reader.user)

    response = await client.get(_url(reader, "organization", reader.id))

    assert response.status_code == 200
    created = response.json()["items"][-1]
    assert created["payload"]["action"] == "created"
    assert created["actor"]["type"] == "system"


async def test_unknown_type_bad_cursor_and_limits(client: httpx.AsyncClient, org: Org) -> None:
    assert (await client.get(_url(org, "spaceship", org.id))).status_code == 404
    bad = await client.get(_url(org, "organization", org.id), params={"cursor": "not-a-cursor"})
    assert bad.status_code == 400 and bad.json()["error"]["code"] == "invalid_cursor"
    assert (
        await client.get(_url(org, "organization", org.id), params={"limit": "0"})
    ).status_code == 422
    assert (
        await client.get(_url(org, "organization", org.id), params={"limit": "101"})
    ).status_code == 422


async def test_meta_entities(client: httpx.AsyncClient, org: Org) -> None:
    response = await client.get(f"/api/o/{org.slug}/meta/entities")

    assert response.status_code == 200
    by_type = {e["entity_type"]: e for e in response.json()["entities"]}
    organization = by_type["organization"]
    assert organization["definite_key"] == "entities.organization.definite"
    assert organization["fields"]["kind"] == {
        "type": "select",
        "label_key": "fields.organization.kind.label",
        "options": {
            "company": "fields.organization.kind.company",
            "association": "fields.organization.kind.association",
            "other": "fields.organization.kind.other",
        },
        "org_options": None,
    }
    assert by_type["membership"]["fields"]["user_id"]["type"] == "user"
