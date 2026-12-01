"""Import staging tables (#54): schema, composite keys, RLS, retention and erasure."""

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import psycopg
import pytest

from crm.core.db import Database
from crm.imports.retention import (
    clear_uncommitted_values,
    erase_import_data_for_record,
    run_retention,
)
from crm.tenant.tx import system_tx
from integration.conftest import AppConnection, HarnessDatabase
from integration.isolation.schema_checks import table_violations
from integration.tenancy import in_context
from integration.test_members import make_org

pytestmark = pytest.mark.integration

TABLES = ("import_batches", "import_sources", "import_rows")


async def staged_batch(
    owner: AppConnection, org_id: uuid.UUID, user_id: uuid.UUID, **batch: Any
) -> dict[str, Any]:
    """A batch with one source and two staged rows, written as the owner."""
    columns = {"status": "draft", **batch}
    async with in_context(owner, org_id=org_id):
        cur = await owner.execute(
            "insert into import_batches (organization_id, created_by_user_id, name, status,"
            " last_activity_at, committed_at, undo_expires_at)"
            " values (%s, %s, 'Test', %s, %s, %s, %s) returning id",
            (
                org_id,
                user_id,
                columns["status"],
                columns.get("last_activity_at", datetime.now(UTC)),
                columns.get("committed_at"),
                columns.get("undo_expires_at"),
            ),
        )
        batch_row = await cur.fetchone()
        assert batch_row is not None
        cur = await owner.execute(
            "insert into import_sources (organization_id, batch_id, position, file_name,"
            " file_size_bytes, file_sha256, shape) values (%s, %s, 0, 'a.csv', 1, %s,"
            " 'companies') returning id",
            (org_id, batch_row["id"], "f" * 64),
        )
        source = await cur.fetchone()
        assert source is not None
        ids = []
        for number, status in ((2, "committed"), (3, "error")):
            cur = await owner.execute(
                "insert into import_rows (organization_id, batch_id, source_id,"
                " source_row_number, entity_type, group_key, values, issues, status,"
                " planned_action, result_record_id, previous_values)"
                " values (%s, %s, %s, %s, 'company', 'g', '{\"name\": \"Ängsbacka AB\"}',"
                ' \'[{"code": "x"}]\', %s, \'create\', %s, \'{"name": "Gammal"}\') returning id',
                (org_id, batch_row["id"], source["id"], number, status, uuid.uuid4()),
            )
            row = await cur.fetchone()
            assert row is not None
            ids.append(row["id"])
    return {"id": batch_row["id"], "source_id": source["id"], "row_ids": ids}


async def row_state(owner: AppConnection, org_id: uuid.UUID, batch_id: uuid.UUID) -> list[dict]:
    async with in_context(owner, org_id=org_id):
        cur = await owner.execute(
            "select source_row_number, status, values, issues, previous_values,"
            " planned_action, result_record_id from import_rows where batch_id = %s"
            " order by source_row_number",
            (batch_id,),
        )
        return [dict(r) for r in await cur.fetchall()]


async def batch_state(owner: AppConnection, org_id: uuid.UUID, batch_id: uuid.UUID) -> dict:
    async with in_context(owner, org_id=org_id):
        cur = await owner.execute(
            "select status, data_purged_at from import_batches where id = %s", (batch_id,)
        )
        row = await cur.fetchone()
    assert row is not None
    return dict(row)


async def test_tables_pass_the_schema_contract_with_their_allowlist(
    owner_conn: AppConnection,
) -> None:
    from integration.isolation.allowlist import ALLOWLIST

    for table in TABLES:
        violations = await table_violations(owner_conn, "public", table)
        assert [v for v in violations if (table, v.check) not in ALLOWLIST] == [], table


async def test_no_binary_columns(owner_conn: AppConnection) -> None:
    cur = await owner_conn.execute(
        "select table_name, column_name from information_schema.columns"
        " where table_name = any(%s) and data_type in ('bytea', 'oid')",
        (list(TABLES),),
    )
    assert await cur.fetchall() == []


async def test_composite_keys_refuse_another_organizations_batch(
    owner_conn: AppConnection,
) -> None:
    a = await make_org(owner_conn, "Nyckel A AB")
    b = await make_org(owner_conn, "Nyckel B AB")
    batch = await staged_batch(owner_conn, a.id, a.member)

    with pytest.raises(psycopg.errors.ForeignKeyViolation):
        async with in_context(owner_conn, org_id=b.id):
            await owner_conn.execute(
                "insert into import_sources (organization_id, batch_id, position, file_name,"
                " file_size_bytes, file_sha256, shape) values (%s, %s, 0, 'x.csv', 1, %s,"
                " 'companies')",
                (b.id, batch["id"], "e" * 64),
            )
    with pytest.raises(psycopg.errors.ForeignKeyViolation):
        async with in_context(owner_conn, org_id=b.id):
            await owner_conn.execute(
                "insert into import_rows (organization_id, batch_id, source_id,"
                " source_row_number, entity_type, group_key, values, status)"
                " values (%s, %s, %s, 2, 'company', 'g', '{}', 'valid')",
                (b.id, batch["id"], batch["source_id"]),
            )


