"""`get_org_context` through the real API: /api/o/{slug}/context and /api/me/organizations."""

import uuid
from datetime import UTC, datetime, timedelta

import httpx
import pytest

from crm.auth.permissions import MATRIX
from crm.core import clock

from .conftest import AppConnection
from .tenancy import add_member, create_org, create_user, in_context, sign_in

pytestmark = pytest.mark.integration


def _slug() -> str:
    return f"org-{uuid.uuid4().hex[:10]}"


def _without_request_id(body: dict[str, dict[str, object]]) -> dict[str, object]:
    return {k: v for k, v in body["error"].items() if k != "request_id"}


async def test_member_gets_the_context(
    client: httpx.AsyncClient, owner_conn: AppConnection, app_conn: AppConnection
) -> None:
    slug = _slug()
    org = await create_org(owner_conn, "Exempel Förening", slug)
    user = await create_user(owner_conn)
    await add_member(owner_conn, org, user, role="admin")
    await sign_in(app_conn, client, user)

    response = await client.get(f"/api/o/{slug}/context")

    assert response.status_code == 200
    assert response.json() == {
        "organization": {
            "id": str(org),
            "name": "Exempel Förening",
            "slug": slug,
            "kind": "company",
            "locale": "sv",
            "time_zone": "Europe/Stockholm",
            "currency": "SEK",
            "accent_color": "slate",
            "offboarding_scheduled_at": None,
        },
        "membership": {"role": "admin", "title": None},
        "permissions": sorted(MATRIX["admin"]),
        "support": None,
    }


async def test_non_member_and_unknown_slug_get_identical_404s(
    client: httpx.AsyncClient, owner_conn: AppConnection, app_conn: AppConnection
) -> None:
    slug = _slug()
    org = await create_org(owner_conn, "Någon annans AB", slug)
    member, outsider = await create_user(owner_conn), await create_user(owner_conn)
    await add_member(owner_conn, org, member)
    await sign_in(app_conn, client, outsider)

    other_org = await client.get(f"/api/o/{slug}/context")
    unknown = await client.get(f"/api/o/{_slug()}/context")

    assert other_org.status_code == unknown.status_code == 404
    assert _without_request_id(other_org.json()) == _without_request_id(unknown.json())
    assert _without_request_id(unknown.json()) == {"code": "not_found"}


async def test_anonymous_request_is_401(client: httpx.AsyncClient) -> None:
    response = await client.get(f"/api/o/{_slug()}/context")

    assert response.status_code == 401


async def test_archived_organization_is_not_found(
    client: httpx.AsyncClient, owner_conn: AppConnection, app_conn: AppConnection
) -> None:
    slug = _slug()
    org = await create_org(owner_conn, "Arkiverad AB", slug)
    user = await create_user(owner_conn)
    await add_member(owner_conn, org, user)
    # The update policy applies to the owner too (FORCE): set the organization.
    async with in_context(owner_conn, org_id=org):
        await owner_conn.execute(
            "update organizations set archived_at = now() where id = %s", (org,)
        )
    await sign_in(app_conn, client, user)

    assert (await client.get(f"/api/o/{slug}/context")).status_code == 404


async def test_role_and_status_changes_apply_on_the_next_request(
    client: httpx.AsyncClient, owner_conn: AppConnection, app_conn: AppConnection
) -> None:
    slug = _slug()
    org = await create_org(owner_conn, "Rotera AB", slug)
    user = await create_user(owner_conn)
    await add_member(owner_conn, org, user, role="member")
    await sign_in(app_conn, client, user)
    assert (await client.get(f"/api/o/{slug}/context")).json()["membership"]["role"] == "member"

    async with in_context(owner_conn, org_id=org):
        await owner_conn.execute(
            "update memberships set role = 'admin' where organization_id = %s", (org,)
        )
    assert (await client.get(f"/api/o/{slug}/context")).json()["membership"]["role"] == "admin"

    async with in_context(owner_conn, org_id=org):
        await owner_conn.execute(
            "update memberships set status = 'deactivated' where organization_id = %s", (org,)
        )
    response = await client.get(f"/api/o/{slug}/context")
    assert response.status_code == 403
    assert _without_request_id(response.json()) == {
        "code": "membership_deactivated",
        "organization_name": "Rotera AB",
    }


async def test_activity_is_recorded_at_most_hourly(
    client: httpx.AsyncClient, owner_conn: AppConnection, app_conn: AppConnection
) -> None:
    slug = _slug()
    org = await create_org(owner_conn, "Aktiv AB", slug)
    user = await create_user(owner_conn)
    await add_member(owner_conn, org, user)
    await sign_in(app_conn, client, user)

    async def seen() -> tuple[datetime | None, uuid.UUID | None]:
        async with in_context(owner_conn, org_id=org):
            cur = await owner_conn.execute(
                "select m.last_seen_at, u.last_active_organization_id from memberships m"
                " join users u on u.id = m.user_id where m.organization_id = %s",
                (org,),
            )
            row = await cur.fetchone()
        assert row is not None
        return row["last_seen_at"], row["last_active_organization_id"]

    start = datetime.now(UTC).replace(microsecond=0)
    with clock.freeze(start):
        await client.get(f"/api/o/{slug}/context")
    assert await seen() == (start, org)

    with clock.freeze(start + timedelta(minutes=30)):
        await client.get(f"/api/o/{slug}/context")
    assert (await seen())[0] == start

    with clock.freeze(start + timedelta(minutes=61)):
        await client.get(f"/api/o/{slug}/context")
    assert (await seen())[0] == start + timedelta(minutes=61)


async def test_me_organizations_lists_only_my_memberships(
    client: httpx.AsyncClient, owner_conn: AppConnection, app_conn: AppConnection
) -> None:
    a_slug, b_slug, c_slug = _slug(), _slug(), _slug()
    a = await create_org(owner_conn, "Örebro Förening", a_slug)
    b = await create_org(owner_conn, "Algamo Test AB", b_slug)
    c = await create_org(owner_conn, "Främmande AB", c_slug)
    me, colleague = await create_user(owner_conn), await create_user(owner_conn)
    await add_member(owner_conn, a, me, role="owner")
    await add_member(owner_conn, b, me, status="deactivated")
    await add_member(owner_conn, a, colleague)
    await add_member(owner_conn, b, colleague)
    await add_member(owner_conn, c, colleague)
    await owner_conn.execute(
        "update users set last_active_organization_id = %s where id = %s", (a, me)
    )
    await sign_in(app_conn, client, me)

    response = await client.get("/api/me/organizations")

    assert response.status_code == 200
    body = response.json()
    assert body["last_active_organization_id"] == str(a)
    assert sorted((o["slug"], o["role"], o["status"]) for o in body["organizations"]) == sorted(
        [(a_slug, "owner", "active"), (b_slug, "member", "deactivated")]
    )


async def test_me_organizations_is_empty_without_memberships(
    client: httpx.AsyncClient, owner_conn: AppConnection, app_conn: AppConnection
) -> None:
    await sign_in(app_conn, client, await create_user(owner_conn))

    response = await client.get("/api/me/organizations")

    assert response.json() == {
        "organizations": [],
        "last_active_organization_id": None,
        "support": [],
    }
