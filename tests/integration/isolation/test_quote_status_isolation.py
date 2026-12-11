"""Offert status actions and the expiry job (#121) between two organizations: A's member
gets 404 for B's quote on every status endpoint and changes nothing of B's, and the job
for A neither expires B's quotes nor makes B's reminders."""

from collections.abc import AsyncIterator, Callable
from datetime import UTC, date, datetime
from typing import Any

import pytest

from crm.core import clock
from crm.core.db import Database
from crm.worker.jobs.quote_expiry import quote_expiry
from integration.conftest import AppConnection, HarnessDatabase
from integration.tenancy import in_context

from .contract import _diff, snapshot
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


async def _send(owner: AppConnection, side: Any, valid_until: date) -> None:
    async with in_context(owner, org_id=side.org_id):
        await owner.execute(
            "update quotes set status = 'sent', sent_at = now(), valid_until = %s"
            " where organization_id = %s and id = %s",
            (valid_until, side.org_id, side.quote.id),
        )


async def test_status_endpoints_answer_404_for_another_organizations_quote(
    iso: IsolationFixtures, owner_conn: AppConnection, client_as: Callable[..., Any]
) -> None:
    await _send(owner_conn, iso.b, date(2027, 12, 28))
    before = await snapshot(owner_conn, iso.b.org_id)
    # A member of A only, and an admin of both organizations calling on A's slug.
    for user in ("a_member", "ab_admin"):
        client = await client_as(iso.users[user])
        await _refused(client, iso)
    assert not _diff(before, await snapshot(owner_conn, iso.b.org_id))


async def _refused(client: Any, iso: IsolationFixtures) -> None:
    version = "2026-01-01T00:00:00Z"
    quote = iso.b.quote.id
    for path, body in (
        (f"quotes/{quote}/status", {"action": "accept", "expected_updated_at": version}),
        (f"quotes/{quote}/status", {"action": "withdraw", "expected_updated_at": version}),
        (f"quotes/{quote}/new-version", {"expected_updated_at": version}),
        (f"quotes/{quote}/draft", {"open_anyway": True}),
    ):
        response = await client.post(
            f"/api/o/{iso.a.slug}/{path}",
            json=body,
            headers={"origin": str(client.base_url).rstrip("/")},
        )
        assert response.status_code == 404, (path, response.text)
        assert str(quote) not in response.text


async def test_the_expiry_job_for_one_organization_changes_nothing_in_another(
    iso: IsolationFixtures, owner_conn: AppConnection, db: Database
) -> None:
    # Both quotes are past their date and both would be due a reminder.
    for side in (iso.a, iso.b):
        await _send(owner_conn, side, date(2027, 12, 21))
    with clock.freeze(datetime(2027, 12, 22, 5, 0, tzinfo=UTC)):
        result = await assert_job_isolated(
            owner_conn, quote_expiry, {"db": db}, org_a=iso.a, org_b=iso.b
        )
    assert result["expired"] == 1
    async with in_context(owner_conn, org_id=iso.b.org_id):
        cur = await owner_conn.execute("select status from quotes where id = %s", (iso.b.quote.id,))
        assert (await cur.fetchone())["status"] == "sent"
