"""Tenant isolation of the public API (#135), per resource, as crm_app (the app's own
role, no BYPASSRLS): organization A's key gets 404 for every id of organization B, and
its lists return only A's rows. Both organizations have records with the same names, so a
leak by name shows too. Organization B's admins cannot see or revoke A's keys."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import httpx
import pytest
from fastapi import FastAPI
from psycopg import sql

from crm.public_api.resources import RESOURCES
from crm.tenant.tx import integration_tx
from integration.conftest import AppConnection
from integration.tenancy import add_member, create_user, in_context

from .conftest import ClientFactory
from .fixtures import IsolationFixtures

pytestmark = pytest.mark.integration

# Resource -> the isolation builder whose record it reads.
BUILDER = {
    "companies": "company",
    "people": "person",
    "deals": "deal",
    "notes": "note",
    "tasks": "task",
    "quotes": "quote",
}


@asynccontextmanager
async def key_client(app: FastAPI, key: str) -> AsyncIterator[httpx.AsyncClient]:
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://api.test",
        headers={"Authorization": f"Bearer {key}"},
    ) as client:
        yield client


def test_every_resource_is_covered() -> None:
    assert {r.name for r in RESOURCES} == set(BUILDER)


async def test_the_app_connects_without_bypassrls(app_conn: AppConnection) -> None:
    cur = await app_conn.execute(
        "select rolsuper, rolbypassrls from pg_roles where rolname = current_user"
    )
    role = await cur.fetchone()
    assert role is not None and (role["rolsuper"], role["rolbypassrls"]) == (False, False)


@pytest.mark.parametrize("resource", sorted(BUILDER))
async def test_another_organizations_ids_are_not_found(
    app: FastAPI, iso: IsolationFixtures, resource: str
) -> None:
    theirs = getattr(iso.b, BUILDER[resource]).id
    ours = getattr(iso.a, BUILDER[resource]).id

    async with key_client(app, iso.a.api_key.key) as client:
        for suffix in ("", "/history"):
            for include_deleted in ("false", "true"):
                response = await client.get(
                    f"/api/v1/{resource}/{theirs}{suffix}",
                    params={"include_deleted": include_deleted},
                )
                assert response.status_code == 404, (resource, suffix)
                assert response.json()["error"]["code"] == "not_found"
                assert str(theirs) not in response.text
        # The same request with A's own id works: the 404 is about the organization.
        assert (await client.get(f"/api/v1/{resource}/{ours}")).status_code == 200
        assert (await client.get(f"/api/v1/{resource}/{ours}/history")).status_code == 200


@pytest.mark.parametrize("resource", sorted(BUILDER))
async def test_lists_return_only_the_keys_organization(
    app: FastAPI, iso: IsolationFixtures, owner_conn: AppConnection, resource: str
) -> None:
    async with in_context(owner_conn, org_id=iso.b.org_id):
        # One of B's records in the Papperskorg too: include_deleted must not reach it.
        await owner_conn.execute(
            f"update {resource} set deleted_at = now() where organization_id = %s and id = %s",  # noqa: S608
            (iso.b.org_id, getattr(iso.b, BUILDER[resource]).id),
        )
    foreign = iso.b.identifiers()

    async with key_client(app, iso.a.api_key.key) as client:
        seen: list[dict] = []
        for include_deleted in ("false", "true"):
            cursor = None
            while True:
                params = {"limit": "2", "include_deleted": include_deleted}
                if cursor:
                    params["cursor"] = cursor
                response = await client.get(f"/api/v1/{resource}", params=params)
                assert response.status_code == 200
                assert not [i for i in foreign if i in response.text], resource
                body = response.json()
                seen += body["data"]
                cursor = body["next_cursor"]
                if not cursor:
                    break
    assert str(getattr(iso.a, BUILDER[resource]).id) in {row["id"] for row in seen}


@pytest.mark.parametrize("resource", sorted(BUILDER))
async def test_rls_alone_hides_b_in_a_keys_transaction(
    app: FastAPI, iso: IsolationFixtures, resource: str
) -> None:
    """Even a query that forgot its organization filter finds none of B's rows in the
    transaction a key of A gets: app.org_id is A, and crm_app cannot bypass RLS."""
    theirs = getattr(iso.b, BUILDER[resource]).id

    async with integration_tx(app.state.db, iso.a.org_id) as conn:
        cur = await conn.execute(
            sql.SQL("select id from {} where id = %s").format(sql.Identifier(resource)),
            (theirs,),
        )
        assert await cur.fetchone() is None
        cur = await conn.execute(
            "select count(*) as n from record_events where entity_id = %s", (theirs,)
        )
        row = await cur.fetchone()
        assert row is not None and row["n"] == 0


async def test_b_admins_cannot_see_or_revoke_a_keys(
    app: FastAPI,
    iso: IsolationFixtures,
    owner_conn: AppConnection,
    client_as: ClientFactory,
) -> None:
    b_admin = await create_user(owner_conn)
    await add_member(owner_conn, iso.b.org_id, b_admin, role="admin")
    client = await client_as(b_admin)
    client.headers["Origin"] = app.state.settings.app_base_url
    a_key = iso.a.api_key

    listed = await client.get(f"/api/o/{iso.b.slug}/settings/api-keys")
    revoke_in_b = await client.post(f"/api/o/{iso.b.slug}/settings/api-keys/{a_key.id}/revoke")
    rename_in_b = await client.patch(
        f"/api/o/{iso.b.slug}/settings/api-keys/{a_key.id}", json={"name": "Min nu"}
    )
    in_a = f"/api/o/{iso.a.slug}/settings/api-keys"
    list_in_a = await client.get(in_a)
    revoke_in_a = await client.post(f"{in_a}/{a_key.id}/revoke")

    assert listed.status_code == 200
    assert str(a_key.id) not in listed.text
    assert [k["id"] for k in listed.json()["api_keys"]] == [str(iso.b.api_key.id)]
    assert (revoke_in_b.status_code, rename_in_b.status_code) == (404, 404)
    assert (list_in_a.status_code, revoke_in_a.status_code) == (404, 404)
    async with in_context(owner_conn, org_id=iso.a.org_id):
        cur = await owner_conn.execute(
            "select name, revoked_at from api_keys where id = %s", (a_key.id,)
        )
        row = await cur.fetchone()
    assert row is not None and (row["name"], row["revoked_at"]) == ("Hemsidan", None)
    async with key_client(app, a_key.key) as api:
        assert (await api.get("/api/v1/companies")).status_code == 200
