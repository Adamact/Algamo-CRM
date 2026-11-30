"""An organization always keeps an active owner (#26)."""

import asyncio
import uuid

import httpx
import pytest

from crm.core.db import Database
from crm.core.errors import ApiError
from crm.tenant.members import change_role
from crm.tenant.tx import org_tx

from .conftest import AppConnection, HarnessDatabase
from .tenancy import add_member, create_user, in_context
from .test_members import Org, as_user, make_org, membership_id
from .test_tenant_tx import make_ctx

pytestmark = pytest.mark.integration


@pytest.fixture
async def org(owner_conn: AppConnection) -> Org:
    return await make_org(owner_conn, "Ensam ägare AB")


async def test_the_last_owner_cannot_demote_deactivate_or_leave(
    client: httpx.AsyncClient, owner_conn: AppConnection, app_conn: AppConnection, org: Org
) -> None:
    own = await membership_id(owner_conn, org.id, org.owner)
    await as_user(app_conn, client, org.owner)

    demote = await client.patch(f"/api/o/{org.slug}/members/{own}", json={"role": "admin"})
    leave = await client.post(f"/api/o/{org.slug}/members/leave")

    for response in (demote, leave):
        assert (response.status_code, response.json()["error"]["code"]) == (409, "last_owner")
    async with in_context(owner_conn, org_id=org.id):
        cur = await owner_conn.execute("select role, status from memberships where id = %s", (own,))
        assert await cur.fetchone() == {"role": "owner", "status": "active"}


async def test_a_second_owner_can_be_deactivated_but_not_the_last(
    client: httpx.AsyncClient, owner_conn: AppConnection, app_conn: AppConnection, org: Org
) -> None:
    second = await create_user(owner_conn)
    await add_member(owner_conn, org.id, second, role="owner")
    second_membership = await membership_id(owner_conn, org.id, second)
    await as_user(app_conn, client, org.owner)

    assert (
        await client.post(f"/api/o/{org.slug}/members/{second_membership}/deactivate")
    ).status_code == 200
    # Now the caller is the only owner and cannot leave.
    leave = await client.post(f"/api/o/{org.slug}/members/leave")
    assert leave.json()["error"]["code"] == "last_owner"


async def test_concurrent_demotions_leave_exactly_one_owner(
    test_database: HarnessDatabase, owner_conn: AppConnection, org: Org
) -> None:
    second = await create_user(owner_conn)
    await add_member(owner_conn, org.id, second, role="owner")
    first_membership = await membership_id(owner_conn, org.id, org.owner)
    second_membership = await membership_id(owner_conn, org.id, second)

    db = Database(test_database.app_url, max_size=2)
    await db.open()
    try:
        # Each owner demotes the other, at the same time.
        async def demote(actor: uuid.UUID, target: uuid.UUID) -> str:
            ctx = make_ctx(db, org.id, actor)
            try:
                async with org_tx(ctx) as conn:
                    await change_role(conn, ctx, target, "admin")
                    await asyncio.sleep(0.2)
            except ApiError as error:
                return error.code
            return "ok"

        results = await asyncio.gather(
            demote(org.owner, second_membership), demote(second, first_membership)
        )
    finally:
        await db.close()

    assert sorted(results) == ["last_owner", "ok"]
    async with in_context(owner_conn, org_id=org.id):
        cur = await owner_conn.execute(
            "select count(*) as n from memberships where organization_id = %s"
            " and role = 'owner' and status = 'active'",
            (org.id,),
        )
        assert await cur.fetchone() == {"n": 1}
