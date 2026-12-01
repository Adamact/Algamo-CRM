"""Invitation links, admin side (#24)."""

import uuid
from datetime import UTC, datetime, timedelta

import httpx
import pytest

from crm.core import clock
from crm.security import ratelimit
from crm.tenant.invitations import MAX_PENDING, hash_token

from .conftest import AppConnection
from .tenancy import add_member, create_user, in_context
from .test_members import Org, as_user, make_org

pytestmark = pytest.mark.integration


@pytest.fixture
async def org(owner_conn: AppConnection) -> Org:
    return await make_org(owner_conn, "Inbjudande AB")


def token_of(url: str) -> str:
    return url.rsplit("/invite/", 1)[1]


async def lookup(app: AppConnection, token: str) -> dict | None:
    cur = await app.execute("select * from crm_lookup_invitation(%s)", (hash_token(token),))
    return await cur.fetchone()


async def invite(
    client: httpx.AsyncClient, org: Org, email: str = "ny.medlem@example.com", **extra: object
) -> httpx.Response:
    return await client.post(
        f"/api/o/{org.slug}/invitations", json={"email": email, "role": "member", **extra}
    )


async def test_create_returns_the_link_once_and_stores_only_the_hash(
    client: httpx.AsyncClient, owner_conn: AppConnection, app_conn: AppConnection, org: Org
) -> None:
    await as_user(app_conn, client, org.admin)

    response = await invite(client, org, "  Ny.Medlem@Example.com ", message="Välkommen & hej?")

    assert response.status_code == 200
    body = response.json()
    assert body["url"].startswith("http://localhost:5173/invite/")
    token = token_of(body["url"])
    assert body["invitation"]["email"] == "ny.medlem@example.com"
    assert body["invitation"]["state"] == "pending"
    found = await lookup(app_conn, token)
    assert found is not None
    assert (found["state"], found["email"], found["organization_slug"]) == (
        "valid",
        "ny.medlem@example.com",
        org.slug,
    )
    async with in_context(owner_conn, org_id=org.id):
        for table in ("invitations", "record_events", "audit_log"):
            cur = await owner_conn.execute(f"select row_to_json(t)::text as j from {table} t")  # noqa: S608
            dump = " ".join(row["j"] for row in await cur.fetchall())
            assert token not in dump, table
        cur = await owner_conn.execute(
            "select count(*) as n from record_events where entity_type = 'invitation'"
            " and field = 'token_hash'"
        )
        assert await cur.fetchone() == {"n": 0}
        cur = await owner_conn.execute(
            "select metadata from audit_log where organization_id = %s"
            " and action = 'member.invited'",
            (org.id,),
        )
        assert [r["metadata"] for r in await cur.fetchall()] == [
            {"email": "ny.medlem@example.com", "role": "member"}
        ]
    # Listing never shows the link again.
    listed = await client.get(f"/api/o/{org.slug}/invitations")
    assert token not in listed.text
    assert "url" not in listed.json()["invitations"][0]


@pytest.mark.parametrize(
    "email",
    [
        "a@example.com,b@example.com",
        "a@example.com; b@example.com",
        "a@example.com b@example.com",
        "Ny Medlem <ny.medlem@example.com>",
        "ny.medlem@example",
        "ny.medlem@@example.com",
        "ny.medlem",
    ],
)
async def test_only_a_single_address_can_be_invited(
    client: httpx.AsyncClient, app_conn: AppConnection, org: Org, email: str
) -> None:
    await as_user(app_conn, client, org.admin)

    response = await invite(client, org, email)

    assert response.status_code == 422, response.text
    assert response.json()["error"]["fields"] == {"email": "value_error"}


@pytest.mark.parametrize("who", ["member", "reader"])
async def test_members_and_readers_cannot_invite(
    client: httpx.AsyncClient, app_conn: AppConnection, org: Org, who: str
) -> None:
    await as_user(app_conn, client, getattr(org, who))

    assert (await invite(client, org)).status_code == 403


async def test_only_owners_invite_owners(
    client: httpx.AsyncClient, app_conn: AppConnection, org: Org
) -> None:
    await as_user(app_conn, client, org.admin)
    assert (await invite(client, org, role="owner")).status_code == 403

    await as_user(app_conn, client, org.owner)
    assert (await invite(client, org, role="owner")).status_code == 200


