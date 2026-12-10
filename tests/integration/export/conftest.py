"""Two seeded organizations and fictional companies for the export tests (#64, R2)."""

import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any

import pytest

from crm.core.db import Database
from crm.kunder.templates import seed_kunder_defaults
from crm.tenant.tx import system_tx
from integration.conftest import AppConnection, HarnessDatabase
from integration.tenancy import in_context
from integration.test_members import Org, make_org


@dataclass(frozen=True)
class World:
    a: Org
    b: Org


@pytest.fixture
async def world(owner_conn: AppConnection, test_database: HarnessDatabase) -> AsyncIterator[World]:
    a = await make_org(owner_conn, "Export A AB")
    b = await make_org(owner_conn, "Export B AB")
    db = Database(test_database.app_url, max_size=1)
    await db.open()
    try:
        for org in (a, b):
            async with system_tx(db, org.id) as conn:
                await seed_kunder_defaults(conn, org.id, "sales_b2b")
    finally:
        await db.close()
    yield World(a, b)


async def insert(owner: AppConnection, org: Org, table: str, **values: Any) -> uuid.UUID:
    columns = {"organization_id": org.id, **values}
    async with in_context(owner, org_id=org.id):
        cur = await owner.execute(
            f"insert into {table} ({', '.join(columns)}) values"  # noqa: S608 - test data
            f" ({', '.join(['%s'] * len(columns))}) returning id",
            list(columns.values()),
        )
        row = await cur.fetchone()
    assert row is not None
    record: uuid.UUID = row["id"]
    return record


async def company(owner: AppConnection, org: Org, name: str, **values: Any) -> uuid.UUID:
    return await insert(owner, org, "companies", name=name, **{"status": "lead", **values})


async def audit_rows(owner: AppConnection, org: Org, action: str) -> list[dict[str, Any]]:
    async with in_context(owner, org_id=org.id):
        cur = await owner.execute(
            "select * from audit_log where organization_id = %s and action = %s",
            (org.id, action),
        )
        return list(await cur.fetchall())
