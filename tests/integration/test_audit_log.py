"""log_audit, the append-only guard and isolation of audit_log (#19)."""

import uuid

import pytest
from psycopg import errors
from pydantic import ValidationError

from crm.audit.service import log_audit
from crm.core.db import Database
from crm.tenant.tx import org_tx

from .conftest import AppConnection, HarnessDatabase
from .tenancy import create_org, create_user, in_context
from .test_tenant_tx import make_ctx

pytestmark = pytest.mark.integration


@pytest.fixture
async def db(test_database: HarnessDatabase):  # type: ignore[no-untyped-def]
    database = Database(test_database.app_url, max_size=2)
    await database.open()
    try:
        yield database
    finally:
        await database.close()


async def _count(owner: AppConnection, org: uuid.UUID, action: str) -> int:
    async with in_context(owner, org_id=org):
        cur = await owner.execute(
            "select count(*) as n from audit_log where organization_id = %s and action = %s",
            (org, action),
        )
        row = await cur.fetchone()
    assert row is not None
    count: int = row["n"]
    return count


async def test_log_audit_writes_in_the_callers_transaction(
    db: Database, owner_conn: AppConnection
) -> None:
    org, user = await create_org(owner_conn), await create_user(owner_conn)
    ctx = make_ctx(db, org, user)

    async with org_tx(ctx) as conn:
        await log_audit(
            conn,
            ctx,
            "member.role_changed",
            target=("membership", uuid.uuid4()),
            metadata={"from_role": "member", "to_role": "admin"},
        )

    assert await _count(owner_conn, org, "member.role_changed") == 1


async def test_a_failing_audit_insert_rolls_back_the_change(
    db: Database, owner_conn: AppConnection
) -> None:
    org, user = await create_org(owner_conn, "Före AB"), await create_user(owner_conn)
    ctx = make_ctx(db, org, user)

    # RLS refuses an audit row for another organization; any database error must roll
    # the whole change back.
    with pytest.raises(errors.InsufficientPrivilege):
        async with org_tx(ctx) as conn:
            await conn.execute("update organizations set name = 'Efter AB' where id = %s", (org,))
            await log_audit(conn, make_ctx(db, uuid.uuid4(), user), "org.settings_updated")

    async with in_context(owner_conn, org_id=org):
        cur = await owner_conn.execute("select name from organizations where id = %s", (org,))
        assert await cur.fetchone() == {"name": "Före AB"}


async def test_log_audit_rejects_unknown_actions_and_secret_metadata(
    db: Database, owner_conn: AppConnection
) -> None:
    ctx = make_ctx(db, await create_org(owner_conn), await create_user(owner_conn))

    async with org_tx(ctx) as conn:
        with pytest.raises(ValueError, match=r"member\.teleported"):
            await log_audit(conn, ctx, "member.teleported")
        with pytest.raises(ValidationError):
            await log_audit(conn, ctx, "member.invited", metadata={"link": "https://x.example"})


@pytest.mark.parametrize(
    "statement",
    ["update audit_log set action = 'x'", "delete from audit_log", "truncate audit_log"],
)
async def test_app_cannot_change_the_audit_log(
    db: Database, owner_conn: AppConnection, app_conn: AppConnection, statement: str
) -> None:
    org = await create_org(owner_conn)
    ctx = make_ctx(db, org, await create_user(owner_conn))
    async with org_tx(ctx) as conn:
        await log_audit(conn, ctx, "org.settings_updated")

    for redaction in ("off", "on"):
        with pytest.raises(errors.InsufficientPrivilege):
            async with in_context(app_conn, org_id=org):
                await app_conn.execute("select set_config('crm.redaction', %s, true)", (redaction,))
                await app_conn.execute(statement)


async def test_audit_log_is_isolated_per_organization(
    db: Database, owner_conn: AppConnection, app_conn: AppConnection
) -> None:
    a, b = await create_org(owner_conn), await create_org(owner_conn)
    user = await create_user(owner_conn)
    for org in (a, b):
        ctx = make_ctx(db, org, user)
        async with org_tx(ctx) as conn:
            await log_audit(conn, ctx, "org.settings_updated")

    async with in_context(app_conn, org_id=a):
        cur = await app_conn.execute("select distinct organization_id from audit_log")
        assert [row["organization_id"] for row in await cur.fetchall()] == [a]

    with pytest.raises(errors.InsufficientPrivilege, match="row-level security"):
        async with in_context(app_conn, org_id=a):
            await app_conn.execute(
                "insert into audit_log (organization_id, actor_type, action)"
                " values (%s, 'user', 'org.settings_updated')",
                (b,),
            )
