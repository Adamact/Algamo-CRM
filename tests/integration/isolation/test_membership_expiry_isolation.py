"""The membership expiry job (#32) for organization A changes nothing in B."""

from collections.abc import AsyncIterator
from datetime import UTC, date, datetime

import pytest

from crm.core import clock
from crm.core.db import Database
from crm.worker.jobs.membership_expiry import membership_expiry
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
    for side in (iso.a, iso.b):
        async with in_context(owner_conn, org_id=side.org_id):
            await owner_conn.execute(
                "update memberships set access_until = %s where organization_id = %s"
                " and role <> 'owner'",
                (date(2026, 12, 10), side.org_id),
            )
    with clock.freeze(datetime(2026, 12, 11, 12, 0, tzinfo=UTC)):
        result = await assert_job_isolated(
            owner_conn, membership_expiry, {"db": db}, org_a=iso.a, org_b=iso.b
        )
    assert result["deactivated"] >= 1
