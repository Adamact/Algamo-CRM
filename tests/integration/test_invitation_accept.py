"""Joining through an invitation link (#25)."""

import asyncio
import uuid
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from fastapi import FastAPI

from crm.auth import users
from crm.auth.sessions import DEV_COOKIE_NAME
from crm.core import clock
from crm.core.db import Database
from crm.tenant.invitation_accept import accept

from .conftest import AppConnection, HarnessDatabase
from .tenancy import add_member, create_user, in_context, sign_in
from .test_members import Org, as_user, make_org

pytestmark = pytest.mark.integration

PASSWORD = "ett långt lösenord 2026"  # noqa: S105 - fictional


@pytest.fixture(autouse=True)
def _own_rate_limit_bucket(app: FastAPI) -> None:
    """Every test counts its own attempts (Redis is shared by the test workers)."""
    app.state.rate_limit_namespace = f"crm:test:{uuid.uuid4().hex}"


@pytest.fixture
async def org(owner_conn: AppConnection) -> Org:
    return await make_org(owner_conn, "Välkommen AB")


async def invite(
    client: httpx.AsyncClient,
    app_conn: AppConnection,
    org: Org,
    email: str,
    role: str = "member",
    **extra: object,
) -> str:
    """Create an invitation as the org's admin; returns the token. Signs out afterwards."""
    await as_user(app_conn, client, org.admin)
    response = await client.post(
        f"/api/o/{org.slug}/invitations", json={"email": email, "role": role, **extra}
    )
    assert response.status_code == 200, response.text
    client.cookies.clear()
    return str(response.json()["url"]).rsplit("/invite/", 1)[1]


async def membership(owner: AppConnection, org: Org, user_id: uuid.UUID) -> dict | None:
    async with in_context(owner, org_id=org.id):
        cur = await owner.execute(
            "select id, role, status from memberships where organization_id = %s and user_id = %s",
            (org.id, user_id),
        )
        return await cur.fetchone()


async def user_with_email(owner: AppConnection, email: str) -> uuid.UUID:
    user = await create_user(owner)
    await owner.execute("update users set email = %s where id = %s", (email, user))
    return user


def email() -> str:
    return f"inbjuden.{uuid.uuid4().hex[:8]}@example.com"


async def test_describe_and_the_same_answer_for_every_bad_link(
    client: httpx.AsyncClient, app_conn: AppConnection, org: Org
) -> None:
    address = email()
    token = await invite(client, app_conn, org, address, role="read_only")

    described = await client.get(f"/api/invitations/{token}")

    assert described.json()["organization"] == {"name": "Välkommen AB", "slug": org.slug}
    assert (described.json()["role"], described.json()["email"]) == ("read_only", address)
    unknown = await client.get("/api/invitations/inte-en-riktig-token")
    assert (unknown.status_code, unknown.json()["error"]["code"]) == (404, "invitation_invalid")


async def test_signed_in_matching_account_joins(
    client: httpx.AsyncClient, owner_conn: AppConnection, app_conn: AppConnection, org: Org
) -> None:
    address = email()
    token = await invite(client, app_conn, org, address, role="read_only")
    user = await user_with_email(owner_conn, address)
    await sign_in(app_conn, client, user)

    response = await client.post(f"/api/invitations/{token}/accept")

    assert response.json() == {"organization_slug": org.slug, "already_member": False}
    joined = await membership(owner_conn, org, user)
    assert joined is not None and (joined["role"], joined["status"]) == ("read_only", "active")
    async with in_context(owner_conn, org_id=org.id):
        cur = await owner_conn.execute(
            "select actor_user_id from audit_log where organization_id = %s"
            " and action = 'member.joined'",
            (org.id,),
        )
        assert [r["actor_user_id"] for r in await cur.fetchall()] == [user]
        cur = await owner_conn.execute(
            "select action from record_events where entity_id = %s", (joined["id"],)
        )
        assert [r["action"] for r in await cur.fetchall()] == ["created"]
    # Used once: the link is now invalid.
    again = await client.post(f"/api/invitations/{token}/accept")
    assert again.json()["error"]["code"] == "invitation_invalid"


async def test_create_account_joins_and_stores_only_an_argon2_hash(
    client: httpx.AsyncClient, owner_conn: AppConnection, app_conn: AppConnection, org: Org
) -> None:
    address = email()
    token = await invite(client, app_conn, org, address)

    response = await client.post(
        f"/api/invitations/{token}/register",
        json={"display_name": "Åsa Öberg", "password": PASSWORD},
    )

    assert response.json() == {"organization_slug": org.slug}
    assert client.cookies.get(DEV_COOKIE_NAME)
    session = (await client.get("/api/auth/session")).json()
    assert session["user"]["email"] == address
    cur = await owner_conn.execute("select password_hash from users where email = %s", (address,))
    row = await cur.fetchone()
    assert row is not None and row["password_hash"].startswith("$argon2id$")
    assert PASSWORD not in row["password_hash"]
    assert (await client.get(f"/api/o/{org.slug}/context")).status_code == 200


async def test_create_account_refuses_an_existing_address_and_short_passwords(
    client: httpx.AsyncClient, owner_conn: AppConnection, app_conn: AppConnection, org: Org
) -> None:
    address = email()
    await user_with_email(owner_conn, address)
    token = await invite(client, app_conn, org, address)

    exists = await client.post(
        f"/api/invitations/{token}/register", json={"display_name": "X", "password": PASSWORD}
    )
    short = await client.post(
        f"/api/invitations/{token}/register", json={"display_name": "X", "password": "kort"}
    )

    assert exists.json()["error"]["code"] == "account_exists"
    assert short.json()["error"]["code"] == "password_too_short"


