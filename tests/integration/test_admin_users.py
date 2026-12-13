"""User management: the platform admin's user page (list, invite into any organization,
reset links, deactivate/reactivate) and org admins' reset links for their own members."""

import uuid
from collections.abc import AsyncIterator
from typing import Any

import httpx
import psycopg
import pytest
from psycopg.rows import dict_row

from crm.auth import sessions
from crm.auth.password_reset import hash_token as reset_hash
from crm.core.config import get_settings
from crm.main import create_app
from crm.security.csrf import CSRF_HEADER
from crm.tenant.invitations import hash_token

from .conftest import ADMIN_URL, AppConnection, HarnessDatabase, url_for
from .tenancy import add_member, create_org, create_user, in_context, sign_in

pytestmark = pytest.mark.integration


def _slug() -> str:
    return f"anv-{uuid.uuid4().hex[:10]}"


@pytest.fixture
async def admin(
    test_database: HarnessDatabase,
    monkeypatch: pytest.MonkeyPatch,
    owner_conn: AppConnection,
    app_conn: AppConnection,
) -> AsyncIterator[tuple[httpx.AsyncClient, uuid.UUID]]:
    """A signed-in platform admin (PLATFORM_ADMIN_USER_IDS) with no memberships."""
    admin_id = await create_user(owner_conn)
    monkeypatch.setenv("DATABASE_URL", test_database.app_url)
    monkeypatch.setenv("PLATFORM_ADMIN_USER_IDS", str(admin_id))
    get_settings.cache_clear()
    application = create_app()
    async with (
        application.router.lifespan_context(application),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=application),
            base_url="http://test",
            headers={**CSRF_HEADER, "Origin": application.state.settings.app_base_url},
        ) as client,
    ):
        await sign_in(app_conn, client, admin_id)
        yield client, admin_id


async def _membership_id(owner: AppConnection, org: uuid.UUID, user: uuid.UUID) -> uuid.UUID:
    async with in_context(owner, org_id=org):
        cur = await owner.execute(
            "select id from memberships where organization_id = %s and user_id = %s",
            (org, user),
        )
        row = await cur.fetchone()
    assert row is not None
    membership_id: uuid.UUID = row["id"]
    return membership_id


async def _audit(owner: AppConnection, org: uuid.UUID, action: str) -> list[dict[str, Any]]:
    async with in_context(owner, org_id=org):
        cur = await owner.execute(
            "select actor_user_id, target_id, metadata from audit_log"
            " where action = %s and organization_id = %s",
            (action, org),
        )
        return await cur.fetchall()


def _platform_audit(database: str, action: str) -> list[dict[str, Any]]:
    # Platform rows (no organization) are hidden by RLS from crm_owner too.
    with psycopg.connect(url_for(ADMIN_URL, database), row_factory=dict_row) as conn:
        return conn.execute(
            "select actor_user_id, metadata from audit_log"
            " where organization_id is null and action = %s",
            (action,),
        ).fetchall()


# The platform admin


async def test_others_get_404_on_the_admin_user_routes(
    client: httpx.AsyncClient, owner_conn: AppConnection, app_conn: AppConnection
) -> None:
    org = await create_org(owner_conn, "Vanlig AB", _slug())
    owner = await create_user(owner_conn)
    await add_member(owner_conn, org, owner, role="owner")
    await sign_in(app_conn, client, owner)

    responses = [
        await client.get("/api/admin/users"),
        await client.post(
            f"/api/admin/organizations/{org}/invitations",
            json={"email": "ny@example.com", "role": "owner"},
        ),
        await client.post(f"/api/admin/users/{owner}/reset-link"),
        await client.post(f"/api/admin/users/{owner}/deactivate"),
    ]

    assert [r.status_code for r in responses] == [404, 404, 404, 404]


async def test_lists_users_with_their_memberships_in_every_organization(
    admin: tuple[httpx.AsyncClient, uuid.UUID], owner_conn: AppConnection
) -> None:
    client, _ = admin
    first = await create_org(owner_conn, "Första AB", _slug())
    second = await create_org(owner_conn, "Andra AB", _slug())
    user = await create_user(owner_conn)
    await add_member(owner_conn, first, user, role="admin")
    await add_member(owner_conn, second, user, role="member", status="deactivated")

    body = (await client.get("/api/admin/users")).json()

    [listed] = [u for u in body["users"] if u["id"] == str(user)]
    assert listed["active"] is True
    assert listed["has_password"] is False
    assert (listed["has_microsoft"], listed["has_google"]) == (False, False)
    memberships = sorted(
        (m["organization_name"], m["role"], m["status"]) for m in listed["memberships"]
    )
    assert memberships == [
        ("Andra AB", "member", "deactivated"),
        ("Första AB", "admin", "active"),
    ]


