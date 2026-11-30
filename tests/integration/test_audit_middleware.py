"""Every mutating request gets exactly one http.request audit row (#19)."""

import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any

import httpx
import psycopg
import pytest
from fastapi import FastAPI
from psycopg import sql
from psycopg.rows import dict_row

from crm.audit import service as audit_service
from crm.auth import users
from crm.core.errors import ApiError
from crm.tenant.context import OrgContextDep
from crm.tenant.endpoints import NO_RECORD_INPUT, org_endpoint
from crm.tenant.routing import org_router
from crm.tenant.scoped import insert_scoped, update_scoped
from crm.tenant.tx import org_tx

from .conftest import ADMIN_URL, AppConnection, HarnessDatabase, url_for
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


@dataclass(frozen=True)
class World:
    table: str
    org: uuid.UUID
    slug: str
    member: uuid.UUID


def fixture_router(table: str):  # type: ignore[no-untyped-def]
    router = org_router()

    @org_endpoint(
        router, "POST", "/items", permission="records.write", kind="write", isolation=lambda: None
    )
    async def create_item(ctx: OrgContextDep) -> dict[str, str]:
        async with org_tx(ctx) as conn:
            row = await insert_scoped(conn, ctx, table, {"name": "Ny"})
        return {"id": str(row["id"])}

    @org_endpoint(
        router,
        "PATCH",
        "/items/{item_id}",
        permission="records.write",
        kind="write",
        isolation=lambda: None,
    )
    async def rename(ctx: OrgContextDep, item_id: uuid.UUID) -> dict[str, str]:
        async with org_tx(ctx) as conn:
            row = await update_scoped(conn, ctx, table, item_id, {"name": "Ändrad"})
        if row is None:
            raise ApiError(404, "not_found")
        return {"name": row["name"]}

    @org_endpoint(
        router,
        "POST",
        "/boom",
        permission="records.write",
        kind="write",
        isolation=NO_RECORD_INPUT,
        reason="test endpoint",
    )
    async def boom(ctx: OrgContextDep) -> None:
        raise RuntimeError("boom")

    @org_endpoint(
        router,
        "POST",
        "/invites/{token}/accept",
        permission="records.read",
        kind="write",
        isolation=NO_RECORD_INPUT,
        reason="test endpoint",
    )
    async def accept(ctx: OrgContextDep, token: str) -> dict[str, bool]:
        async with org_tx(ctx):
            pass
        return {"ok": True}

    return router


@pytest.fixture
async def world(
    app: FastAPI, client: httpx.AsyncClient, owner_conn: AppConnection, app_conn: AppConnection
) -> AsyncIterator[World]:
    table = f"aud_{uuid.uuid4().hex[:8]}"
    await create_from_template(owner_conn, table)
    app.include_router(fixture_router(table), prefix="/api")
    slug = f"org-{uuid.uuid4().hex[:10]}"
    org = await create_org(owner_conn, "Granskad AB", slug)
    member = await create_user(owner_conn)
    await add_member(owner_conn, org, member, role="member")
    await sign_in(app_conn, client, member)
    try:
        yield World(table, org, slug, member)
    finally:
        await drop_table(owner_conn, table)


@pytest.fixture
def superuser(test_database: HarnessDatabase) -> AsyncIterator[psycopg.Connection[Any]]:
    """Sees every audit row, platform rows included (RLS hides those from the app)."""
    with psycopg.connect(
        url_for(ADMIN_URL, test_database.name), autocommit=True, row_factory=dict_row
    ) as conn:
        yield conn  # type: ignore[misc]


def audit_rows(conn: psycopg.Connection[Any], response: httpx.Response) -> list[dict[str, Any]]:
    return conn.execute(
        "select * from audit_log where request_id = %s order by occurred_at",
        (response.headers["x-request-id"],),
    ).fetchall()


async def test_successful_org_mutation_writes_one_success_row(
    client: httpx.AsyncClient, world: World, superuser: psycopg.Connection[Any]
) -> None:
    response = await client.post(f"/api/o/{world.slug}/items")

    assert response.status_code == 200
    [row] = audit_rows(superuser, response)
    assert row["action"] == "http.request"
    assert row["organization_id"] == world.org
    assert row["actor_user_id"] == world.member
    assert (row["http_method"], row["route"], row["outcome"]) == (
        "POST",
        "/api/o/{org_slug}/items",
        "success",
    )


