"""Member management through the API (#26)."""

import uuid
from dataclasses import dataclass

import httpx
import pytest

from crm.core.db import Database
from crm.tenant.hooks import on_membership_deactivated, remove_membership_deactivated_hook
from crm.tenant.members import deactivate

from .conftest import AppConnection, HarnessDatabase
from .tenancy import add_member, create_org, create_user, in_context, sign_in
from .test_tenant_tx import make_ctx

pytestmark = pytest.mark.integration


@dataclass(frozen=True)
class Org:
    id: uuid.UUID
    slug: str
    owner: uuid.UUID
    admin: uuid.UUID
    member: uuid.UUID
    reader: uuid.UUID


async def make_org(owner_conn: AppConnection, name: str = "Medlemmar AB") -> Org:
    slug = f"org-{uuid.uuid4().hex[:10]}"
    org_id = await create_org(owner_conn, name, slug)
    users = {}
    for role in ("owner", "admin", "member", "read_only"):
        users[role] = await create_user(owner_conn)
        await add_member(owner_conn, org_id, users[role], role=role)
    return Org(org_id, slug, users["owner"], users["admin"], users["member"], users["read_only"])


@pytest.fixture
async def org(owner_conn: AppConnection) -> Org:
    return await make_org(owner_conn)


async def as_user(app: AppConnection, client: httpx.AsyncClient, user: uuid.UUID) -> None:
    client.cookies.clear()
    await sign_in(app, client, user)


async def membership_id(owner: AppConnection, org: uuid.UUID, user: uuid.UUID) -> uuid.UUID:
    async with in_context(owner, org_id=org):
        cur = await owner.execute(
            "select id from memberships where organization_id = %s and user_id = %s", (org, user)
        )
        row = await cur.fetchone()
    assert row is not None
    found: uuid.UUID = row["id"]
    return found


async def membership(owner: AppConnection, org: uuid.UUID, user: uuid.UUID) -> dict:
    async with in_context(owner, org_id=org):
        cur = await owner.execute(
            "select role, status, previous_role, deactivated_by_user_id from memberships"
            " where organization_id = %s and user_id = %s",
            (org, user),
        )
        row = await cur.fetchone()
    assert row is not None
    return row


async def audit_actions(owner: AppConnection, org: uuid.UUID) -> list[str]:
    async with in_context(owner, org_id=org):
        cur = await owner.execute(
            "select action from audit_log where organization_id = %s and action like 'member.%%'"
            " order by occurred_at",
            (org,),
        )
        return [row["action"] for row in await cur.fetchall()]


async def test_list_in_swedish_order_with_tabs(
    client: httpx.AsyncClient, owner_conn: AppConnection, app_conn: AppConnection, org: Org
) -> None:
    for name in ("Zoran Zec", "Åsa Öberg", "Anna Berg"):
        user = await create_user(owner_conn)
        await owner_conn.execute("update users set display_name = %s where id = %s", (name, user))
        await add_member(
            owner_conn, org.id, user, status="deactivated" if name == "Anna Berg" else "active"
        )
    await as_user(app_conn, client, org.member)

    active = (await client.get(f"/api/o/{org.slug}/members")).json()["members"]
    names = [m["name"] for m in active]
    assert names.index("Zoran Zec") < names.index("Åsa Öberg")
    assert "Anna Berg" not in names
    inactive = (
        await client.get(f"/api/o/{org.slug}/members", params={"status": "deactivated"})
    ).json()
    assert [m["name"] for m in inactive["members"]] == ["Anna Berg"]
    everyone = (await client.get(f"/api/o/{org.slug}/members", params={"status": "all"})).json()
    assert len(everyone["members"]) == 7
    me = next(m for m in active if m["user_id"] == str(org.member))
    assert (me["is_self"], me["role"], me["owned_records"]) == (True, "member", 0)


