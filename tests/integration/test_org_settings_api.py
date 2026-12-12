"""Organization settings through the API (#23)."""

import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass

import httpx
import pytest
from pydantic import BaseModel

from crm.core.db import Database
from crm.tenant.settings import (
    get_org_settings,
    register_settings_section,
    unregister_settings_section,
    update_org_settings,
)
from crm.tenant.tx import org_tx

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


@pytest.fixture
async def org(owner_conn: AppConnection) -> Org:
    slug = f"org-{uuid.uuid4().hex[:10]}"
    org_id = await create_org(owner_conn, "Inställd AB", slug)
    users = {}
    for role in ("owner", "admin", "member", "read_only"):
        users[role] = await create_user(owner_conn)
        await add_member(owner_conn, org_id, users[role], role=role)
    return Org(org_id, slug, users["owner"], users["admin"], users["member"], users["read_only"])


async def as_user(app: AppConnection, client: httpx.AsyncClient, user: uuid.UUID) -> None:
    client.cookies.clear()
    await sign_in(app, client, user)


async def general(client: httpx.AsyncClient, slug: str) -> dict:
    response = await client.get(f"/api/o/{slug}/settings/general")
    assert response.status_code == 200
    return response.json()


async def test_admin_changes_the_general_settings_with_history_and_audit(
    client: httpx.AsyncClient, owner_conn: AppConnection, app_conn: AppConnection, org: Org
) -> None:
    await as_user(app_conn, client, org.admin)
    before = await general(client, org.slug)
    assert (before["can_edit"], before["can_change_slug"]) == (True, False)

    response = await client.patch(
        f"/api/o/{org.slug}/settings/general",
        json={
            "name": "Örebro Förening",
            "kind": "association",
            "default_locale": "en",
            "time_zone": "Europe/Helsinki",
            "currency": "EUR",
            "accent_color": "teal",
            "expected_updated_at": before["updated_at"],
        },
    )

    assert response.status_code == 200
    after = response.json()
    assert (after["name"], after["kind"], after["time_zone"], after["currency"]) == (
        "Örebro Förening",
        "association",
        "Europe/Helsinki",
        "EUR",
    )
    assert after["updated_by"]["id"] == str(org.admin)
    context = (await client.get(f"/api/o/{org.slug}/context")).json()["organization"]
    assert (context["name"], context["locale"], context["accent_color"]) == (
        "Örebro Förening",
        "en",
        "teal",
    )
    async with in_context(owner_conn, org_id=org.id):
        cur = await owner_conn.execute(
            "select field from record_events where entity_id = %s and action = 'updated'",
            (org.id,),
        )
        fields = {row["field"] for row in await cur.fetchall()}
        cur = await owner_conn.execute(
            "select metadata from audit_log where organization_id = %s"
            " and action = 'org.settings_updated'",
            (org.id,),
        )
        audits = await cur.fetchall()
    assert {"name", "kind", "default_locale", "time_zone", "currency", "accent_color"} <= fields
    assert [a["metadata"]["keys"] for a in audits] == [
        ["accent_color", "currency", "default_locale", "kind", "name", "time_zone"]
    ]


async def test_one_orgs_default_language_does_not_change_anothers(
    client: httpx.AsyncClient, owner_conn: AppConnection, app_conn: AppConnection, org: Org
) -> None:
    """#134: the UI language resolves user choice -> organization default -> sv, so a
    member of two organizations sees each one in its own default."""
    other_id = await create_org(owner_conn, "Annan Förening", f"org-{uuid.uuid4().hex[:10]}")
    await add_member(owner_conn, other_id, org.admin, role="admin")
    cur = await owner_conn.execute("select slug from organizations where id = %s", (other_id,))
    other_slug = (await cur.fetchone())["slug"]  # type: ignore[index]
    await as_user(app_conn, client, org.admin)
    before = await general(client, org.slug)

    response = await client.patch(
        f"/api/o/{org.slug}/settings/general",
        json={"default_locale": "en", "expected_updated_at": before["updated_at"]},
    )

    assert response.status_code == 200, response.text
    contexts = {
        slug: (await client.get(f"/api/o/{slug}/context")).json()["organization"]["locale"]
        for slug in (org.slug, other_slug)
    }
    assert contexts == {org.slug: "en", other_slug: "sv"}


@pytest.mark.parametrize("role", ["member", "reader"])
async def test_members_and_readers_see_settings_read_only(
    client: httpx.AsyncClient, app_conn: AppConnection, org: Org, role: str
) -> None:
    await as_user(app_conn, client, getattr(org, role))
    current = await general(client, org.slug)

    response = await client.patch(
        f"/api/o/{org.slug}/settings/general",
        json={"name": "Kapad", "expected_updated_at": current["updated_at"]},
    )

    assert current["can_edit"] is False
    assert response.status_code == 403
    assert (await general(client, org.slug))["name"] == "Inställd AB"


async def test_stale_save_is_rejected(
    client: httpx.AsyncClient, app_conn: AppConnection, org: Org
) -> None:
    await as_user(app_conn, client, org.admin)
    read = await general(client, org.slug)
    first = await client.patch(
        f"/api/o/{org.slug}/settings/general",
        json={"name": "Första", "expected_updated_at": read["updated_at"]},
    )
    assert first.status_code == 200

    second = await client.patch(
        f"/api/o/{org.slug}/settings/general",
        json={"name": "Andra", "expected_updated_at": read["updated_at"]},
    )

    assert second.status_code == 409
    assert second.json()["error"]["code"] == "stale_write"
    assert (await general(client, org.slug))["name"] == "Första"


