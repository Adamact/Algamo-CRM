"""The worker-job helper: a job for A that writes only in A passes; one that writes in B
is caught (negative control)."""

import uuid
from collections.abc import AsyncIterator
from typing import Any

import pytest

from crm.core.db import Database
from crm.tenant.tx import system_tx
from integration.conftest import AppConnection, HarnessDatabase

from .fixtures import IsolationFixtures
from .jobs import assert_job_isolated

pytestmark = pytest.mark.integration


@pytest.fixture
async def job_ctx(test_database: HarnessDatabase) -> AsyncIterator[dict[str, Any]]:
    db = Database(test_database.app_url)
    await db.open()
    try:
        yield {"db": db, "job_id": "test", "job_try": 1}
    finally:
        await db.close()


async def rename_org(ctx: dict[str, Any], *, org_id: str, name: str) -> None:
    async with system_tx(ctx["db"], uuid.UUID(org_id), "system") as conn:
        await conn.execute("update organizations set name = %s where id = %s", (name, org_id))


async def test_a_job_for_a_writes_nothing_in_b(
    iso: IsolationFixtures, owner_conn: AppConnection, job_ctx: dict[str, Any]
) -> None:
    await assert_job_isolated(
        owner_conn, rename_org, job_ctx, org_a=iso.a, org_b=iso.b, name="Testbolaget A (omdöpt)"
    )


async def test_a_job_that_writes_in_b_is_caught(
    iso: IsolationFixtures, owner_conn: AppConnection, job_ctx: dict[str, Any]
) -> None:
    async def leaky(ctx: dict[str, Any], *, org_id: str) -> None:
        await rename_org(ctx, org_id=str(iso.b.org_id), name="Fel organisation")

    with pytest.raises(AssertionError, match="changed Testbolaget B"):
        await assert_job_isolated(owner_conn, leaky, job_ctx, org_a=iso.a, org_b=iso.b)