async def test_rls_hides_other_organizations_rows(
    owner_conn: AppConnection, app_conn: AppConnection
) -> None:
    a = await make_org(owner_conn, "Rls A AB")
    b = await make_org(owner_conn, "Rls B AB")
    await staged_batch(owner_conn, b.id, b.member)

    async with in_context(app_conn, org_id=a.id):
        for table in TABLES:
            cur = await app_conn.execute(f"select organization_id from {table}")  # noqa: S608
            assert [r for r in await cur.fetchall() if r["organization_id"] == b.id] == [], table


async def test_batches_are_never_hard_deleted(owner_conn: AppConnection) -> None:
    org = await make_org(owner_conn, "Blockerad AB")
    batch = await staged_batch(owner_conn, org.id, org.member)

    with pytest.raises(psycopg.errors.InsufficientPrivilege, match="hard delete"):
        async with in_context(owner_conn, org_id=org.id):
            await owner_conn.execute("delete from import_batches where id = %s", (batch["id"],))


async def test_retention_expires_drafts_and_purges_committed_data(
    owner_conn: AppConnection, test_database: HarnessDatabase
) -> None:
    org = await make_org(owner_conn, "Gallring AB")
    now = datetime(2027, 3, 1, 3, 15, tzinfo=UTC)
    fresh = await staged_batch(owner_conn, org.id, org.member, last_activity_at=now)
    stale = await staged_batch(
        owner_conn, org.id, org.member, last_activity_at=now - timedelta(days=8)
    )
    committed = now - timedelta(days=31)
    old = await staged_batch(
        owner_conn,
        org.id,
        org.member,
        status="committed",
        committed_at=committed,
        undo_expires_at=committed + timedelta(days=30),
    )
    recent = await staged_batch(
        owner_conn,
        org.id,
        org.member,
        status="committed",
        committed_at=now - timedelta(days=2),
        undo_expires_at=now + timedelta(days=28),
    )
    db = Database(test_database.app_url, max_size=2)
    await db.open()
    try:
        totals = await run_retention(db, now=now)
        again = await run_retention(db, now=now)
    finally:
        await db.close()

    assert totals["expired"] >= 1 and totals["purged"] >= 1
    assert again["expired"] == 0 and again["purged"] == 0
    assert (await batch_state(owner_conn, org.id, stale["id"]))["status"] == "expired"
    assert await row_state(owner_conn, org.id, stale["id"]) == []
    assert (await batch_state(owner_conn, org.id, fresh["id"]))["status"] == "draft"
    assert len(await row_state(owner_conn, org.id, fresh["id"])) == 2

    purged = await row_state(owner_conn, org.id, old["id"])
    assert (await batch_state(owner_conn, org.id, old["id"]))["data_purged_at"] == now
    assert [(r["values"], r["issues"], r["previous_values"]) for r in purged] == [
        ({}, [], None),
        ({}, [], None),
    ]
    # What history links need stays.
    assert [(r["source_row_number"], r["status"], r["planned_action"]) for r in purged] == [
        (2, "committed", "create"),
        (3, "error", "create"),
    ]
    assert all(r["result_record_id"] for r in purged)
    assert (await row_state(owner_conn, org.id, recent["id"]))[0]["values"] != {}

    async with in_context(owner_conn, org_id=org.id):
        cur = await owner_conn.execute(
            "select metadata from audit_log where organization_id = %s"
            " and action = 'import.staging_purged' order by occurred_at",
            (org.id,),
        )
        reasons = sorted(r["metadata"]["reason"] for r in await cur.fetchall())
    assert reasons == ["expired", "undo_window_ended"]


async def test_clear_uncommitted_values_and_erasure(
    owner_conn: AppConnection, test_database: HarnessDatabase
) -> None:
    org = await make_org(owner_conn, "Radering AB")
    batch = await staged_batch(owner_conn, org.id, org.member, status="committed")
    other = await staged_batch(owner_conn, org.id, org.member, status="committed")
    db = Database(test_database.app_url, max_size=1)
    await db.open()
    try:
        async with system_tx(db, org.id) as conn:
            assert await clear_uncommitted_values(conn, org.id, batch["id"]) == 1
        [committed_row, error_row] = await row_state(owner_conn, org.id, batch["id"])
        assert committed_row["values"] != {} and error_row["values"] == {}

        target = (await row_state(owner_conn, org.id, other["id"]))[0]["result_record_id"]
        async with system_tx(db, org.id) as conn:
            assert await erase_import_data_for_record(conn, org.id, target) == 1
    finally:
        await db.close()
    erased = await row_state(owner_conn, org.id, other["id"])
    assert erased[0]["values"] == {} and erased[1]["values"] != {}
    assert (await row_state(owner_conn, org.id, batch["id"]))[0]["values"] != {}