async def test_demoted_to_reader_cannot_write_on_the_next_request(
    client: httpx.AsyncClient, owner_conn: AppConnection, app_conn: AppConnection, org: Org
) -> None:
    target = await membership_id(owner_conn, org.id, org.member)
    await as_user(app_conn, client, org.admin)

    response = await client.patch(f"/api/o/{org.slug}/members/{target}", json={"role": "read_only"})

    assert response.json()["role"] == "read_only"
    await as_user(app_conn, client, org.member)
    # records.delete is checked before the (unknown) entity type: 403 for a Läsare.
    write = await client.post(
        f"/api/o/{org.slug}/records/company/delete", json={"ids": [str(uuid.uuid4())]}
    )
    assert write.status_code == 403
    assert (await membership(owner_conn, org.id, org.member))["role"] == "read_only"
    assert "member.role_changed" in await audit_actions(owner_conn, org.id)
    async with in_context(owner_conn, org_id=org.id):
        cur = await owner_conn.execute(
            "select old_value, new_value from record_events"
            " where entity_id = %s and field = 'role'",
            (target,),
        )
        assert await cur.fetchall() == [{"old_value": "member", "new_value": "read_only"}]


async def test_title_is_editable(
    client: httpx.AsyncClient, owner_conn: AppConnection, app_conn: AppConnection, org: Org
) -> None:
    target = await membership_id(owner_conn, org.id, org.member)
    await as_user(app_conn, client, org.admin)

    response = await client.patch(
        f"/api/o/{org.slug}/members/{target}", json={"title": "Sponsoransvarig 2026"}
    )

    assert response.json()["title"] == "Sponsoransvarig 2026"


async def test_deactivation_keeps_records_and_other_orgs(
    client: httpx.AsyncClient, owner_conn: AppConnection, app_conn: AppConnection, org: Org
) -> None:
    other = await make_org(owner_conn, "Andra AB")
    await add_member(owner_conn, other.id, org.member, role="member")
    target = await membership_id(owner_conn, org.id, org.member)
    await as_user(app_conn, client, org.admin)

    assert (await client.post(f"/api/o/{org.slug}/members/{target}/deactivate")).status_code == 200

    after = await membership(owner_conn, org.id, org.member)
    assert (after["status"], after["previous_role"], after["deactivated_by_user_id"]) == (
        "deactivated",
        "member",
        org.admin,
    )
    await as_user(app_conn, client, org.member)
    denied = await client.get(f"/api/o/{org.slug}/context")
    assert (denied.status_code, denied.json()["error"]["code"]) == (403, "membership_deactivated")
    assert (await client.get(f"/api/o/{other.slug}/context")).status_code == 200
    assert "member.deactivated" in await audit_actions(owner_conn, org.id)


async def test_sessions_end_only_without_any_active_membership(
    client: httpx.AsyncClient, owner_conn: AppConnection, app_conn: AppConnection, org: Org
) -> None:
    other = await make_org(owner_conn, "Tvåorg AB")
    await add_member(owner_conn, other.id, org.reader, role="member")
    loner, two_orgs = org.member, org.reader
    await as_user(app_conn, client, loner)
    loner_cookie = dict(client.cookies)
    await as_user(app_conn, client, two_orgs)
    two_cookie = dict(client.cookies)

    await as_user(app_conn, client, org.admin)
    for user in (loner, two_orgs):
        target = await membership_id(owner_conn, org.id, user)
        assert (
            await client.post(f"/api/o/{org.slug}/members/{target}/deactivate")
        ).status_code == 200

    client.cookies.clear()
    client.cookies.update(loner_cookie)
    assert (await client.get("/api/auth/session")).status_code == 401
    client.cookies.clear()
    client.cookies.update(two_cookie)
    assert (await client.get("/api/auth/session")).status_code == 200


async def test_reactivation_restores_access_and_previous_role(
    client: httpx.AsyncClient, owner_conn: AppConnection, app_conn: AppConnection, org: Org
) -> None:
    target = await membership_id(owner_conn, org.id, org.admin)
    await as_user(app_conn, client, org.owner)
    await client.post(f"/api/o/{org.slug}/members/{target}/deactivate")

    assert (await client.post(f"/api/o/{org.slug}/members/{target}/reactivate")).status_code == 200
    after = await membership(owner_conn, org.id, org.admin)
    assert (after["status"], after["role"], after["previous_role"]) == ("active", "admin", None)

    await client.post(f"/api/o/{org.slug}/members/{target}/deactivate")
    await client.post(f"/api/o/{org.slug}/members/{target}/reactivate", json={"role": "member"})
    assert (await membership(owner_conn, org.id, org.admin))["role"] == "member"
    assert (await audit_actions(owner_conn, org.id)).count("member.reactivated") == 2


