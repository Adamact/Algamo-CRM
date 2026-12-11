"""Organization isolation of the public write API (#136), per resource, as the app role
(crm_app, no BYPASSRLS) through the real app:

- organization A's key changing, deleting or restoring B's records gets 404 and B's
  record stays exactly as it was;
- a body naming B's records (a company, a contact, a stage, an owner, a link) gets 422
  and nothing is created or linked;
- A's idempotency keys are invisible to B: the same key in B is a new request, and B's
  context sees none of A's rows."""

import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any

import httpx
import pytest
from fastapi import FastAPI

from crm.core.db import Database

from .conftest import AppConnection, HarnessDatabase
from .tenancy import in_context
from .test_members import Org
from .test_public_api_read import api
from .test_public_api_write import CHANGES, RESOURCES, body_for, created, make_key, seeded_org

pytestmark = pytest.mark.integration


@dataclass(frozen=True)
class Side:
    org: Org
    key: str


@dataclass(frozen=True)
class Two:
    a: Side
    b: Side


@pytest.fixture
async def two(owner_conn: AppConnection, test_database: HarnessDatabase) -> AsyncIterator[Two]:
    db = Database(test_database.app_url, max_size=2)
    await db.open()
    try:
        sides = []
        # The same names in both organizations, so a leak would show.
        for name in ("Testbolaget A", "Testbolaget B"):
            org = await seeded_org(owner_conn, db, name)
            key, _ = await make_key(owner_conn, org, "Synk", ["read", "write"])
            sides.append(Side(org, key.key))
        yield Two(*sides)
    finally:
        await db.close()


async def snapshot(client: httpx.AsyncClient, resource: str, record_id: str) -> dict[str, Any]:
    response = await client.get(
        f"/api/v1/{resource}/{record_id}", params={"include_deleted": "true"}
    )
    assert response.status_code == 200
    data: dict[str, Any] = response.json()["data"]
    return data


async def total(owner: AppConnection, org: Org, table: str) -> int:
    async with in_context(owner, org_id=org.id):
        cur = await owner.execute(
            f"select count(*) as n from {table} where organization_id = %s",  # noqa: S608
            (org.id,),
        )
        row = await cur.fetchone()
    assert row is not None
    return int(row["n"])


@pytest.mark.parametrize("resource", RESOURCES)
async def test_another_organizations_records_cannot_be_changed(
    app: FastAPI, two: Two, resource: str
) -> None:
    async with api(app, two.b.key) as b:
        live = await created(b, resource)
        trashed = await created(b, resource)
        assert (await b.delete(f"/api/v1/{resource}/{trashed['id']}")).status_code == 204
        before = [await snapshot(b, resource, r["id"]) for r in (live, trashed)]

    async with api(app, two.a.key) as a:
        live_path = f"/api/v1/{resource}/{live['id']}"
        responses = [
            await a.patch(live_path, json=CHANGES[resource][0]),
            await a.patch(live_path, json=CHANGES[resource][0], headers={"If-Match": "*"}),
            await a.delete(live_path),
            await a.post(f"{live_path}/restore"),
            await a.post(f"/api/v1/{resource}/{trashed['id']}/restore"),
            await a.get(live_path),
        ]

    assert [r.status_code for r in responses] == [404] * 6
    assert {r.json()["error"]["code"] for r in responses} == {"not_found"}
    for response in responses:
        assert live["id"] not in response.text
    async with api(app, two.b.key) as b:
        after = [await snapshot(b, resource, r["id"]) for r in (live, trashed)]
    assert after == before


async def b_records(app: FastAPI, owner: AppConnection, two: Two) -> dict[str, str]:
    async with api(app, two.b.key) as b:
        company = await created(b, "companies")
        person = await created(b, "people")
        deal = await created(b, "deals")
    async with in_context(owner, org_id=two.b.org.id):
        cur = await owner.execute(
            "select id from pipeline_stages where organization_id = %s limit 1", (two.b.org.id,)
        )
        stage = await cur.fetchone()
    assert stage is not None
    return {
        "company": company["id"],
        "person": person["id"],
        "deal": deal["id"],
        "stage": str(stage["id"]),
        "member": str(two.b.org.member),
    }


def _link(entity: str, record_id: str) -> list[dict[str, str]]:
    return [{"entity_type": entity, "record_id": record_id}]


