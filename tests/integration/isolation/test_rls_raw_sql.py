"""Row-level security on its own, without any application filter: as crm_app inside an
organization A transaction, every org-scoped table shows only A's rows (R3)."""

import pytest
from psycopg import sql

from crm.core.db_tables import GLOBAL_TABLES
from integration.conftest import AppConnection
from integration.tenancy import in_context

from .fixtures import IsolationFixtures
from .schema_checks import org_scoped_tables

pytestmark = pytest.mark.integration


async def _org_ids(conn: AppConnection, table: str) -> list[object]:
    cur = await conn.execute(
        sql.SQL("select organization_id from {}").format(sql.Identifier(table))
    )
    return [row["organization_id"] for row in await cur.fetchall()]


async def test_select_star_shows_only_the_current_organization(
    iso: IsolationFixtures, app_conn: AppConnection, owner_conn: AppConnection
) -> None:
    tables = await org_scoped_tables(owner_conn, "public", set(GLOBAL_TABLES))
    covered = []
    for table in tables:
        async with in_context(owner_conn, org_id=iso.b.org_id):
            b_rows = len(await _org_ids(owner_conn, table))
        async with in_context(app_conn, org_id=iso.a.org_id):
            seen = set(await _org_ids(app_conn, table))
        assert seen <= {iso.a.org_id}, f"{table}: crm_app in A sees {seen - {iso.a.org_id}}"
        if b_rows:
            covered.append(table)
    # The check means something only where B has rows: the core tables always do.
    assert {"memberships", "record_events"} <= set(covered), covered
    assert iso.a.items.table in covered


async def test_without_an_organization_nothing_is_visible(
    iso: IsolationFixtures, app_conn: AppConnection, owner_conn: AppConnection
) -> None:
    for table in await org_scoped_tables(owner_conn, "public", set(GLOBAL_TABLES)):
        async with in_context(app_conn):
            assert await _org_ids(app_conn, table) == [], table


@pytest.mark.parametrize("query", ["ängsbacka", "ÄNGSBACKA", "Ängsbacka AB", "åsa öberg"])
async def test_search_with_swedish_letters_finds_only_the_own_record(
    iso: IsolationFixtures, app_conn: AppConnection, query: str
) -> None:
    table = sql.Identifier(iso.a.items.table)
    async with in_context(app_conn, org_id=iso.a.org_id):
        cur = await app_conn.execute(
            sql.SQL(
                "select id, organization_id from {} "
                "where lower(name) like '%%' || lower(%s::text collate \"sv-SE-x-icu\") || '%%'"
            ).format(table),
            (query,),
        )
        rows = await cur.fetchall()

    assert len(rows) == 1, rows
    assert rows[0]["organization_id"] == iso.a.org_id
    assert rows[0]["id"] in iso.a.items.ids