async def test_rotate_and_revoke_invalidate_the_link(
    client: httpx.AsyncClient, owner_conn: AppConnection, app_conn: AppConnection, org: Org
) -> None:
    await as_user(app_conn, client, org.admin)
    created = (await invite(client, org)).json()
    first = token_of(created["url"])
    invitation = created["invitation"]["id"]

    rotated = await client.post(f"/api/o/{org.slug}/invitations/{invitation}/rotate")
    second = token_of(rotated.json()["url"])
    assert second != first
    assert await lookup(app_conn, first) is None
    assert (await lookup(app_conn, second))["state"] == "valid"  # type: ignore[index]

    revoked = await client.post(f"/api/o/{org.slug}/invitations/{invitation}/revoke")
    assert revoked.json()["invitation"]["state"] == "revoked"
    assert (await lookup(app_conn, second))["state"] == "revoked"  # type: ignore[index]
    async with in_context(owner_conn, org_id=org.id):
        cur = await owner_conn.execute(
            "select action from audit_log where organization_id = %s and action like 'invite.%%'"
            " order by occurred_at",
            (org.id,),
        )
        assert [r["action"] for r in await cur.fetchall()] == ["invite.rotated", "invite.revoked"]
        cur = await owner_conn.execute(
            "select distinct field from record_events where entity_id = %s and action = 'updated'",
            (uuid.UUID(invitation),),
        )
        fields = {r["field"] for r in await cur.fetchall()}
    assert {"expires_at", "revoked_at"} <= fields
    assert "token_hash" not in fields


async def test_expired_links_report_expired(
    client: httpx.AsyncClient, app_conn: AppConnection, org: Org
) -> None:
    await as_user(app_conn, client, org.admin)
    past = datetime.now(UTC) - timedelta(days=20)
    with clock.freeze(past):
        created = (await invite(client, org)).json()

    assert (await lookup(app_conn, token_of(created["url"])))["state"] == "expired"  # type: ignore[index]
    listed = (await client.get(f"/api/o/{org.slug}/invitations")).json()["invitations"]
    assert listed[0]["state"] == "expired"


async def test_active_members_and_pending_duplicates(
    client: httpx.AsyncClient, owner_conn: AppConnection, app_conn: AppConnection, org: Org
) -> None:
    existing = await create_user(owner_conn)
    await owner_conn.execute(
        "update users set email = 'redan.har@example.com' where id = %s", (existing,)
    )
    await add_member(owner_conn, org.id, existing)
    await as_user(app_conn, client, org.admin)

    member = await invite(client, org, "Redan.Har@example.com")
    assert (member.status_code, member.json()["error"]["code"]) == (409, "already_member")
    assert member.json()["error"]["email"] == "redan.har@example.com"

    first = await invite(client, org, "dubbel@example.com")
    again = await invite(client, org, "dubbel@example.com")
    assert (again.status_code, again.json()["error"]["code"]) == (409, "pending_invitation")
    replaced = await invite(client, org, "dubbel@example.com", replace=True)
    assert replaced.status_code == 200
    assert (await lookup(app_conn, token_of(first.json()["url"])))["state"] == "revoked"  # type: ignore[index]


async def test_at_most_fifty_pending(
    client: httpx.AsyncClient, app_conn: AppConnection, org: Org, monkeypatch: pytest.MonkeyPatch
) -> None:
    # More than the invite_create rate limit (30 per hour, #109) allows: lift it here.
    monkeypatch.setitem(ratelimit.DEFAULTS, "invite_create", ratelimit.Limit(1000, 3600, "org"))
    await as_user(app_conn, client, org.admin)
    for n in range(MAX_PENDING):
        assert (await invite(client, org, f"person{n}@example.com")).status_code == 200

    response = await invite(client, org, "en.till@example.com")

    assert (response.status_code, response.json()["error"]["code"]) == (409, "too_many_invitations")


async def test_invitations_of_a_deactivated_creator_stay_valid(
    client: httpx.AsyncClient, owner_conn: AppConnection, app_conn: AppConnection, org: Org
) -> None:
    await as_user(app_conn, client, org.admin)
    created = (await invite(client, org)).json()
    async with in_context(owner_conn, org_id=org.id):
        await owner_conn.execute(
            "update memberships set status = 'deactivated' where user_id = %s", (org.admin,)
        )

    await as_user(app_conn, client, org.owner)
    [listed] = (await client.get(f"/api/o/{org.slug}/invitations")).json()["invitations"]
    assert listed["created_by"]["active"] is False
    assert (await lookup(app_conn, token_of(created["url"])))["state"] == "valid"  # type: ignore[index]
