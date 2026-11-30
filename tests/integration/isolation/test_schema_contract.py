"""Every table in `public` is org-scoped, RLS-protected, history-tracked and soft-deleted,
or listed in GLOBAL_TABLES / the allowlist with a reason (R3, R4)."""

import uuid
from collections.abc import AsyncIterator

import pytest
from psycopg import sql

from crm.core.db_tables import GLOBAL_TABLES
from integration.conftest import AppConnection
from integration.tenancy import create_from_template, drop_table

from .allowlist import ALLOWLIST
from .schema_checks import CHECKS, global_violations, org_scoped_tables, table_violations

pytestmark = pytest.mark.integration


async def _violations(owner: AppConnection) -> list[str]:
    found = []
    for table in await org_scoped_tables(owner, "public", set(GLOBAL_TABLES)):
        for violation in await table_violations(owner, "public", table):
            if (violation.table, violation.check) not in ALLOWLIST:
                found.append(str(violation))
    return found


async def test_every_org_scoped_table_follows_the_contract(owner_conn: AppConnection) -> None:
    assert await _violations(owner_conn) == []


async def test_global_rules(owner_conn: AppConnection) -> None:
    assert await global_violations(owner_conn) == []


def test_every_allowlist_entry_is_justified() -> None:
    for (table, check), reason in ALLOWLIST.items():
        assert check in CHECKS, (table, check)
        assert table not in GLOBAL_TABLES, f"{table} is global: no allowlist entry needed"
        assert reason.strip(), (table, check)


async def test_every_allowlist_entry_is_still_needed(owner_conn: AppConnection) -> None:
    needed = set()
    for table in await org_scoped_tables(owner_conn, "public", set(GLOBAL_TABLES)):
        needed |= {(v.table, v.check) for v in await table_violations(owner_conn, "public", table)}
    assert set(ALLOWLIST) - needed == set(), "remove stale allowlist entries"


# --- negative controls: broken tables must be reported, naming the table and the gap ---


@pytest.fixture
async def broken_tables(owner_conn: AppConnection) -> AsyncIterator[dict[str, str]]:
    suffix = uuid.uuid4().hex[:6]
    names = {
        "no_org": f"neg_no_org_{suffix}",
        "no_deleted_at": f"neg_no_deleted_{suffix}",
        "no_history": f"neg_no_history_{suffix}",
        "no_force_rls": f"neg_no_force_{suffix}",
    }
    await owner_conn.execute(
        sql.SQL("create table {} (id uuid primary key, name text)").format(
            sql.Identifier(names["no_org"])
        )
    )
    for key in ("no_deleted_at", "no_history", "no_force_rls"):
        await create_from_template(owner_conn, names[key])
    ident = sql.Identifier
    await owner_conn.execute(
        sql.SQL("alter table {} drop column deleted_at cascade").format(
            ident(names["no_deleted_at"])
        )
    )
    await owner_conn.execute(
        sql.SQL("drop trigger crm_track_changes on {}").format(ident(names["no_history"]))
    )
    await owner_conn.execute(
        sql.SQL("alter table {} no force row level security").format(ident(names["no_force_rls"]))
    )
    try:
        yield names
    finally:
        for table in names.values():
            await drop_table(owner_conn, table)


async def test_broken_tables_are_reported(
    owner_conn: AppConnection, broken_tables: dict[str, str]
) -> None:
    reported = {
        key: {v.check: str(v) for v in await table_violations(owner_conn, "public", table)}
        for key, table in broken_tables.items()
    }

    assert set(reported["no_org"]) >= {
        "organization_id",
        "deleted_at",
        "history_trigger",
        "hard_delete_trigger",
        "rls",
        "app_policy",
    }
    assert broken_tables["no_org"] in reported["no_org"]["organization_id"]
    assert set(reported["no_deleted_at"]) == {"deleted_at"}
    assert set(reported["no_history"]) == {"history_trigger"}
    assert set(reported["no_force_rls"]) == {"rls"}
    assert "row level security" in reported["no_force_rls"]["rls"]
    # And the suite's own check would fail on them.
    assert any(broken_tables["no_history"] in line for line in await _violations(owner_conn))
