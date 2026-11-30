"""Helpers for the tenancy tests: fictional organizations, users and memberships, and
connections with the organization/user context set."""

import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
from psycopg import sql

from .conftest import AppConnection

TEMPLATE = Path(__file__).resolve().parents[2] / "docs" / "architecture" / "org-table-template.sql"


async def create_org(
    owner: AppConnection, name: str = "Exempel AB", slug: str | None = None
) -> uuid.UUID:
    """Insert an organization as crm_owner (crm_app has no insert policy).

    The id is chosen first: the history trigger writes the organization's "created"
    event into that organization, which RLS only allows inside its context.
    """
    slug = slug or f"org-{uuid.uuid4().hex[:12]}"
    org_id = uuid.uuid4()
    async with in_context(owner, org_id=org_id):
        await owner.execute(
            "insert into organizations (id, name, slug) values (%s, %s, %s)", (org_id, name, slug)
        )
    return org_id


async def create_user(owner: AppConnection) -> uuid.UUID:
    cur = await owner.execute(
        "insert into users (email, display_name) values (%s, 'Test Person') returning id",
        (f"person-{uuid.uuid4().hex[:10]}@example.com",),
    )
    row = await cur.fetchone()
    assert row is not None
    user_id: uuid.UUID = row["id"]
    return user_id


async def add_member(
    owner: AppConnection,
    org_id: uuid.UUID,
    user_id: uuid.UUID,
    role: str = "member",
    status: str = "active",
) -> None:
    """Memberships are org-scoped for every role, so the owner sets the organization."""
    async with in_context(owner, org_id=org_id):
        await owner.execute(
            "insert into memberships (organization_id, user_id, role, status)"
            " values (%s, %s, %s, %s)",
            (org_id, user_id, role, status),
        )


@asynccontextmanager
async def in_context(
    conn: AppConnection,
    *,
    org_id: uuid.UUID | None = None,
    user_id: uuid.UUID | None = None,
) -> AsyncIterator[AppConnection]:
    """A transaction with the context set transaction-locally, as org_tx/system_tx do:
    a user with `user_id`, otherwise the system (the history trigger needs an actor)."""
    async with conn.transaction():
        await conn.execute(
            "select set_config('app.org_id', %s, true), set_config('app.user_id', %s, true),"
            " set_config('app.actor_type', %s, true), set_config('app.source', %s, true)",
            (
                str(org_id) if org_id else "",
                str(user_id) if user_id else "",
                "user" if user_id else "system",
                "ui" if user_id else "system",
            ),
        )
        yield conn


def template_sql(table: str) -> str:
    """The org-scoped table template with `example_items` renamed to `table`."""
    return TEMPLATE.read_text(encoding="utf-8").replace("example_items", table)


async def create_from_template(owner: AppConnection, table: str) -> None:
    await owner.execute(template_sql(table).encode())


async def drop_table(owner: AppConnection, table: str) -> None:
    await owner.execute(sql.SQL("drop table if exists {} cascade").format(sql.Identifier(table)))


async def sign_in(conn: AppConnection, client: httpx.AsyncClient, user_id: uuid.UUID) -> str:
    """Create a session for the user and put its cookie on the client (APP_ENV=test)."""
    from crm.auth import sessions

    token = await sessions.create_session(conn, user_id, "test")
    client.cookies.set(sessions.DEV_COOKIE_NAME, token)
    return token
