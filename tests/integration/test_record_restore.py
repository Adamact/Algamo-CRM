"""`crm ops-record-restore` (#110): one `ops.restore` audit entry per organization the
restore affected, none for the others, and nothing at all when an id is wrong."""

import uuid
from datetime import UTC, datetime
from typing import Any

import pytest

from crm.ops.restore import UnknownOrganization, record_restore

from .conftest import AppConnection
from .tenancy import create_org, in_context

pytestmark = pytest.mark.integration

POINT = datetime(2026, 12, 1, 1, 30, tzinfo=UTC)


async def _entries(owner_conn: AppConnection, org: uuid.UUID) -> list[dict[str, Any]]:
    async with in_context(owner_conn, org_id=org):
        cur = await owner_conn.execute(
            "select actor_type, actor_user_id, target_type, target_id, outcome, metadata"
            " from audit_log where organization_id = %s and action = 'ops.restore'",
            (org,),
        )
        return await cur.fetchall()


async def test_each_named_organization_gets_one_entry_and_no_other(
    owner_conn: AppConnection, app_conn: AppConnection
) -> None:
    org_a, org_b, org_c = [await create_org(owner_conn) for _ in range(3)]

    async with app_conn.transaction():
        # Naming an organization twice still writes one entry.
        count = await record_restore(app_conn, [org_a, org_c, org_a], POINT, "operatör")

    assert count == 2
    for org in (org_a, org_c):
        assert await _entries(owner_conn, org) == [
            {
                "actor_type": "system",
                "actor_user_id": None,
                "target_type": "organization",
                "target_id": org,
                "outcome": "success",
                "metadata": {"restore_point": "2026-12-01T01:30:00+00:00", "operator": "operatör"},
            }
        ]
    assert await _entries(owner_conn, org_b) == []


async def test_an_unknown_organization_records_nothing(
    owner_conn: AppConnection, app_conn: AppConnection
) -> None:
    org = await create_org(owner_conn)
    stranger = uuid.uuid4()

    with pytest.raises(UnknownOrganization) as unknown:
        async with app_conn.transaction():
            await record_restore(app_conn, [org, stranger], POINT, "operatör")

    assert unknown.value.organization_id == stranger
    assert await _entries(owner_conn, org) == []


async def test_the_restore_point_needs_a_time_zone(app_conn: AppConnection) -> None:
    with pytest.raises(ValueError, match="timezone-aware"):
        await record_restore(app_conn, [uuid.uuid4()], datetime(2026, 12, 1, 1, 30), "operatör")