async def test_invites_into_an_organization_without_being_a_member(
    admin: tuple[httpx.AsyncClient, uuid.UUID], owner_conn: AppConnection
) -> None:
    client, admin_id = admin
    slug = _slug()
    org = await create_org(owner_conn, "Kund AB", slug)

    response = await client.post(
        f"/api/admin/organizations/{org}/invitations",
        json={"email": " Ny.Person@Example.com ", "role": "admin"},
    )

    assert response.status_code == 201
    body = response.json()
    assert body["invitation"]["email"] == "ny.person@example.com"
    assert body["invitation"]["role"] == "admin"
    assert body["organization"]["slug"] == slug
    token = body["url"].rsplit("/invite/", 1)[1]
    async with in_context(owner_conn, org_id=org):
        cur = await owner_conn.execute(
            "select role, created_by_user_id from invitations where token_hash = %s",
            (hash_token(token),),
        )
        row = await cur.fetchone()
    assert row == {"role": "admin", "created_by_user_id": admin_id}
    [audit] = await _audit(owner_conn, org, "member.invited")
    assert audit["actor_user_id"] == admin_id
    # Still no access to the organization itself.
    assert (await client.get(f"/api/o/{slug}/context")).status_code == 404


async def test_invite_refuses_active_members_and_unknown_organizations(
    admin: tuple[httpx.AsyncClient, uuid.UUID], owner_conn: AppConnection
) -> None:
    client, _ = admin
    org = await create_org(owner_conn, "Medlem AB", _slug())
    member = await create_user(owner_conn)
    await add_member(owner_conn, org, member)
    cur = await owner_conn.execute("select email from users where id = %s", (member,))
    row = await cur.fetchone()
    assert row is not None

    taken = await client.post(
        f"/api/admin/organizations/{org}/invitations",
        json={"email": row["email"], "role": "member"},
    )
    missing = await client.post(
        f"/api/admin/organizations/{uuid.uuid4()}/invitations",
        json={"email": "x@example.com", "role": "member"},
    )

    assert taken.status_code == 409
    assert taken.json()["error"]["code"] == "already_member"
    assert missing.status_code == 404


async def test_invite_replaces_a_pending_invitation_when_asked(
    admin: tuple[httpx.AsyncClient, uuid.UUID], owner_conn: AppConnection
) -> None:
    client, _ = admin
    org = await create_org(owner_conn, "Byt AB", _slug())
    url = f"/api/admin/organizations/{org}/invitations"
    await client.post(url, json={"email": "a@example.com", "role": "member"})

    again = await client.post(url, json={"email": "a@example.com", "role": "member"})
    replaced = await client.post(
        url, json={"email": "a@example.com", "role": "owner", "replace": True}
    )

    assert again.json()["error"]["code"] == "pending_invitation"
    assert replaced.status_code == 201
    async with in_context(owner_conn, org_id=org):
        cur = await owner_conn.execute(
            "select role, revoked_at is not null as revoked from invitations"
            " where organization_id = %s order by created_at",
            (org,),
        )
        rows = await cur.fetchall()
    assert rows == [{"role": "member", "revoked": True}, {"role": "owner", "revoked": False}]


async def test_reset_link_for_any_active_user(
    admin: tuple[httpx.AsyncClient, uuid.UUID],
    owner_conn: AppConnection,
    test_database: HarnessDatabase,
) -> None:
    client, admin_id = admin
    user = await create_user(owner_conn)

    response = await client.post(f"/api/admin/users/{user}/reset-link")

    assert response.status_code == 200
    token = response.json()["url"].rsplit("/reset-password/", 1)[1]
    cur = await owner_conn.execute(
        "select user_id from password_reset_tokens where token_hash = %s", (reset_hash(token),)
    )
    assert await cur.fetchone() == {"user_id": user}
    audits = _platform_audit(test_database.name, "auth.password_reset_link_created")
    by_admin = [a["metadata"] for a in audits if a["actor_user_id"] == admin_id]
    assert {"user_id": str(user)} in by_admin


