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


def _unused(_: Any) -> None:  # keeps the fixture imports referenced for linters
    del _
