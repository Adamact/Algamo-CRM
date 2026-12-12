"""Support access for the platform admin (#33): granted by owners, temporary, re-checked on
every request, visible in history and the audit log, and never touching a mailbox."""

import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

import httpx
import pytest

from crm.core import clock
from crm.core.config import get_settings
from crm.core.db import Database
from crm.kunder.templates import seed_kunder_defaults
from crm.main import create_app
from crm.security.csrf import CSRF_HEADER
from crm.tenant import support_access
from crm.tenant.tx import system_tx
from integration.conftest import AppConnection, HarnessDatabase
from integration.tenancy import in_context
from integration.test_members import Org, as_user, make_org

pytestmark = pytest.mark.integration


@dataclass
class World:
    client: httpx.AsyncClient
    app_conn: AppConnection
    owner_conn: AppConnection
    db: Database
    org: Org
    other: Org
    platform_admin: uuid.UUID

    async def as_(self, user: uuid.UUID) -> httpx.AsyncClient:
        await as_user(self.app_conn, self.client, user)
        return self.client

    def url(self, path: str, org: Org | None = None) -> str:
        return f"/api/o/{(org or self.org).slug}{path}"


@pytest.fixture
async def world(
    test_database: HarnessDatabase,
    monkeypatch: pytest.MonkeyPatch,
    owner_conn: AppConnection,
    app_conn: AppConnection,
) -> AsyncIterator[World]:
    org = await make_org(owner_conn, "Kund AB")
    other = await make_org(owner_conn, "Annan Kund AB")
    db = Database(test_database.app_url, max_size=2)
    await db.open()
    for side in (org, other):
        async with system_tx(db, side.id) as conn:
            await seed_kunder_defaults(conn, side.id, "sales_b2b")
    cur = await owner_conn.execute(
        "insert into users (email, display_name) values (%s, 'Adam Support') returning id",
        (f"support-{uuid.uuid4().hex[:8]}@example.com",),
    )
    row = await cur.fetchone()
    assert row is not None
    admin = row["id"]
    monkeypatch.setenv("DATABASE_URL", test_database.app_url)
    monkeypatch.setenv("PLATFORM_ADMIN_USER_IDS", str(admin))
    get_settings.cache_clear()
    application = create_app()
    application.state.rate_limit_namespace = f"crm:test:{uuid.uuid4().hex}"
    try:
        async with (
            application.router.lifespan_context(application),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=application),
                base_url="http://test",
                headers={**CSRF_HEADER, "Origin": application.state.settings.app_base_url},
            ) as client,
        ):
            yield World(client, app_conn, owner_conn, db, org, other, admin)
    finally:
        await db.close()
        get_settings.cache_clear()


async def grant(w: World, level: str = "read_only", hours: int = 2) -> dict[str, Any]:
    client = await w.as_(w.org.owner)
    response = await client.post(
        w.url("/support-access"),
        json={"level": level, "hours": hours, "reason": "Importen ser konstig ut"},
    )
    assert response.status_code == 201, response.text
    grant: dict[str, Any] = response.json()["grant"]
    return grant


async def audit(w: World, org: Org, action: str) -> list[dict[str, Any]]:
    async with in_context(w.owner_conn, org_id=org.id):
        cur = await w.owner_conn.execute(
            "select actor_user_id, actor_type, target_id, metadata from audit_log"
            " where organization_id = %s and action = %s order by occurred_at",
            (org.id, action),
        )
        return list(await cur.fetchall())


async def test_without_a_grant_the_platform_admin_gets_404(world: World) -> None:
    w = world
    client = await w.as_(w.platform_admin)

    assert (await client.get(w.url("/context"))).status_code == 404
    assert (await client.get("/api/me/organizations")).json()["support"] == []


async def test_read_only_access_can_view_but_not_edit(world: World) -> None:
    w = world
    created = await grant(w, "read_only")
    assert created["granted_to"] == {"id": str(w.platform_admin), "name": "Adam Support"}
    assert created["status"] == "active"

    client = await w.as_(w.platform_admin)
    context = (await client.get(w.url("/context"))).json()
    assert context["membership"]["role"] == "read_only"
    assert context["support"]["level"] == "read_only"
    assert "records.write" not in context["permissions"]
    assert (await client.get(w.url("/companies"))).status_code == 200
    refused = await client.post(w.url("/companies"), json={"name": "Supportbolaget AB"})
    assert refused.status_code == 403

    switcher = (await client.get("/api/me/organizations")).json()
    assert switcher["organizations"] == []
    assert [o["slug"] for o in switcher["support"]] == [w.org.slug]
    # A grant opens only its own organization.
    assert (await client.get(w.url("/context", w.other))).status_code == 404

    granted = await audit(w, w.org, "support.granted")
    assert [(r["actor_user_id"], r["metadata"]["level"]) for r in granted] == [
        (w.org.owner, "read_only")
    ]
    # The session start is written once, as the support actor.
    started = await audit(w, w.org, "support.session_started")
    assert [(r["actor_user_id"], r["actor_type"]) for r in started] == [
        (w.platform_admin, "support")
    ]