async def test_deactivate_signs_out_and_reactivate_restores(
    admin: tuple[httpx.AsyncClient, uuid.UUID],
    owner_conn: AppConnection,
    app_conn: AppConnection,
    test_database: HarnessDatabase,
) -> None:
    client, admin_id = admin
    user = await create_user(owner_conn)
    await sessions.create_session(app_conn, user, "test")

    deactivated = await client.post(f"/api/admin/users/{user}/deactivate")
    cur = await owner_conn.execute(
        "select count(*) as n from user_sessions where user_id = %s and revoked_at is null",
        (user,),
    )
    sessions_left = await cur.fetchone()
    reset_refused = await client.post(f"/api/admin/users/{user}/reset-link")
    reactivated = await client.post(f"/api/admin/users/{user}/reactivate")

    assert deactivated.status_code == 200
    assert sessions_left == {"n": 0}
    assert reset_refused.json()["error"]["code"] == "user_inactive"
    assert reactivated.status_code == 200
    cur = await owner_conn.execute("select is_active from users where id = %s", (user,))
    assert await cur.fetchone() == {"is_active": True}
    [off] = _platform_audit(test_database.name, "admin.user_deactivated")
    assert off["actor_user_id"] == admin_id
    assert off["metadata"] == {"user_id": str(user)}


async def test_admin_cannot_deactivate_themselves(
    admin: tuple[httpx.AsyncClient, uuid.UUID],
) -> None:
    client, admin_id = admin

    response = await client.post(f"/api/admin/users/{admin_id}/deactivate")

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "cannot_deactivate_self"


# Org admins: reset links for their own members


async def _org_with_admin(
    owner_conn: AppConnection, app_conn: AppConnection, client: httpx.AsyncClient, role: str
) -> tuple[uuid.UUID, str]:
    slug = _slug()
    org = await create_org(owner_conn, "Eget AB", slug)
    caller = await create_user(owner_conn)
    await add_member(owner_conn, org, caller, role=role)
    await sign_in(app_conn, client, caller)
    return org, slug


async def test_org_admin_makes_a_reset_link_for_a_member_of_this_organization_only(
    client: httpx.AsyncClient, owner_conn: AppConnection, app_conn: AppConnection
) -> None:
    org, slug = await _org_with_admin(owner_conn, app_conn, client, "admin")
    member = await create_user(owner_conn)
    await add_member(owner_conn, org, member)
    membership = await _membership_id(owner_conn, org, member)

    listed = (await client.get(f"/api/o/{slug}/members")).json()["members"]
    response = await client.post(f"/api/o/{slug}/members/{membership}/reset-link")

    assert {m["user_id"]: m["can_reset_password"] for m in listed}[str(member)] is True
    assert response.status_code == 200
    token = response.json()["url"].rsplit("/reset-password/", 1)[1]
    cur = await owner_conn.execute(
        "select user_id from password_reset_tokens where token_hash = %s", (reset_hash(token),)
    )
    assert await cur.fetchone() == {"user_id": member}
    [audit] = await _audit(owner_conn, org, "member.password_reset_link_created")
    assert audit["target_id"] == membership


async def test_org_admin_cannot_reset_someone_who_belongs_to_another_organization(
    client: httpx.AsyncClient, owner_conn: AppConnection, app_conn: AppConnection
) -> None:
    org, slug = await _org_with_admin(owner_conn, app_conn, client, "admin")
    member = await create_user(owner_conn)
    await add_member(owner_conn, org, member)
    other = await create_org(owner_conn, "Annan AB", _slug())
    await add_member(owner_conn, other, member, status="deactivated")
    membership = await _membership_id(owner_conn, org, member)

    listed = (await client.get(f"/api/o/{slug}/members")).json()["members"]
    response = await client.post(f"/api/o/{slug}/members/{membership}/reset-link")

    assert {m["user_id"]: m["can_reset_password"] for m in listed}[str(member)] is False
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "reset_other_organizations"


async def test_org_admin_cannot_reset_a_member_whose_mailbox_is_connected_here(
    client: httpx.AsyncClient, owner_conn: AppConnection, app_conn: AppConnection
) -> None:
    """Signed in as the member, the admin would read their mail in full, whatever share
    level the member chose: the platform admin makes that link instead."""
    org, slug = await _org_with_admin(owner_conn, app_conn, client, "admin")
    member = await create_user(owner_conn)
    await add_member(owner_conn, org, member)
    membership = await _membership_id(owner_conn, org, member)
    async with in_context(owner_conn, user_id=member):
        cur = await owner_conn.execute(
            "insert into mail_accounts (user_id, provider, email_address, provider_account_id)"
            " values (%s, 'microsoft', %s, %s) returning id",
            (member, f"privat.{uuid.uuid4().hex[:8]}@example.com", uuid.uuid4().hex),
        )
        account = (await cur.fetchone())["id"]
    async with in_context(owner_conn, org_id=org, user_id=member):
        await owner_conn.execute(
            "insert into mail_account_org_links (organization_id, mail_account_id, user_id,"
            " share_level) values (%s, %s, %s, 'metadata')",
            (org, account, member),
        )

    listed = (await client.get(f"/api/o/{slug}/members")).json()["members"]
    response = await client.post(f"/api/o/{slug}/members/{membership}/reset-link")

    assert {m["user_id"]: m["can_reset_password"] for m in listed}[str(member)] is False
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "reset_member_has_mailbox"
    cur = await owner_conn.execute(
        "select count(*) as n from password_reset_tokens where user_id = %s", (member,)
    )
    assert await cur.fetchone() == {"n": 0}