async def test_validation_errors_name_the_fields(
    client: httpx.AsyncClient, app_conn: AppConnection, org: Org
) -> None:
    await as_user(app_conn, client, org.admin)
    read = await general(client, org.slug)

    response = await client.patch(
        f"/api/o/{org.slug}/settings/general",
        json={"name": "A", "time_zone": "Mars/Olympus", "expected_updated_at": read["updated_at"]},
    )

    assert response.status_code == 422
    assert set(response.json()["error"]["fields"]) == {"name", "time_zone"}


async def test_only_the_owner_changes_the_slug(
    client: httpx.AsyncClient, owner_conn: AppConnection, app_conn: AppConnection, org: Org
) -> None:
    new = f"ny-{uuid.uuid4().hex[:8]}"
    await as_user(app_conn, client, org.admin)
    assert (
        await client.patch(f"/api/o/{org.slug}/settings/slug", json={"slug": new})
    ).status_code == 403

    await as_user(app_conn, client, org.owner)
    available = await client.get(
        f"/api/o/{org.slug}/settings/slug-availability", params={"slug": new}
    )
    assert available.json() == {"available": True, "reason": None}
    changed = await client.patch(f"/api/o/{org.slug}/settings/slug", json={"slug": new})

    assert changed.json() == {"slug": new}
    assert (await client.get(f"/api/o/{new}/context")).status_code == 200
    assert (await client.get(f"/api/o/{org.slug}/context")).status_code == 404
    async with in_context(owner_conn, org_id=org.id):
        cur = await owner_conn.execute(
            "select metadata from audit_log where organization_id = %s"
            " and action = 'org.slug_changed'",
            (org.id,),
        )
        assert [row["metadata"] for row in await cur.fetchall()] == [
            {"from_slug": org.slug, "to_slug": new}
        ]


async def test_slug_checks(
    client: httpx.AsyncClient, owner_conn: AppConnection, app_conn: AppConnection, org: Org
) -> None:
    taken = f"tagen-{uuid.uuid4().hex[:8]}"
    await create_org(owner_conn, "Upptagen AB", taken)
    await as_user(app_conn, client, org.owner)

    async def check(slug: str) -> dict:
        response = await client.get(
            f"/api/o/{org.slug}/settings/slug-availability", params={"slug": slug}
        )
        return response.json()

    assert await check(taken) == {"available": False, "reason": "slug_taken"}
    assert await check("admin") == {"available": False, "reason": "slug_reserved"}
    assert await check("Älgamo") == {"available": False, "reason": "slug_invalid"}
    assert await check(org.slug) == {"available": True, "reason": None}
    conflict = await client.patch(f"/api/o/{org.slug}/settings/slug", json={"slug": taken})
    assert (conflict.status_code, conflict.json()["error"]["code"]) == (409, "slug_taken")


class Colours(BaseModel):
    theme: str = "ljus"


class Reminders(BaseModel):
    days: int = 3


@pytest.fixture
def sections() -> AsyncIterator[None]:
    register_settings_section("testColours", Colours)
    register_settings_section("testReminders", Reminders, write_permission="members.manage")
    try:
        yield  # type: ignore[misc]
    finally:
        unregister_settings_section("testColours")
        unregister_settings_section("testReminders")


@pytest.mark.usefixtures("sections")
async def test_sections_default_and_update_independently(
    test_database: HarnessDatabase, owner_conn: AppConnection, org: Org
) -> None:
    db = Database(test_database.app_url, max_size=2)
    await db.open()
    try:
        ctx = make_ctx(db, org.id, org.owner)
        async with org_tx(ctx) as conn:
            assert await get_org_settings(conn, ctx, "testReminders") == Reminders()
        # Two sessions, each reading before the other writes: both changes persist.
        async with org_tx(ctx) as first, org_tx(ctx) as second:
            await get_org_settings(first, ctx, "testColours")
            await get_org_settings(second, ctx, "testReminders")
        async with org_tx(ctx) as conn:
            await update_org_settings(conn, ctx, "testColours", {"theme": "mörk"})
        async with org_tx(ctx) as conn:
            await update_org_settings(conn, ctx, "testReminders", {"days": 5})
        async with org_tx(ctx) as conn:
            assert await get_org_settings(conn, ctx, "testColours") == Colours(theme="mörk")
            assert await get_org_settings(conn, ctx, "testReminders") == Reminders(days=5)
    finally:
        await db.close()

    async with in_context(owner_conn, org_id=org.id):
        cur = await owner_conn.execute(
            "select field from record_events where entity_id = %s and field like 'settings.%%'",
            (org.id,),
        )
        assert sorted(row["field"] for row in await cur.fetchall()) == [
            "settings.testColours",
            "settings.testReminders",
        ]


@pytest.mark.usefixtures("sections")
async def test_section_endpoints_check_the_sections_permission(
    client: httpx.AsyncClient, app_conn: AppConnection, org: Org
) -> None:
    await as_user(app_conn, client, org.member)
    url = f"/api/o/{org.slug}/settings/sections"

    assert (await client.get(f"{url}/testReminders")).json() == {"days": 3}
    assert (await client.patch(f"{url}/testReminders", json={"days": 9})).status_code == 403
    assert (await client.get(f"{url}/nope")).status_code == 404

    await as_user(app_conn, client, org.admin)
    saved = await client.patch(f"{url}/testReminders", json={"days": 9})
    assert saved.json() == {"days": 9}
    invalid = await client.patch(f"{url}/testReminders", json={"days": "många"})
    assert invalid.status_code == 422
    assert set(invalid.json()["error"]["fields"]) == {"days"}
