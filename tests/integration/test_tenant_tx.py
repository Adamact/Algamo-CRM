"""The transaction helpers set the RLS context transaction-locally."""

import uuid
from collections.abc import AsyncIterator

import pytest
from psycopg import sql

from crm.auth.deps import CurrentUser
from crm.auth.permissions import permissions_for
from crm.core.db import Database
from crm.tenant.context import Membership, Organization, OrgContext
from crm.tenant.tx import org_tx, system_tx, unsafe_cross_org, user_tx

from .conftest import AppConnection, HarnessDatabase
from .tenancy import create_from_template, create_org, create_user, drop_table, in_context

pytestmark = pytest.mark.integration

SETTINGS = ("app.org_id", "app.user_id", "app.actor_type", "app.source", "app.request_id")


@pytest.fixture
async def single_connection_db(test_database: HarnessDatabase) -> AsyncIterator[Database]:
    """Pool size 1: every transaction reuses the same connection."""
    db = Database(test_database.app_url, max_size=1)
    await db.open()
    try:
        yield db
    finally:
        await db.close()


def make_ctx(db: Database, org_id: uuid.UUID, user_id: uuid.UUID) -> OrgContext:
    return OrgContext(
        org=Organization(
            id=org_id,
            name="Exempel AB",
            slug="exempel-ab",
            kind="company",
            default_locale="sv",
            time_zone="Europe/Stockholm",
            currency="SEK",
            accent_color="slate",
        ),
        membership=Membership(
            id=uuid.uuid4(), role="owner", status="active", title=None, last_seen_at=None
        ),
        user=CurrentUser(
            id=user_id,
            email="anna.berg@example.com",
            display_name="Anna Berg",
            locale="sv",
            session_id=uuid.uuid4(),
        ),
        request_id="req-123",
        db=db,
        permissions=permissions_for("owner"),
    )


async def _settings(conn: AppConnection) -> dict[str, str]:
    cur = await conn.execute(
        sql.SQL("select {}").format(
            sql.SQL(", ").join(
                sql.SQL("current_setting({}, true) as {}").format(
                    sql.Literal(name), sql.Identifier(name.removeprefix("app."))
                )
                for name in SETTINGS
            )
        )
    )
    row = await cur.fetchone()
    assert row is not None
    return {k: v or "" for k, v in row.items()}


async def test_org_tx_sets_the_context_and_it_is_gone_after_commit(
    single_connection_db: Database, owner_conn: AppConnection
) -> None:
    org, user = await create_org(owner_conn), await create_user(owner_conn)
    ctx = make_ctx(single_connection_db, org, user)

    async with org_tx(ctx, source="import") as conn:
        assert await _settings(conn) == {
            "org_id": str(org),
            "user_id": str(user),
            "actor_type": "user",
            "source": "import",
            "request_id": "req-123",
        }

    async with single_connection_db.transaction() as conn:
        assert set((await _settings(conn)).values()) == {""}


async def test_context_is_gone_after_rollback(
    single_connection_db: Database, owner_conn: AppConnection
) -> None:
    ctx = make_ctx(
        single_connection_db, await create_org(owner_conn), await create_user(owner_conn)
    )

    with pytest.raises(RuntimeError):
        async with org_tx(ctx):
            raise RuntimeError("boom")

    async with single_connection_db.transaction() as conn:
        assert (await _settings(conn))["org_id"] == ""


async def test_system_user_and_cross_org_contexts(
    single_connection_db: Database, owner_conn: AppConnection
) -> None:
    org, user = await create_org(owner_conn), await create_user(owner_conn)

    async with system_tx(single_connection_db, org, source="email-sync") as conn:
        settings = await _settings(conn)
    assert (settings["org_id"], settings["user_id"], settings["actor_type"]) == (
        str(org),
        "",
        "system",
    )
    assert settings["source"] == "email-sync"

    async with user_tx(single_connection_db, user) as conn:
        settings = await _settings(conn)
    assert (settings["org_id"], settings["user_id"]) == ("", str(user))

    async with unsafe_cross_org(single_connection_db, reason="test") as conn:
        assert (await _settings(conn))["org_id"] == ""
    with pytest.raises(ValueError, match="reason"):
        async with unsafe_cross_org(single_connection_db, reason=" "):
            pass


async def test_raw_select_in_org_tx_sees_only_the_context_org(
    single_connection_db: Database, owner_conn: AppConnection, app_conn: AppConnection
) -> None:
    table = f"tx_items_{uuid.uuid4().hex[:8]}"
    await create_from_template(owner_conn, table)
    try:
        a, b = await create_org(owner_conn), await create_org(owner_conn)
        insert = sql.SQL("insert into {} (organization_id, name) values (%s, %s)").format(
            sql.Identifier(table)
        )
        for org, name in ((a, "Rad A"), (b, "Rad B")):
            async with in_context(app_conn, org_id=org):
                await app_conn.execute(insert, (org, name))
        ctx = make_ctx(single_connection_db, a, await create_user(owner_conn))

        async with org_tx(ctx) as conn:
            cur = await conn.execute(sql.SQL("select name from {}").format(sql.Identifier(table)))
            assert [r["name"] for r in await cur.fetchall()] == ["Rad A"]
    finally:
        await drop_table(owner_conn, table)