async def test_path_ids_are_kept_but_never_other_path_parts(
    client: httpx.AsyncClient, world: World, superuser: psycopg.Connection[Any]
) -> None:
    item = (await client.post(f"/api/o/{world.slug}/items")).json()["id"]
    patched = await client.patch(f"/api/o/{world.slug}/items/{item}")
    secret = "hemlig-inbjudningstoken-123"  # noqa: S105 - fictional token
    accepted = await client.post(f"/api/o/{world.slug}/invites/{secret}/accept?code=xyz")

    [patch_row] = audit_rows(superuser, patched)
    assert patch_row["route"] == "/api/o/{org_slug}/items/{item_id}"
    assert patch_row["metadata"] == {"path_ids": {"item_id": item}}
    [accept_row] = audit_rows(superuser, accepted)
    assert accept_row["route"] == "/api/o/{org_slug}/invites/{token}/accept"
    assert accept_row["metadata"] == {"path_ids": {}}
    dump = str(superuser.execute("select row_to_json(a)::text from audit_log a").fetchall())
    assert secret not in dump
    assert "xyz" not in dump


async def test_forbidden_mutation_writes_one_denied_row(
    client: httpx.AsyncClient,
    world: World,
    owner_conn: AppConnection,
    app_conn: AppConnection,
    superuser: psycopg.Connection[Any],
) -> None:
    item = (await client.post(f"/api/o/{world.slug}/items")).json()["id"]
    reader = await create_user(owner_conn)
    await add_member(owner_conn, world.org, reader, role="read_only")
    await sign_in(app_conn, client, reader)

    response = await client.patch(f"/api/o/{world.slug}/items/{item}")

    assert response.status_code == 403
    [row] = audit_rows(superuser, response)
    assert (row["outcome"], row["status_code"], row["organization_id"]) == (
        "denied",
        403,
        world.org,
    )
    assert row["actor_user_id"] == reader


async def test_server_error_writes_one_error_row(
    client: httpx.AsyncClient, world: World, superuser: psycopg.Connection[Any]
) -> None:
    response = await client.post(f"/api/o/{world.slug}/boom")

    assert response.status_code == 500
    [row] = audit_rows(superuser, response)
    assert (row["outcome"], row["status_code"]) == ("error", 500)


async def test_change_rolls_back_when_its_audit_row_fails(
    client: httpx.AsyncClient,
    world: World,
    owner_conn: AppConnection,
    superuser: psycopg.Connection[Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def broken(*_args: object, **_kwargs: object) -> bool:
        raise RuntimeError("audit insert failed")

    monkeypatch.setattr(audit_service, "record_request_in_tx", broken)

    response = await client.post(f"/api/o/{world.slug}/items")

    assert response.status_code == 500
    async with in_context(owner_conn, org_id=world.org):
        cur = await owner_conn.execute(
            sql.SQL("select count(*) as n from {}").format(sql.Identifier(world.table))
        )
        assert await cur.fetchone() == {"n": 0}
    [row] = audit_rows(superuser, response)
    assert row["outcome"] == "error"


async def test_sign_in_is_a_platform_row_and_invisible_to_the_app(
    client: httpx.AsyncClient,
    app_conn: AppConnection,
    superuser: psycopg.Connection[Any],
) -> None:
    email = f"inloggning-{uuid.uuid4().hex[:8]}@example.com"
    await users.create_user(
        app_conn,
        email=email,
        display_name="Test",
        password="ett långt lösenord",  # noqa: S106 - fictional
        actor="test",
    )
    client.cookies.clear()

    failed = await client.post(
        "/api/auth/login", json={"email": email, "password": "fel lösenord helt klart"}
    )
    succeeded = await client.post(
        "/api/auth/login", json={"email": email, "password": "ett långt lösenord"}
    )

    [failed_row] = audit_rows(superuser, failed)
    [ok_row] = audit_rows(superuser, succeeded)
    assert (failed_row["organization_id"], failed_row["outcome"]) == (None, "denied")
    assert (ok_row["organization_id"], ok_row["outcome"], ok_row["route"]) == (
        None,
        "success",
        "/api/auth/login",
    )
    assert ok_row["ip_truncated"] is None or str(ok_row["ip_truncated"]).endswith(".0")
    cur = await app_conn.execute(
        "select count(*) as n from audit_log where organization_id is null"
    )
    assert await cur.fetchone() == {"n": 0}


async def test_get_requests_are_not_audited(
    client: httpx.AsyncClient, world: World, superuser: psycopg.Connection[Any]
) -> None:
    response = await client.get(f"/api/o/{world.slug}/context")

    assert response.status_code == 200
    assert audit_rows(superuser, response) == []


async def test_csrf_rejection_is_audited(
    client: httpx.AsyncClient, world: World, superuser: psycopg.Connection[Any]
) -> None:
    response = await client.post(
        f"/api/o/{world.slug}/items", headers={"Origin": "https://evil.example"}
    )

    assert response.status_code == 403
    [row] = audit_rows(superuser, response)
    assert (row["outcome"], row["organization_id"]) == ("denied", None)
