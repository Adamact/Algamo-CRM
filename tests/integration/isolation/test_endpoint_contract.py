"""Every org endpoint, called by organization A with organization B's ids, gives 404 (403
for permission-gated writes) and leaves B untouched; read_only gets 403 on every endpoint
it lacks the permission for; list endpoints never return B's rows (R3)."""

import uuid
from collections.abc import AsyncIterator
from typing import Any

import pytest
from fastapi import FastAPI
from psycopg import sql

from crm.auth.permissions import MATRIX
from crm.tenant.context import OrgContextDep
from crm.tenant.endpoints import NO_RECORD_INPUT, OrgEndpoint, iter_org_endpoints, org_endpoint
from crm.tenant.routing import org_router
from crm.tenant.tx import org_tx
from integration.conftest import AppConnection

from .conftest import ClientFactory
from .contract import check_cross_org, check_role
from .fixtures import IsolationFixtures

pytestmark = pytest.mark.integration


def _endpoints(app: FastAPI) -> list[tuple[str, OrgEndpoint]]:
    found = []
    for route, meta in iter_org_endpoints(app):
        assert meta is not None, f"{route.path} is under /api/o/ but not declared with org_endpoint"
        found.append((route.path, meta))
    return found


def test_every_org_endpoint_has_a_fixture_or_a_reasoned_opt_out(app: FastAPI) -> None:
    endpoints = _endpoints(app)
    fixtures = [m for _, m in endpoints if callable(m.isolation)]
    opt_outs = [m for _, m in endpoints if m.isolation == NO_RECORD_INPUT]
    for path, meta in endpoints:
        assert callable(meta.isolation) or (
            meta.isolation == NO_RECORD_INPUT and meta.reason and meta.reason.strip()
        ), f"{meta.method} {path}: needs an isolation fixture or NO_RECORD_INPUT with a reason"
    print(
        f"\nisolation contract: {len(endpoints)} org endpoints, {len(fixtures)} with fixtures,"
        f" {len(opt_outs)} opted out (no record input)"
    )
    assert endpoints, "no org endpoints found: is the registry walk broken?"


async def test_another_organizations_ids_never_reach_it(
    app: FastAPI, iso: IsolationFixtures, client_as: ClientFactory, owner_conn: AppConnection
) -> None:
    client = await client_as(iso.users["a_member"])
    problems: list[str] = []
    for path, meta in _endpoints(app):
        if callable(meta.isolation):
            problems += await check_cross_org(
                client=client, owner=owner_conn, route_path=path, meta=meta, fixtures=iso
            )
    assert problems == []


async def test_read_only_gets_403_on_every_endpoint_it_may_not_use(
    app: FastAPI, iso: IsolationFixtures, client_as: ClientFactory, owner_conn: AppConnection
) -> None:
    reader = await client_as(iso.users["a_reader"])
    gated = [(p, m) for p, m in _endpoints(app) if m.permission not in MATRIX["read_only"]]
    problems: list[str] = []
    for path, meta in gated:
        problems += await check_role(
            client=reader, owner=owner_conn, route_path=path, meta=meta, fixtures=iso
        )
    print(f"read_only checks: {len(gated)} endpoint(s) gated for read_only")
    assert problems == []


async def test_list_endpoints_never_return_another_organizations_rows(
    app: FastAPI, iso: IsolationFixtures, client_as: ClientFactory
) -> None:
    client = await client_as(iso.users["ab_admin"])  # member of both: only the slug decides
    for path, meta in _endpoints(app):
        if meta.method != "GET" or "{" in path.replace("{org_slug}", ""):
            continue  # lists take no record ids
        response = await client.get(path.format(org_slug=iso.a.slug))
        # A redirect (starting a mailbox connection, #69) is fine; B's ids must not leak
        # into its Location either.
        assert response.status_code in (200, 302), (path, response.status_code)
        if response.status_code == 302:
            location = response.headers["location"]
            assert not [v for v in iso.b.identifiers() if v in location], path
        leaked = [value for value in iso.b.identifiers() if value in response.text]
        assert leaked == [], f"GET {path} in A returned B's {leaked}"


# --- negative control: a leaky endpoint must be reported by the checker ---------------


@pytest.fixture
async def leaky_app(app: FastAPI, owner_conn: AppConnection) -> AsyncIterator[dict[str, Any]]:
    """A test-only endpoint reading a test-only table without RLS and without the org
    filter, in a throwaway schema. The real registry is not touched."""
    schema = f"iso_neg_{uuid.uuid4().hex[:6]}"
    table = sql.Identifier(schema, "leaky")
    await owner_conn.execute(sql.SQL("create schema {}").format(sql.Identifier(schema)))
    await owner_conn.execute(
        sql.SQL("create table {} (id uuid primary key, organization_id uuid, name text)").format(
            table
        )
    )
    await owner_conn.execute(
        sql.SQL("grant usage on schema {} to crm_app").format(sql.Identifier(schema))
    )
    await owner_conn.execute(sql.SQL("grant select on {} to crm_app").format(table))

    router = org_router()

    async def fixture(f: IsolationFixtures) -> dict[str, Any]:
        row_id = uuid.uuid4()
        await owner_conn.execute(
            sql.SQL("insert into {} values (%s, %s, 'B:s hemlighet')").format(table),
            (row_id, f.b.org_id),
        )
        return {"path": {"row_id": row_id}}

    @org_endpoint(router, "GET", "/iso-leak/{row_id}", permission="records.read", kind="read",
                  isolation=fixture)  # fmt: skip
    async def leak(ctx: OrgContextDep, row_id: uuid.UUID) -> dict[str, Any]:
        async with org_tx(ctx) as conn:
            cur = await conn.execute(
                sql.SQL("select id, organization_id, name from {} where id = %s").format(table),
                (row_id,),
            )  # no organization filter and no RLS: the bug under test
            row = await cur.fetchone()
        return {"row": {k: str(v) for k, v in row.items()} if row else None}

    app.include_router(router, prefix="/api")
    try:
        yield {"path": "/api/o/{org_slug}/iso-leak/{row_id}", "meta": leak.__crm_org_endpoint__}  # type: ignore[attr-defined]
    finally:
        await owner_conn.execute(sql.SQL("drop schema {} cascade").format(sql.Identifier(schema)))


async def test_a_leaky_endpoint_is_reported(
    leaky_app: dict[str, Any],
    iso: IsolationFixtures,
    client_as: ClientFactory,
    owner_conn: AppConnection,
) -> None:
    client = await client_as(iso.users["a_member"])

    problems = await check_cross_org(
        client=client,
        owner=owner_conn,
        route_path=leaky_app["path"],
        meta=leaky_app["meta"],
        fixtures=iso,
    )

    assert any("200 for another organization's ids, expected 404" in p for p in problems), problems
    assert any("contains organization B's ids" in p for p in problems), problems
