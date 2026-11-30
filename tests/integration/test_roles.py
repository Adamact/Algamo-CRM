import secrets
import uuid
from collections.abc import Iterator

import psycopg
import pytest
from psycopg import errors, sql

from crm.core.config import get_settings
from crm.core.db import UnsafeDatabaseRole, assert_safe_role
from crm.main import create_app

from .conftest import ADMIN_URL, AppConnection, HarnessDatabase, url_for

pytestmark = pytest.mark.integration


async def test_app_role_is_not_superuser_and_cannot_bypass_rls(app_conn: AppConnection) -> None:
    await assert_safe_role(app_conn)


async def test_app_role_cannot_create_tables(app_conn: AppConnection) -> None:
    with pytest.raises(errors.InsufficientPrivilege):
        await app_conn.execute("create table app_may_not_create (id int)")


async def test_default_privileges_grant_new_tables_to_app_role(
    owner_conn: AppConnection, app_conn: AppConnection
) -> None:
    table = f"privilege_probe_{uuid.uuid4().hex[:8]}"
    await owner_conn.execute(
        sql.SQL("create table {} (id int primary key, name text)").format(sql.Identifier(table))
    )
    try:
        await app_conn.execute(
            sql.SQL("insert into {} values (1, 'Exempel AB')").format(sql.Identifier(table))
        )
        cur = await app_conn.execute(sql.SQL("select name from {}").format(sql.Identifier(table)))
        assert await cur.fetchall() == [{"name": "Exempel AB"}]
        with pytest.raises(errors.InsufficientPrivilege):
            await app_conn.execute(sql.SQL("drop table {}").format(sql.Identifier(table)))
    finally:
        await owner_conn.execute(sql.SQL("drop table {}").format(sql.Identifier(table)))


@pytest.fixture(params=["superuser", "bypassrls", "table_owner"])
def unsafe_role_url(
    request: pytest.FixtureRequest,
    admin_conn: psycopg.Connection,  # type: ignore[type-arg]
    test_database: HarnessDatabase,
) -> Iterator[str]:
    """A temporary login role that is a superuser, has BYPASSRLS or owns a table."""
    role = f"crm_test_unsafe_{uuid.uuid4().hex[:8]}"
    password = secrets.token_urlsafe(16)
    flags = {
        "superuser": "superuser",
        "bypassrls": "bypassrls",
        "table_owner": "nosuperuser nobypassrls",
    }
    admin_conn.execute(
        sql.SQL("create role {} login password {} ").format(
            sql.Identifier(role), sql.Literal(password)
        )
        + sql.SQL(flags[request.param])
    )
    table = f"owned_{uuid.uuid4().hex[:8]}"
    if request.param == "table_owner":
        # A superuser connection to this worker's database creates a table and hands it
        # to the role: an otherwise harmless role that could disable RLS on its table.
        with psycopg.connect(url_for(ADMIN_URL, test_database.name), autocommit=True) as db:
            db.execute(sql.SQL("create table {} (id int)").format(sql.Identifier(table)))
            db.execute(
                sql.SQL("alter table {} owner to {}").format(
                    sql.Identifier(table), sql.Identifier(role)
                )
            )
    try:
        yield psycopg.conninfo.make_conninfo(test_database.app_url, user=role, password=password)
    finally:
        if request.param == "table_owner":
            with psycopg.connect(url_for(ADMIN_URL, test_database.name), autocommit=True) as db:
                db.execute(sql.SQL("drop table {}").format(sql.Identifier(table)))
        admin_conn.execute(sql.SQL("drop role {}").format(sql.Identifier(role)))


async def test_api_refuses_to_start_with_unsafe_role(
    unsafe_role_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("DATABASE_URL", unsafe_role_url)
    get_settings.cache_clear()
    app = create_app()

    with pytest.raises(UnsafeDatabaseRole):
        async with app.router.lifespan_context(app):
            pass


async def test_api_starts_with_app_role(
    test_database: HarnessDatabase, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("DATABASE_URL", test_database.app_url)
    get_settings.cache_clear()
    app = create_app()

    async with app.router.lifespan_context(app):
        assert await app.state.db.ping()
