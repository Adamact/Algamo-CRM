"""Inline edits from the record table and record pages (#39): the same PATCH services as
the forms, so history, validation, conflicts and isolation are identical."""

from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any

import httpx
import pytest

from crm.core.db import Database
from crm.kunder.templates import seed_kunder_defaults
from crm.tenant.tx import system_tx
from integration.conftest import AppConnection, HarnessDatabase
from integration.tenancy import in_context
from integration.test_members import Org, as_user, make_org

pytestmark = pytest.mark.integration

NBSP = "\N{NO-BREAK SPACE}"


@dataclass(frozen=True)
class World:
    a: Org
    b: Org


@pytest.fixture
async def world(owner_conn: AppConnection, test_database: HarnessDatabase) -> AsyncIterator[World]:
    a = await make_org(owner_conn, "Inline A AB")
    b = await make_org(owner_conn, "Inline B AB")
    db = Database(test_database.app_url, max_size=1)
    await db.open()
    try:
        for org in (a, b):
            async with system_tx(db, org.id) as conn:
                await seed_kunder_defaults(conn, org.id, "sales_b2b")
    finally:
        await db.close()
    yield World(a, b)


async def create(client: httpx.AsyncClient, org: Org, kind: str) -> dict[str, Any]:
    path, body = {
        "company": ("companies", {"name": "Inline AB"}),
        "person": ("people", {"first_name": "Åsa", "emails": [{"email": "asa@inline.test"}]}),
        "deal": ("deals", {"name": "Inline-affär"}),
    }[kind]
    response = await client.post(f"/api/o/{org.slug}/{path}", json=body)
    assert response.status_code == 201, response.text
    return response.json()[kind]


def change(field: str, expected: Any, value: Any) -> dict[str, Any]:
    return {"changes": [{"field": field, "expected": expected, "value": value}]}


async def test_an_inline_status_edit_writes_the_same_history_as_the_form(
    client: httpx.AsyncClient, owner_conn: AppConnection, app_conn: AppConnection, world: World
) -> None:
    await as_user(app_conn, client, world.a.member)
    company = await create(client, world.a, "company")

    response = await client.patch(
        f"/api/o/{world.a.slug}/companies/{company['id']}",
        json=change("status", "lead", "customer"),
    )

    assert response.json()["company"]["status"] == "customer"
    async with in_context(owner_conn, org_id=world.a.id):
        cur = await owner_conn.execute(
            "select old_value, new_value, actor_type, actor_user_id, source from record_events"
            " where entity_id = %s and field = 'status'",
            (company["id"],),
        )
        assert [dict(r) for r in await cur.fetchall()] == [
            {
                "old_value": "lead",
                "new_value": "customer",
                "actor_type": "user",
                "actor_user_id": world.a.member,
                "source": "ui",
            }
        ]


async def test_invalid_values_are_rejected_and_nothing_is_saved(
    client: httpx.AsyncClient, app_conn: AppConnection, world: World
) -> None:
    await as_user(app_conn, client, world.a.member)
    company = await create(client, world.a, "company")
    person = await create(client, world.a, "person")
    url = f"/api/o/{world.a.slug}"

    bad_orgnr = await client.patch(
        f"{url}/companies/{company['id']}", json=change("org_number", None, "123456-7890")
    )
    bad_email = await client.patch(
        f"{url}/people/{person['id']}/emails/{person['emails'][0]['id']}", json={"email": "trasig"}
    )

    assert bad_orgnr.json()["error"]["field"] == "org_number"
    assert bad_email.json()["error"]["field"] == "email"
    shown = (await client.get(f"{url}/companies/{company['id']}")).json()["company"]
    assert shown["org_number"] is None
    emails = (await client.get(f"{url}/people/{person['id']}")).json()["person"]["emails"]
    assert emails[0]["email"] == "asa@inline.test"


async def test_different_fields_both_save_and_the_same_field_conflicts(
    client: httpx.AsyncClient, app_conn: AppConnection, world: World
) -> None:
    await as_user(app_conn, client, world.a.member)
    company = await create(client, world.a, "company")
    url = f"/api/o/{world.a.slug}/companies/{company['id']}"

    first = await client.patch(url, json=change("city", None, "Umeå"))
    second = await client.patch(url, json=change("domain", None, "inline.test"))
    stale = await client.patch(url, json=change("city", None, "Luleå"))

    assert (first.status_code, second.status_code) == (200, 200)
    assert (stale.status_code, stale.json()["error"]["code"]) == (409, "record_conflict")
    assert stale.json()["error"]["current_value"] == "Umeå"
    assert stale.json()["error"]["changed_by"]


async def test_a_money_cell_stores_ore(
    client: httpx.AsyncClient, app_conn: AppConnection, world: World
) -> None:
    await as_user(app_conn, client, world.a.member)
    deal = await create(client, world.a, "deal")

    response = await client.patch(
        f"/api/o/{world.a.slug}/deals/{deal['id']}", json=change("amount", None, f"1{NBSP}990,50")
    )

    assert response.json()["deal"]["amount_minor"] == 199050


@pytest.mark.parametrize(
    ("kind", "path", "field", "value"),
    [
        ("company", "companies", "city", "Umeå"),
        ("person", "people", "job_title", "VD"),
        ("deal", "deals", "description", "x"),
    ],
)
async def test_readers_get_403_and_other_orgs_404(
    client: httpx.AsyncClient,
    app_conn: AppConnection,
    world: World,
    kind: str,
    path: str,
    field: str,
    value: str,
) -> None:
    await as_user(app_conn, client, world.a.member)
    record = await create(client, world.a, kind)
    body = change(field, None, value)

    await as_user(app_conn, client, world.a.reader)
    forged = await client.patch(f"/api/o/{world.a.slug}/{path}/{record['id']}", json=body)
    await as_user(app_conn, client, world.b.member)
    elsewhere = await client.patch(f"/api/o/{world.b.slug}/{path}/{record['id']}", json=body)
    page = await client.get(f"/api/o/{world.b.slug}/{path}/{record['id']}")

    assert (forged.status_code, elsewhere.status_code, page.status_code) == (403, 404, 404)


async def test_a_deleted_record_still_opens_with_who_did_what(
    client: httpx.AsyncClient, app_conn: AppConnection, world: World
) -> None:
    await as_user(app_conn, client, world.a.member)
    company = await create(client, world.a, "company")
    url = f"/api/o/{world.a.slug}/companies/{company['id']}"
    await client.delete(url)

    shown = (await client.get(url)).json()["company"]

    assert shown["deleted_at"] is not None
    assert shown["created_by"] and shown["created_by"] == shown["updated_by"]