async def test_a_reset_link_dies_when_the_member_joins_another_organization(
    client: httpx.AsyncClient, owner_conn: AppConnection, app_conn: AppConnection
) -> None:
    """The "this organization only" check runs when the link is made; joining another
    organization within the link's hour must not hand that organization to this admin."""
    org, slug = await _org_with_admin(owner_conn, app_conn, client, "admin")
    member = await create_user(owner_conn)
    await add_member(owner_conn, org, member)
    membership = await _membership_id(owner_conn, org, member)
    response = await client.post(f"/api/o/{slug}/members/{membership}/reset-link")
    token = response.json()["url"].rsplit("/reset-password/", 1)[1]

    other = await create_org(owner_conn, "Partner AB", _slug())
    await add_member(owner_conn, other, member)
    client.cookies.clear()
    used = await client.post(
        f"/api/auth/password-reset/{token}", json={"password": "ett lösenord för att ta över"}
    )

    assert used.status_code == 404
    assert used.json()["error"]["code"] == "reset_link_invalid"


async def test_org_admin_cannot_reset_an_owner_or_themselves(
    client: httpx.AsyncClient, owner_conn: AppConnection, app_conn: AppConnection
) -> None:
    org, slug = await _org_with_admin(owner_conn, app_conn, client, "admin")
    owner = await create_user(owner_conn)
    await add_member(owner_conn, org, owner, role="owner")
    members = (await client.get(f"/api/o/{slug}/members")).json()["members"]
    [caller] = [m["id"] for m in members if m["is_self"]]

    on_owner = await client.post(
        f"/api/o/{slug}/members/{await _membership_id(owner_conn, org, owner)}/reset-link"
    )
    on_self = await client.post(f"/api/o/{slug}/members/{caller}/reset-link")

    assert on_owner.status_code == 403
    assert on_self.json()["error"]["code"] == "reset_self"


async def test_members_without_manage_rights_get_no_reset_links(
    client: httpx.AsyncClient, owner_conn: AppConnection, app_conn: AppConnection
) -> None:
    org, slug = await _org_with_admin(owner_conn, app_conn, client, "member")
    other = await create_user(owner_conn)
    await add_member(owner_conn, org, other)

    response = await client.post(
        f"/api/o/{slug}/members/{await _membership_id(owner_conn, org, other)}/reset-link"
    )

    assert response.status_code == 403


async def test_org_admin_cannot_reset_the_platform_admin(
    admin: tuple[httpx.AsyncClient, uuid.UUID],
    owner_conn: AppConnection,
    app_conn: AppConnection,
) -> None:
    client, admin_id = admin
    slug = _slug()
    org = await create_org(owner_conn, "Admin AB", slug)
    await add_member(owner_conn, org, admin_id, role="member")
    org_admin = await create_user(owner_conn)
    await add_member(owner_conn, org, org_admin, role="owner")
    await sign_in(app_conn, client, org_admin)

    response = await client.post(
        f"/api/o/{slug}/members/{await _membership_id(owner_conn, org, admin_id)}/reset-link"
    )

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "reset_other_organizations"


async def test_shows_which_provider_a_user_signs_in_with(
    admin: tuple[httpx.AsyncClient, uuid.UUID], owner_conn: AppConnection
) -> None:
    """A Google-only user (#124) is not listed as Microsoft, and the other way round."""
    client, _ = admin
    google_user = await create_user(owner_conn)
    microsoft_user = await create_user(owner_conn)
    for user_id, provider, tenant in (
        (google_user, "google", "https://accounts.google.com"),
        (microsoft_user, "microsoft", str(uuid.uuid4())),
    ):
        await owner_conn.execute(
            "insert into user_identities (user_id, provider, tenant_id, object_id, email_at_link)"
            " values (%s, %s, %s, %s, 'fiktiv@example.com')",
            (user_id, provider, tenant, uuid.uuid4().hex),
        )

    body = (await client.get("/api/admin/users")).json()

    flags = {
        u["id"]: (u["has_microsoft"], u["has_google"])
        for u in body["users"]
        if u["id"] in (str(google_user), str(microsoft_user))
    }
    assert flags == {str(google_user): (False, True), str(microsoft_user): (True, False)}
