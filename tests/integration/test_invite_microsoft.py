""" "Gå med med Microsoft" on an invitation (#25), with Microsoft replaced by the fake from
the #7 tests."""

import uuid
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from fastapi import FastAPI

from crm.auth.microsoft import PURPOSE_SCOPES
from crm.auth.sessions import DEV_COOKIE_NAME
from crm.security.forbidden_scopes import FORBIDDEN_MAIL_SCOPES
from crm.tenant.invitations import hash_token

from .conftest import AppConnection
from .tenancy import add_member, create_org, create_user, in_context
from .test_auth_microsoft import WORK_TENANT, FakeMicrosoft, client, fake, ms_app  # noqa: F401

PASSWORD = "ett mycket långt lösenord 42"  # noqa: S105 - fictional test password

pytestmark = pytest.mark.integration


@pytest.fixture(autouse=True)
def _own_rate_limit_bucket(ms_app: FastAPI) -> None:  # noqa: F811
    ms_app.state.rate_limit_namespace = f"crm:test:{uuid.uuid4().hex}"


async def invitation(
    owner: AppConnection, require_email_match: bool = True
) -> tuple[str, str, str]:
    """An organization with one pending invitation; returns (token, email, slug)."""
    slug = f"org-{uuid.uuid4().hex[:10]}"
    org = await create_org(owner, "Microsoftbolaget", slug)
    admin = await create_user(owner)
    await add_member(owner, org, admin, role="admin")
    token = uuid.uuid4().hex
    address = f"ms.{uuid.uuid4().hex[:8]}@example.test"
    async with in_context(owner, org_id=org):
        await owner.execute(
            "insert into invitations (organization_id, email, role, token_hash,"
            " require_email_match, created_by_user_id) values (%s, %s, 'member', %s, %s, %s)",
            (org, address, hash_token(token), require_email_match, admin),
        )
    return token, address, slug


async def start(client: httpx.AsyncClient, fake: FakeMicrosoft, token: str) -> dict[str, str]:  # noqa: F811
    response = await client.get(f"/api/invitations/{token}/microsoft")
    assert response.status_code == 302, response.text
    query = {k: v[0] for k, v in parse_qs(urlsplit(response.headers["location"]).query).items()}
    fake.nonce = query["nonce"]
    return query


async def callback(client: httpx.AsyncClient, state: str, **params: str) -> httpx.Response:  # noqa: F811
    return await client.get(
        "/api/auth/microsoft/callback", params={"code": "auth-code", "state": state, **params}
    )


def test_joining_asks_only_for_the_sign_in_scopes() -> None:
    assert PURPOSE_SCOPES["invite"] == ("openid", "profile", "email", "User.Read")
    assert not any(scope.startswith("Mail.") for scope in PURPOSE_SCOPES["invite"])
    assert not set(PURPOSE_SCOPES["invite"]) & set(FORBIDDEN_MAIL_SCOPES)


async def test_new_microsoft_user_is_created_linked_and_joins(
    client: httpx.AsyncClient,  # noqa: F811
    fake: FakeMicrosoft,  # noqa: F811
    owner_conn: AppConnection,
) -> None:
    token, address, slug = await invitation(owner_conn)
    query = await start(client, fake, token)
    assert query["scope"] == "openid profile email User.Read"
    fake.claims = {"email": address, "xms_edov": True, "oid": "oid-ny"}

    response = await callback(client, query["state"])

    assert (response.status_code, response.headers["location"]) == (302, f"/o/{slug}")
    assert client.cookies.get(DEV_COOKIE_NAME)
    assert (await client.get(f"/api/o/{slug}/context")).status_code == 200
    cur = await owner_conn.execute(
        "select u.id, u.password_hash, i.tenant_id, i.object_id from users u"
        " join user_identities i on i.user_id = u.id where u.email = %s",
        (address,),
    )
    [row] = await cur.fetchall()
    assert (row["password_hash"], row["tenant_id"], row["object_id"]) == (
        None,
        WORK_TENANT,
        "oid-ny",
    )

    # A second sign-in with the same Microsoft account reuses the user.
    client.cookies.clear()
    again = await client.get("/api/auth/microsoft/start", params={"return_to": "/"})
    fake.nonce = parse_qs(urlsplit(again.headers["location"]).query)["nonce"][0]
    state = parse_qs(urlsplit(again.headers["location"]).query)["state"][0]
    signed_in = await callback(client, state)
    assert signed_in.status_code == 302
    session = (await client.get("/api/auth/session")).json()
    assert session["user"]["id"] == str(row["id"])
    await owner_conn.execute("delete from user_identities where user_id = %s", (row["id"],))


async def test_a_different_verified_email_is_refused(
    client: httpx.AsyncClient,  # noqa: F811
    fake: FakeMicrosoft,  # noqa: F811
    owner_conn: AppConnection,
) -> None:
    token, _, _ = await invitation(owner_conn)
    query = await start(client, fake, token)
    fake.claims = {"email": "nagon.annan@example.test", "xms_edov": True, "oid": "oid-x"}

    response = await callback(client, query["state"])

    assert response.headers["location"] == "/invite-return?error=invitation_email_mismatch"
    assert client.cookies.get(DEV_COOKIE_NAME) is None


async def test_admin_consent_errors_lead_back_to_the_invite_page(
    client: httpx.AsyncClient,  # noqa: F811
    fake: FakeMicrosoft,  # noqa: F811
    owner_conn: AppConnection,
) -> None:
    token, _, _ = await invitation(owner_conn)
    query = await start(client, fake, token)

    response = await callback(
        client,
        query["state"],
        error="access_denied",
        error_description="AADSTS90094: admin approval required",
    )

    assert response.headers["location"] == "/invite-return?error=admin_consent_required"