async def test_read_write_access_edits_as_the_support_actor(world: World) -> None:
    w = world
    await grant(w, "read_write")
    client = await w.as_(w.platform_admin)

    response = await client.post(w.url("/companies"), json={"name": "Supportbolaget AB"})
    assert response.status_code == 201, response.text
    company = response.json()["company"]["id"]

    async with in_context(w.owner_conn, org_id=w.org.id):
        cur = await w.owner_conn.execute(
            "select distinct actor_type, actor_user_id from record_events"
            " where organization_id = %s and entity_id = %s",
            (w.org.id, company),
        )
        events = list(await cur.fetchall())
    assert events == [{"actor_type": "support", "actor_user_id": w.platform_admin}]
    requests = await audit(w, w.org, "http.request")
    assert {(r["actor_user_id"], r["actor_type"]) for r in requests} >= {
        (w.platform_admin, "support")
    }

    # The organization's own members see "{namn} (support)" (the frontend adds the suffix).
    client = await w.as_(w.org.member)
    items = (await client.get(w.url(f"/timeline/company/{company}"))).json()["items"]
    assert {(i["actor"]["type"], i["actor"]["name"]) for i in items} == {
        ("support", "Adam Support")
    }


async def test_revocation_ends_access_on_the_next_request(world: World) -> None:
    w = world
    created = await grant(w)
    client = await w.as_(w.platform_admin)
    assert (await client.get(w.url("/context"))).status_code == 200

    client = await w.as_(w.org.owner)
    revoked = await client.post(w.url(f"/support-access/{created['id']}/revoke"))
    assert revoked.status_code == 200
    assert revoked.json()["grant"]["status"] == "revoked"
    again = await client.post(w.url(f"/support-access/{created['id']}/revoke"))
    assert again.status_code == 409
    assert again.json()["error"]["code"] == "support_grant_not_active"

    client = await w.as_(w.platform_admin)
    assert (await client.get(w.url("/context"))).status_code == 404
    assert (await client.get("/api/me/organizations")).json()["support"] == []
    assert len(await audit(w, w.org, "support.revoked")) == 1


async def test_access_ends_at_expiry_and_the_job_logs_it_once(world: World) -> None:
    w = world
    created = await grant(w, hours=1)
    client = await w.as_(w.platform_admin)
    assert (await client.get(w.url("/context"))).status_code == 200
    assert await support_access.expiry_orgs(w.db) == []

    later = clock.now() + timedelta(hours=1, minutes=1)
    with clock.freeze(later):
        assert (await client.get(w.url("/context"))).status_code == 404
        assert w.org.id in await support_access.expiry_orgs(w.db)
        assert await support_access.log_expired(w.db, w.org.id) == 1
        assert await support_access.log_expired(w.db, w.org.id) == 0
        client = await w.as_(w.org.owner)
        listed = (await client.get(w.url("/support-access"))).json()["grants"]
    assert [(g["id"], g["status"]) for g in listed] == [(created["id"], "expired")]
    expired = await audit(w, w.org, "support.expired")
    assert [(r["actor_type"], str(r["target_id"])) for r in expired] == [("system", created["id"])]


async def test_only_owners_grant_and_the_input_is_checked(world: World) -> None:
    w = world
    body = {"level": "read_only", "hours": 2, "reason": "Hjälp"}

    client = await w.as_(w.org.admin)
    page = (await client.get(w.url("/support-access"))).json()
    assert page["can_grant"] is False
    assert page["platform_admins"] == [{"id": str(w.platform_admin), "name": "Adam Support"}]
    assert (await client.post(w.url("/support-access"), json=body)).status_code == 403
    client = await w.as_(w.org.member)
    assert (await client.get(w.url("/support-access"))).status_code == 403

    client = await w.as_(w.org.owner)
    assert (await client.get(w.url("/support-access"))).json()["can_grant"] is True
    for bad, field in (
        ({**body, "hours": 25}, "hours"),
        ({**body, "reason": "   "}, "reason"),
        ({**body, "granted_to_user_id": str(w.org.member)}, "granted_to_user_id"),
    ):
        response = await client.post(w.url("/support-access"), json=bad)
        assert response.status_code == 422, bad
        assert response.json()["error"]["field"] == field
    assert (
        await client.post(w.url("/support-access"), json={**body, "level": "x"})
    ).status_code == 422


async def test_a_support_session_never_touches_a_mailbox_or_owns_a_view(world: World) -> None:
    w = world
    await grant(w, "read_write")
    client = await w.as_(w.platform_admin)

    mail = await client.get(w.url("/mail/account"))
    assert mail.status_code == 403
    assert mail.json()["error"]["code"] == "support_session_not_allowed"
    view = await client.post(
        w.url("/views"),
        json={"object_type": "company", "name": "Min vy", "visibility": "private", "config": {}},
    )
    assert view.status_code == 403
    assert view.json()["error"]["code"] == "support_session_not_allowed"


async def test_a_membership_wins_over_a_grant(world: World) -> None:
    w = world
    await grant(w, "read_write")
    async with in_context(w.owner_conn, org_id=w.org.id):
        await w.owner_conn.execute(
            "insert into memberships (organization_id, user_id, role) values (%s, %s, 'read_only')",
            (w.org.id, w.platform_admin),
        )
    client = await w.as_(w.platform_admin)

    context = (await client.get(w.url("/context"))).json()
    assert context["support"] is None
    assert context["membership"]["role"] == "read_only"


async def test_an_offboarding_organization_is_read_only_for_support_too(world: World) -> None:
    """Offboarding (#118) makes every write a 409, also through a read_write grant."""
    from crm.tenant import offboarding

    w = world
    await grant(w, "read_write")
    await offboarding.start(w.db, w.org.id, operator="test", waiver="Fiktiv testorganisation")
    client = await w.as_(w.platform_admin)

    assert (await client.get(w.url("/companies"))).status_code == 200
    response = await client.post(w.url("/companies"), json={"name": "Supportbolaget AB"})
    assert response.status_code == 409, response.text
    assert response.json()["error"]["code"] == "org_offboarding"