async def test_admin_cannot_touch_owners_or_grant_owner(
    client: httpx.AsyncClient, owner_conn: AppConnection, app_conn: AppConnection, org: Org
) -> None:
    owner_membership = await membership_id(owner_conn, org.id, org.owner)
    member_membership = await membership_id(owner_conn, org.id, org.member)
    await as_user(app_conn, client, org.admin)

    responses = [
        await client.patch(
            f"/api/o/{org.slug}/members/{owner_membership}", json={"role": "member"}
        ),
        await client.post(f"/api/o/{org.slug}/members/{owner_membership}/deactivate"),
        await client.patch(
            f"/api/o/{org.slug}/members/{member_membership}", json={"role": "owner"}
        ),
    ]

    assert [r.status_code for r in responses] == [403, 403, 403]
    assert (await membership(owner_conn, org.id, org.owner))["role"] == "owner"


async def test_nobody_changes_their_own_role_except_an_owner_stepping_down(
    client: httpx.AsyncClient, owner_conn: AppConnection, app_conn: AppConnection, org: Org
) -> None:
    own_admin = await membership_id(owner_conn, org.id, org.admin)
    await as_user(app_conn, client, org.admin)
    refused = await client.patch(f"/api/o/{org.slug}/members/{own_admin}", json={"role": "owner"})
    assert refused.status_code == 403

    second_owner = await create_user(owner_conn)
    await add_member(owner_conn, org.id, second_owner, role="owner")
    own_owner = await membership_id(owner_conn, org.id, org.owner)
    await as_user(app_conn, client, org.owner)
    stepped_down = await client.patch(
        f"/api/o/{org.slug}/members/{own_owner}", json={"role": "admin"}
    )
    assert stepped_down.json()["role"] == "admin"


async def test_member_and_reader_cannot_manage(
    client: httpx.AsyncClient, owner_conn: AppConnection, app_conn: AppConnection, org: Org
) -> None:
    target = await membership_id(owner_conn, org.id, org.admin)
    for user in (org.member, org.reader):
        await as_user(app_conn, client, user)
        response = await client.post(f"/api/o/{org.slug}/members/{target}/deactivate")
        assert response.status_code == 403


async def test_leaving_deactivates_own_membership(
    client: httpx.AsyncClient, owner_conn: AppConnection, app_conn: AppConnection, org: Org
) -> None:
    await as_user(app_conn, client, org.member)

    assert (await client.post(f"/api/o/{org.slug}/members/leave")).status_code == 200

    assert (await membership(owner_conn, org.id, org.member))["status"] == "deactivated"
    assert "member.left" in await audit_actions(owner_conn, org.id)


async def test_deactivation_hooks_run_in_the_same_transaction(
    test_database: HarnessDatabase, owner_conn: AppConnection, org: Org
) -> None:
    seen: list[str] = []

    async def record(conn, event) -> None:  # type: ignore[no-untyped-def]
        assert (event.organization_id, event.actor_user_id, event.reason) == (
            org.id,
            org.owner,
            "removed",
        )
        cur = await conn.execute(
            "select status from memberships where id = %s", (event.membership["id"],)
        )
        row = await cur.fetchone()
        seen.append(row["status"])

    async def explode(conn, event) -> None:  # type: ignore[no-untyped-def]
        raise RuntimeError("hook failed")

    db = Database(test_database.app_url, max_size=1)
    await db.open()
    ctx = make_ctx(db, org.id, org.owner)
    from crm.tenant.tx import org_tx

    target = await membership_id(owner_conn, org.id, org.member)
    on_membership_deactivated(record)
    on_membership_deactivated(explode)
    try:
        with pytest.raises(RuntimeError, match="hook failed"):
            async with org_tx(ctx) as conn:
                await deactivate(conn, ctx, target)
    finally:
        remove_membership_deactivated_hook(record)
        remove_membership_deactivated_hook(explode)
        await db.close()

    # The hook saw the deactivation inside the transaction, and the failure undid it.
    assert seen == ["deactivated"]
    assert (await membership(owner_conn, org.id, org.member))["status"] == "active"