async def test_an_invalid_link_never_starts_a_flow(
    client: httpx.AsyncClient,  # noqa: F811
) -> None:
    response = await client.get("/api/invitations/ingen-sadan/microsoft")

    assert response.headers["location"] == "/invite-return?error=invitation_invalid"


async def _victim(owner: AppConnection) -> tuple[uuid.UUID, str]:
    """An existing CRM account (a password user, with a live session)."""
    email = f"offer.{uuid.uuid4().hex[:8]}@example.test"
    cur = await owner.execute(
        "insert into users (email, display_name, password_hash) values (%s, 'Offer', 'x')"
        " returning id",
        (email,),
    )
    row = await cur.fetchone()
    assert row is not None
    return row["id"], email


async def _relaxed_invitation_for(owner: AppConnection, email: str) -> tuple[str, str]:
    """What any org admin can create: `require_email_match: false`, any address."""
    slug = f"org-{uuid.uuid4().hex[:10]}"
    org = await create_org(owner, "Angriparbolaget", slug)
    admin = await create_user(owner)
    await add_member(owner, org, admin, role="admin")
    token = uuid.uuid4().hex
    async with in_context(owner, org_id=org):
        await owner.execute(
            "insert into invitations (organization_id, email, role, token_hash,"
            " require_email_match, created_by_user_id) values (%s, %s, 'read_only', %s, false, %s)",
            (org, email, hash_token(token), admin),
        )
    return token, slug


async def _identity_owners(owner: AppConnection, object_id: str) -> list[uuid.UUID]:
    cur = await owner.execute(
        "select user_id from user_identities where object_id = %s", (object_id,)
    )
    return [row["user_id"] for row in await cur.fetchall()]


async def test_relaxed_invitation_never_links_to_the_invited_address_account(
    client: httpx.AsyncClient,  # noqa: F811
    fake: FakeMicrosoft,  # noqa: F811
    owner_conn: AppConnection,
) -> None:
    """Security review 2026-12-06, finding 1: an admin invites someone else's address with
    the match off and joins with their own Microsoft account."""
    victim_id, victim_email = await _victim(owner_conn)
    token, slug = await _relaxed_invitation_for(owner_conn, victim_email)
    query = await start(client, fake, token)
    attacker_email = f"angripare.{uuid.uuid4().hex[:8]}@example.test"
    fake.claims = {"email": attacker_email, "xms_edov": True, "oid": "oid-angripare"}

    response = await callback(client, query["state"])

    # The attacker joins as themselves, never as the victim.
    assert response.headers["location"] == f"/o/{slug}"
    session = (await client.get("/api/auth/session")).json()
    assert session["user"]["id"] != str(victim_id)
    assert session["user"]["email"] == attacker_email
    assert victim_id not in await _identity_owners(owner_conn, "oid-angripare")


async def test_relaxed_invitation_with_an_unverified_email_is_refused(
    client: httpx.AsyncClient,  # noqa: F811
    fake: FakeMicrosoft,  # noqa: F811
    owner_conn: AppConnection,
) -> None:
    _, victim_email = await _victim(owner_conn)
    token, _ = await _relaxed_invitation_for(owner_conn, victim_email)
    query = await start(client, fake, token)
    fake.claims = {"email": victim_email, "xms_edov": False, "oid": "oid-overifierad"}

    response = await callback(client, query["state"])

    assert response.headers["location"] == "/invite-return?error=unverified_email"
    assert client.cookies.get(DEV_COOKIE_NAME) is None
    assert await _identity_owners(owner_conn, "oid-overifierad") == []


async def test_verified_owner_takes_over_an_account_preregistered_through_an_invitation(
    client: httpx.AsyncClient,  # noqa: F811
    fake: FakeMicrosoft,  # noqa: F811
    owner_conn: AppConnection,
) -> None:
    """Finding 2: the inviting admin registers a password for an address they do not own.
    When the real owner signs in with a verified Microsoft email, the password and the
    admin's sessions are gone."""
    token, address, _ = await invitation(owner_conn)
    attacker = httpx.AsyncClient(
        transport=client._transport,
        headers={**client.headers, "Origin": "http://localhost:5173"},
        base_url=str(client.base_url),
    )
    registered = await attacker.post(
        f"/api/invitations/{token}/register",
        json={"display_name": "Falsk", "password": PASSWORD},
    )
    assert registered.status_code == 200, registered.text
    assert (await attacker.get("/api/auth/session")).status_code == 200
    cur = await owner_conn.execute(
        "select id, email_unverified from users where email = %s", (address,)
    )
    row = await cur.fetchone()
    assert row is not None and row["email_unverified"] is True

    # The real owner signs in with Microsoft (plain sign-in, as after a later invitation).
    again = await client.get("/api/auth/microsoft/start", params={"return_to": "/"})
    params = parse_qs(urlsplit(again.headers["location"]).query)
    fake.nonce = params["nonce"][0]
    fake.claims = {"email": address, "xms_edov": True, "oid": "oid-agare"}
    signed_in = await callback(client, params["state"][0])

    assert signed_in.status_code == 302
    assert (await client.get("/api/auth/session")).json()["user"]["id"] == str(row["id"])
    cur = await owner_conn.execute(
        "select password_hash, email_unverified from users where id = %s", (row["id"],)
    )
    after = await cur.fetchone()
    assert after == {"password_hash": None, "email_unverified": False}
    # The pre-registered session is revoked; the password no longer works.
    assert (await attacker.get("/api/auth/session")).status_code == 401
    attacker.cookies.clear()
    login = await attacker.post(
        "/api/auth/login",
        json={"email": address, "password": PASSWORD},
    )
    assert login.status_code != 200
    await attacker.aclose()


def _unused(_: Any) -> None:  # keeps the fixture imports referenced for linters
    del _