# (resource, body fields naming B's records), on create.
FOREIGN_CREATES: list[tuple[str, str, dict[str, Any]]] = [
    ("companies", "owner", {"owner_user_id": "{member}"}),
    ("people", "company", {"company_id": "{company}"}),
    ("people", "owner", {"owner_user_id": "{member}"}),
    ("deals", "company", {"company_id": "{company}"}),
    ("deals", "contact", {"primary_contact_id": "{person}"}),
    ("deals", "stage", {"stage_id": "{stage}"}),
    ("deals", "owner", {"owner_user_id": "{member}"}),
    ("notes", "company link", {"links": _link("company", "{company}")}),
    ("notes", "deal link", {"links": _link("deal", "{deal}")}),
    ("tasks", "person link", {"links": _link("person", "{person}")}),
    ("tasks", "assignee", {"assignee_user_id": "{member}"}),
    ("quotes", "deal", {"deal_id": "{deal}"}),
    ("quotes", "contact", {"contact_person_id": "{person}"}),
    ("quotes", "owner", {"owner_user_id": "{member}"}),
]


def _fill(value: Any, ids: dict[str, str]) -> Any:
    if isinstance(value, str):
        return value.format(**ids)
    if isinstance(value, list):
        return [_fill(v, ids) for v in value]
    if isinstance(value, dict):
        return {k: _fill(v, ids) for k, v in value.items()}
    return value


@pytest.mark.parametrize(
    ("resource", "fields"),
    [(resource, fields) for resource, _, fields in FOREIGN_CREATES],
    ids=[f"{resource}-{name}" for resource, name, _ in FOREIGN_CREATES],
)
async def test_a_body_naming_another_organizations_record_gets_422(
    app: FastAPI, owner_conn: AppConnection, two: Two, resource: str, fields: dict[str, Any]
) -> None:
    ids = await b_records(app, owner_conn, two)
    table = "people" if resource == "people" else resource
    async with api(app, two.a.key) as a:
        body = {**await body_for(a, resource), **_fill(fields, ids)}
        before = await total(owner_conn, two.a.org, table)
        response = await a.post(f"/api/v1/{resource}", json=body)

    assert response.status_code == 422, response.text
    assert await total(owner_conn, two.a.org, table) == before
    for foreign in ids.values():
        assert foreign not in response.text


@pytest.mark.parametrize(
    ("resource", "fields"),
    [
        ("people", {"company_id": "{company}"}),
        ("deals", {"primary_contact_id": "{person}"}),
        ("deals", {"stage_id": "{stage}"}),
        ("companies", {"owner_user_id": "{member}"}),
        ("tasks", {"assignee_user_id": "{member}"}),
        ("quotes", {"contact_person_id": "{person}"}),
        ("quotes", {"owner_user_id": "{member}"}),
    ],
)
async def test_a_change_naming_another_organizations_record_gets_422(
    app: FastAPI, owner_conn: AppConnection, two: Two, resource: str, fields: dict[str, Any]
) -> None:
    ids = await b_records(app, owner_conn, two)
    async with api(app, two.a.key) as a:
        record = await created(a, resource)
        response = await a.patch(f"/api/v1/{resource}/{record['id']}", json=_fill(fields, ids))
        after = await snapshot(a, resource, record["id"])

    assert response.status_code == 422, response.text
    assert after == record


async def test_idempotency_keys_of_one_organization_are_invisible_to_another(
    app: FastAPI, app_conn: AppConnection, two: Two
) -> None:
    headers = {"Idempotency-Key": "samma-nyckel"}
    async with api(app, two.a.key) as a, api(app, two.b.key) as b:
        in_a = await a.post("/api/v1/deals", json={"name": "Sponsring"}, headers=headers)
        in_b = await b.post("/api/v1/deals", json={"name": "Sponsring"}, headers=headers)

    assert (in_a.status_code, in_b.status_code) == (201, 201)
    assert "idempotent-replayed" not in in_b.headers
    assert in_a.json()["data"]["id"] != in_b.json()["data"]["id"]
    # As crm_app in B's context, A's row does not exist; there is exactly B's own.
    async with in_context(app_conn, org_id=two.b.org.id) as conn:
        cur = await conn.execute("select organization_id from api_idempotency_keys")
        rows = await cur.fetchall()
    assert [r["organization_id"] for r in rows] == [two.b.org.id]


async def test_an_unknown_id_is_treated_like_another_organizations(app: FastAPI, two: Two) -> None:
    unknown = uuid.uuid4()
    async with api(app, two.a.key) as a:
        responses = [
            await a.patch(f"/api/v1/companies/{unknown}", json={"city": "Umeå"}),
            await a.delete(f"/api/v1/companies/{unknown}"),
            await a.post(f"/api/v1/companies/{unknown}/restore"),
        ]

    assert [r.status_code for r in responses] == [404, 404, 404]
