"""The daily notifications job (#96) for organization A changes nothing in B."""

from collections.abc import AsyncIterator
from datetime import UTC, date, datetime

import pytest

from crm.core import clock
from crm.core.db import Database
from crm.worker.jobs.notifications import generate_daily_notifications_for_org
from integration.conftest import AppConnection, HarnessDatabase
from integration.tenancy import in_context

from .fixtures import IsolationFixtures
from .jobs import assert_job_isolated

pytestmark = pytest.mark.integration

THURSDAY_MORNING = datetime(2026, 12, 3, 8, 0, tzinfo=UTC)


@pytest.fixture
async def db(test_database: HarnessDatabase) -> AsyncIterator[Database]:
    database = Database(test_database.app_url)
    await database.open()
    try:
        yield database
    finally:
        await database.close()


async def test_the_job_for_one_organization_changes_nothing_in_another(
    iso: IsolationFixtures, owner_conn: AppConnection, db: Database
) -> None:
    # A task due that day for a member on each side: only A's member may be notified.
    for side in (iso.a, iso.b):
        async with in_context(owner_conn, org_id=side.org_id):
            await owner_conn.execute(
                "insert into tasks (organization_id, title, due_date, assignee_user_id)"
                " values (%s, 'Ring', %s, %s)",
                (side.org_id, date(2026, 12, 3), side.follow_up.owner_user_id),
            )
    with clock.freeze(THURSDAY_MORNING):
        result = await assert_job_isolated(
            owner_conn, generate_daily_notifications_for_org, {"db": db}, org_a=iso.a, org_b=iso.b
        )
    assert result["created"] >= 1
    async with in_context(owner_conn, org_id=iso.a.org_id):
        cur = await owner_conn.execute(
            "select count(*) as n from notifications where organization_id = %s"
            " and recipient_user_id = %s and type = 'task_due'",
            (iso.a.org_id, iso.a.follow_up.owner_user_id),
        )
        row = await cur.fetchone()
    assert row is not None and row["n"] == 1
