"""Roles enforced by the API and the platform admin (#17)."""

import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass

import httpx
import pytest
from fastapi import FastAPI
from psycopg import sql

from crm.auth.permissions import MATRIX
from crm.core.config import get_settings
from crm.main import create_app
from crm.security.csrf import CSRF_HEADER
from crm.tenant.context import OrgContextDep
from crm.tenant.endpoints import org_endpoint
from crm.tenant.routing import org_router
from crm.tenant.scoped import insert_scoped
from crm.tenant.tx import org_tx

from .conftest import AppConnection, HarnessDatabase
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


def _slug() -> str:
    return f"org-{uuid.uuid4().hex[:10]}"


@pytest.mark.parametrize("role", ["owner", "admin", "member", "read_only"])
async def test_context_lists_the_roles_permissions(
    client: httpx.AsyncClient, owner_conn: AppConnection, app_conn: AppConnection, role: str
) -> None:
    slug = _slug()
    org = await create_org(owner_conn, "Roll AB", slug)
    user = await create_user(owner_conn)
    await add_member(owner_conn, org, user, role=role)
    await sign_in(app_conn, client, user)

    body = (await client.get(f"/api/o/{slug}/context")).json()

    assert body["membership"]["role"] == role
    assert body["permissions"] == sorted(MATRIX[role])  # type: ignore[index]


@dataclass(frozen=True)
class WriteWorld:
    table: str
    org: uuid.UUID
    slug: str


@pytest.fixture
async def write_world(app: FastAPI, owner_conn: AppConnection) -> AsyncIterator[WriteWorld]:
    """A fixture write endpoint (records.write) on a template table."""
    table = f"perm_{uuid.uuid4().hex[:8]}"
    await create_from_template(owner_conn, table)
    router = org_router()

    @org_endpoint(
        router, "POST", "/items", permission="records.write", kind="write", isolation=lambda: None
    )
    async def create_item(ctx: OrgContextDep) -> dict[str, str]:
        async with org_tx(ctx) as conn:
            row = await insert_scoped(conn, ctx, table, {"name": "Ny rad"})
        return {"id": str(row["id"])}

    app.include_router(router, prefix="/api")
    slug = _slug()
    org = await create_org(owner_conn, "Skriv AB", slug)
    try:
        yield WriteWorld(table, org, slug)
    finally:
        await drop_table(owner_conn, table)


async def _rows(owner: AppConnection, world: WriteWorld) -> int:
    async with in_context(owner, org_id=world.org):
        cur = await owner.execute(
            sql.SQL("select count(*) as n from {}").format(sql.Identifier(world.table))
        )
        row = await cur.fetchone()
    assert row is not None
    count: int = row["n"]
    return count


async def test_read_only_member_cannot_write(
    client: httpx.AsyncClient,
    owner_conn: AppConnection,
    app_conn: AppConnection,
    write_world: WriteWorld,
) -> None:
    reader = await create_user(owner_conn)
    await add_member(owner_conn, write_world.org, reader, role="read_only")
    await sign_in(app_conn, client, reader)

    response = await client.post(f"/api/o/{write_world.slug}/items")

    assert response.status_code == 403
    assert response.json()["error"]["code"] == "forbidden"
    assert await _rows(owner_conn, write_world) == 0


async def test_member_can_write(
    client: httpx.AsyncClient,
    owner_conn: AppConnection,
    app_conn: AppConnection,
    write_world: WriteWorld,
) -> None:
    writer = await create_user(owner_conn)
    await add_member(owner_conn, write_world.org, writer, role="member")
    await sign_in(app_conn, client, writer)

    assert (await client.post(f"/api/o/{write_world.slug}/items")).status_code == 200
    assert await _rows(owner_conn, write_world) == 1


async def test_a_demoted_member_loses_write_on_the_next_request(
    client: httpx.AsyncClient,
    owner_conn: AppConnection,
    app_conn: AppConnection,
    write_world: WriteWorld,
) -> None:
    user = await create_user(owner_conn)
    await add_member(owner_conn, write_world.org, user, role="member")
    await sign_in(app_conn, client, user)
    assert (await client.post(f"/api/o/{write_world.slug}/items")).status_code == 200

    async with in_context(owner_conn, org_id=write_world.org):
        await owner_conn.execute(
            "update memberships set role = 'read_only' where user_id = %s", (user,)
        )

    assert (await client.post(f"/api/o/{write_world.slug}/items")).status_code == 403


@pytest.fixture
async def admin_client(
    test_database: HarnessDatabase,
    monkeypatch: pytest.MonkeyPatch,
    owner_conn: AppConnection,
    app_conn: AppConnection,
) -> AsyncIterator[tuple[httpx.AsyncClient, uuid.UUID]]:
    """A signed-in user listed in PLATFORM_ADMIN_USER_IDS."""
    admin = await create_user(owner_conn)
    monkeypatch.setenv("DATABASE_URL", test_database.app_url)
    monkeypatch.setenv("PLATFORM_ADMIN_USER_IDS", f"{uuid.uuid4()}, {admin}")
    get_settings.cache_clear()
    application = create_app()
    async with application.router.lifespan_context(application):
        transport = httpx.ASGITransport(app=application)
        async with httpx.AsyncClient(
            transport=transport,
            base_url="http://test",
            headers={**CSRF_HEADER, "Origin": application.state.settings.app_base_url},
        ) as client:
            await sign_in(app_conn, client, admin)
            yield client, admin


async def test_platform_admin_is_flagged_by_id(
    admin_client: tuple[httpx.AsyncClient, uuid.UUID],
) -> None:
    client, _ = admin_client

    assert (await client.get("/api/auth/session")).json()["is_platform_admin"] is True


async def test_platform_admin_gets_no_org_data_without_a_membership(
    admin_client: tuple[httpx.AsyncClient, uuid.UUID], owner_conn: AppConnection
) -> None:
    client, _ = admin_client
    slug = _slug()
    org = await create_org(owner_conn, "Kund AB", slug)
    await add_member(owner_conn, org, await create_user(owner_conn), role="owner")

    response = await client.get(f"/api/o/{slug}/context")

    assert response.status_code == 404


async def test_same_email_but_unlisted_id_is_not_platform_admin(
    admin_client: tuple[httpx.AsyncClient, uuid.UUID],
    owner_conn: AppConnection,
    app_conn: AppConnection,
) -> None:
    client, admin = admin_client
    cur = await owner_conn.execute("select email from users where id = %s", (admin,))
    row = await cur.fetchone()
    assert row is not None
    # Another account whose display name and email local part mimic the admin's; the
    # unique email constraint is the only reason it cannot be identical.
    impostor = await create_user(owner_conn)
    await owner_conn.execute(
        "update users set email = %s, display_name = 'Platform Admin' where id = %s",
        (row["email"].replace("@", "@x.", 1), impostor),
    )
    await sign_in(app_conn, client, impostor)

    assert (await client.get("/api/auth/session")).json()["is_platform_admin"] is False


def test_platform_admin_ids_must_be_uuids(monkeypatch: pytest.MonkeyPatch) -> None:
    from crm.core.config import ConfigError, load_settings

    monkeypatch.setenv("PLATFORM_ADMIN_USER_IDS", "admin@example.com")

    with pytest.raises(ConfigError, match="PLATFORM_ADMIN_USER_IDS"):
        load_settings(env_file=None)
