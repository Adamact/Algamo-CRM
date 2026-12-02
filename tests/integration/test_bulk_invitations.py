"""Bulk invitation links for "Ny period" (#32). Nothing is sent (R1)."""

import hashlib

import httpx
import pytest

from crm.security import ratelimit

from .conftest import AppConnection
from .tenancy import in_context
from .test_members import Org, as_user, make_org

pytestmark = pytest.mark.integration


@pytest.fixture
async def org(owner_conn: AppConnection) -> Org:
    return await make_org(owner_conn, "Ny period AB")


async def member_email(owner: AppConnection, org: Org) -> str:
    cur = await owner.execute("select email from users where id = %s", (org.member,))
    row = await cur.fetchone()
    assert row is not None
    email: str = row["email"]
    return email


async def test_one_invitation_per_valid_new_address_and_the_rest_reported(
    client: httpx.AsyncClient, owner_conn: AppConnection, app_conn: AppConnection, org: Org
) -> None:
    existing = await member_email(owner_conn, org)
    await as_user(app_conn, client, org.admin)
    pending = await client.post(
        f"/api/o/{org.slug}/invitations",
        json={"email": "redan.inbjuden@example.com", "role": "member"},
    )
    assert pending.status_code == 200, pending.text

    response = await client.post(
        f"/api/o/{org.slug}/invitations/bulk",
        json={
            "emails": [
                "asa.oberg@example.com",
                " Åke.Ström@Example.com ",
                "ASA.OBERG@example.com",
                "inte-en-adress",
                "",
                existing,
                "redan.inbjuden@example.com",
                "bo.ek@example.com",
            ],
            "role": "member",
            "message": "Välkommen till den nya perioden",
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()

    created = body["created"]
    assert [c["invitation"]["email"] for c in created] == [
        "asa.oberg@example.com",
        "åke.ström@example.com",
        "bo.ek@example.com",
    ]
    assert {c["invitation"]["role"] for c in created} == {"member"}
    assert {c["invitation"]["state"] for c in created} == {"pending"}
    urls = [c["url"] for c in created]
    assert len(set(urls)) == 3 and all("/invite/" in url for url in urls)
    assert body["skipped"] == [
        {"email": "asa.oberg@example.com", "reason": "duplicate"},
        {"email": "inte-en-adress", "reason": "invalid"},
        {"email": existing, "reason": "already_member"},
        {"email": "redan.inbjuden@example.com", "reason": "pending_invitation"},
    ]

    async with in_context(owner_conn, org_id=org.id):
        cur = await owner_conn.execute(
            "select email, token_hash, message from invitations where organization_id = %s"
            " and email = any(%s)",
            (org.id, [c["invitation"]["email"] for c in created]),
        )
        stored = {row["email"]: row for row in await cur.fetchall()}
        cur = await owner_conn.execute(
            "select count(*) as n from audit_log where organization_id = %s"
            " and action = 'member.invited' and actor_user_id = %s",
            (org.id, org.admin),
        )
        invited = await cur.fetchone()
    # Only the hash of each token is stored; one audit row per invitation (4 with the
    # single one above).
    for entry in created:
        token = entry["url"].rsplit("/", 1)[1]
        row = stored[entry["invitation"]["email"]]
        assert bytes(row["token_hash"]) == hashlib.sha256(token.encode("ascii")).digest()
        assert row["message"] == "Välkommen till den nya perioden"
    assert invited == {"n": 4}


async def test_roles_and_permissions(
    client: httpx.AsyncClient, app_conn: AppConnection, org: Org
) -> None:
    url = f"/api/o/{org.slug}/invitations/bulk"
    for user in (org.member, org.reader):
        await as_user(app_conn, client, user)
        refused = await client.post(url, json={"emails": ["ny@example.com"], "role": "member"})
        assert refused.status_code == 403

    await as_user(app_conn, client, org.admin)
    owners = await client.post(url, json={"emails": ["ny@example.com"], "role": "owner"})
    assert owners.status_code == 403
    assert (await client.post(url, json={"emails": [], "role": "member"})).status_code == 422
    too_many = [f"person{i}@example.com" for i in range(101)]
    assert (await client.post(url, json={"emails": too_many, "role": "member"})).status_code == 422
    assert (await client.get(f"/api/o/{org.slug}/invitations")).json()["invitations"] == []


async def test_the_pending_cap_still_applies(
    client: httpx.AsyncClient,
    app_conn: AppConnection,
    org: Org,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setitem(ratelimit.DEFAULTS, "invite_create", ratelimit.Limit(1000, 3600, "org"))
    await as_user(app_conn, client, org.admin)
    emails = [f"person{i}@example.com" for i in range(53)]
    response = await client.post(
        f"/api/o/{org.slug}/invitations/bulk", json={"emails": emails, "role": "read_only"}
    )
    body = response.json()
    assert len(body["created"]) == 50
    assert body["skipped"] == [
        {"email": email, "reason": "too_many_invitations"} for email in emails[50:]
    ]