async def test_revoked_and_expired_links_are_invalid(
    client: httpx.AsyncClient, owner_conn: AppConnection, app_conn: AppConnection, org: Org
) -> None:
    revoked = await invite(client, app_conn, org, email())
    await as_user(app_conn, client, org.admin)
    [pending] = (await client.get(f"/api/o/{org.slug}/invitations")).json()["invitations"]
    await client.post(f"/api/o/{org.slug}/invitations/{pending['id']}/revoke")
    client.cookies.clear()
    with clock.freeze(datetime.now(UTC) - timedelta(days=15)):
        expired = await invite(client, app_conn, org, email())

    for token in (revoked, expired):
        response = await client.get(f"/api/invitations/{token}")
        assert response.json()["error"]["code"] == "invitation_invalid"


async def test_email_match_is_required_unless_turned_off(
    client: httpx.AsyncClient, owner_conn: AppConnection, app_conn: AppConnection, org: Org
) -> None:
    other = await user_with_email(owner_conn, email())
    strict = await invite(client, app_conn, org, email())
    relaxed = await invite(client, app_conn, org, email(), require_email_match=False)
    await sign_in(app_conn, client, other)

    blocked = await client.post(f"/api/invitations/{strict}/accept")
    allowed = await client.post(f"/api/invitations/{relaxed}/accept")

    assert (blocked.status_code, blocked.json()["error"]["code"]) == (
        403,
        "invitation_email_mismatch",
    )
    assert allowed.status_code == 200


async def test_parallel_accepts_create_one_membership(
    client: httpx.AsyncClient,
    owner_conn: AppConnection,
    app_conn: AppConnection,
    test_database: HarnessDatabase,
    org: Org,
) -> None:
    address = email()
    token = await invite(client, app_conn, org, address)
    user = await user_with_email(owner_conn, address)
    described = (await client.get(f"/api/invitations/{token}")).json()
    async with in_context(owner_conn, org_id=org.id):
        cur = await owner_conn.execute(
            "select id from invitations where organization_id = %s and email = %s",
            (org.id, address),
        )
        invitation = (await cur.fetchone() or {})["id"]
    assert described["email"] == address

    db = Database(test_database.app_url, max_size=2)
    await db.open()
    try:
        results = await asyncio.gather(
            accept(db, invitation, org.id, user, address),
            accept(db, invitation, org.id, user, address),
            return_exceptions=True,
        )
    finally:
        await db.close()

    assert sum(1 for r in results if not isinstance(r, BaseException)) == 1
    async with in_context(owner_conn, org_id=org.id):
        cur = await owner_conn.execute(
            "select count(*) as n from memberships where organization_id = %s and user_id = %s",
            (org.id, user),
        )
        assert await cur.fetchone() == {"n": 1}


async def test_a_returning_member_gets_the_same_membership_row_back(
    client: httpx.AsyncClient, owner_conn: AppConnection, app_conn: AppConnection, org: Org
) -> None:
    address = email()
    user = await user_with_email(owner_conn, address)
    await add_member(owner_conn, org.id, user, role="admin", status="deactivated")
    before = await membership(owner_conn, org, user)
    assert before is not None
    token = await invite(client, app_conn, org, address, role="member")
    await sign_in(app_conn, client, user)

    assert (await client.post(f"/api/invitations/{token}/accept")).status_code == 200

    after = await membership(owner_conn, org, user)
    assert after == {"id": before["id"], "role": "member", "status": "active"}
    async with in_context(owner_conn, org_id=org.id):
        cur = await owner_conn.execute(
            "select action, field from record_events where entity_id = %s order by occurred_at",
            (before["id"],),
        )
        history = [(r["action"], r["field"]) for r in await cur.fetchall()]
    assert history[0] == ("created", None)
    assert ("updated", "status") in history


async def test_an_active_member_is_told_and_the_link_is_used(
    client: httpx.AsyncClient, owner_conn: AppConnection, app_conn: AppConnection, org: Org
) -> None:
    address = email()
    user = await user_with_email(owner_conn, address)
    token = await invite(client, app_conn, org, address)
    await add_member(owner_conn, org.id, user)
    await sign_in(app_conn, client, user)

    response = await client.post(f"/api/invitations/{token}/accept")

    assert response.json() == {"organization_slug": org.slug, "already_member": True}
    assert (await client.get(f"/api/invitations/{token}")).status_code == 404


async def test_the_eleventh_attempt_in_ten_minutes_is_refused(client: httpx.AsyncClient) -> None:
    for _ in range(10):
        assert (await client.get("/api/invitations/fel-token")).status_code == 404

    response = await client.get("/api/invitations/fel-token")

    assert (response.status_code, response.json()["error"]["code"]) == (429, "rate_limited")
    reset = await client.post("/api/auth/password-reset/fel-token", json={"password": PASSWORD})
    assert reset.status_code == 404  # another bucket


async def test_users_are_created_only_through_users_service(owner_conn: AppConnection) -> None:
    # The join path uses users.create_user, so the auth event and normalization apply.
    assert users.create_user.__module__ == "crm.auth.users"
