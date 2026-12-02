"""The follow-up due-date job (#88) for organization A changes nothing in B."""

from collections.abc import AsyncIterator
from datetime import UTC, datetime

import pytest

from crm.core.db import Database
from crm.worker.jobs.follow_ups import compute_follow_up_due
from integration.conftest import AppConnection, HarnessDatabase
from integration.tenancy import in_context

from .fixtures import IsolationFixtures
from .jobs import assert_job_isolated

pytestmark = pytest.mark.integration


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
    # An unapplied outreach event in each organization: only A's may be applied.
    for side in (iso.a, iso.b):
        async with in_context(owner_conn, org_id=side.org_id):
            await owner_conn.execute(
                "insert into outreach_events (organization_id, contact_id, type, occurred_at,"
                " source, recipient_role) values (%s, %s, 'sent', %s, 'manual', 'to')",
                (side.org_id, side.person.id, datetime(2026, 11, 30, 8, 0, tzinfo=UTC)),
            )
    result = await assert_job_isolated(
        owner_conn, compute_follow_up_due, {"db": db}, org_a=iso.a, org_b=iso.b
    )
    # At least the one inserted here (other fixtures may add unapplied events of A).
    assert result["events_applied"] >= 1 and result["recomputed"] == 0
