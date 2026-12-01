"""Creating organizations (#28): the platform admin API, the service, hooks and the CLI."""

import uuid
from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest

from crm.core.config import get_settings
from crm.core.db import Database
from crm.core.errors import ApiError
from crm.main import create_app
from crm.security.csrf import CSRF_HEADER
from crm.tenant.hooks import on_organization_created, remove_organization_created_hook
from crm.tenant.invitations import hash_token
from crm.tenant.org_creation import NewOrganization, create_organization

from .conftest import AppConnection, HarnessDatabase
from .tenancy import create_user, in_context, sign_in

pytestmark = pytest.mark.integration

URL = "/api/admin/organizations"


def _slug() -> str:
    return f"ny-{uuid.uuid4().hex[:10]}"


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


@pytest.fixture
async def db(test_database: HarnessDatabase) -> AsyncIterator[Database]:
    database = Database(test_database.app_url, max_size=2)
    await database.open()
    try:
        yield database
    finally:
        await database.close()


async def _org_rows(owner: AppConnection, org_id: uuid.UUID) -> dict[str, Any]:
    async with in_context(owner, org_id=org_id):
        cur = await owner.execute(
            "select name, slug, kind, default_locale, settings from organizations where id = %s",
            (org_id,),
        )
        org = await cur.fetchone()
        cur = await owner.execute(
            "select action, actor_type, actor_user_id, metadata from audit_log"
            " where organization_id = %s order by occurred_at, action",
            (org_id,),
        )
        audit = await cur.fetchall()
        cur = await owner.execute(
            "select action from record_events where organization_id = %s"
            " and entity_type = 'organization' and entity_id = %s",
            (org_id, org_id),
        )
        events = [row["action"] for row in await cur.fetchall()]
        cur = await owner.execute(
            "select user_id, role, status from memberships where organization_id = %s", (org_id,)
        )
        members = await cur.fetchall()
        cur = await owner.execute(
            "select email, role, token_hash from invitations where organization_id = %s",
            (org_id,),
        )
        invitations = await cur.fetchall()
    return {
        "org": org,
        "audit": audit,
        "events": events,
        "members": members,
        "invitations": invitations,
    }


async def test_others_get_404_on_every_admin_route(
    client: httpx.AsyncClient, owner_conn: AppConnection, app_conn: AppConnection
) -> None:
    await sign_in(app_conn, client, await create_user(owner_conn))
    assert (await client.get(URL)).status_code == 404
    assert (await client.get(f"{URL}/slug-availability?slug=abc")).status_code == 404
    body = {"name": "Exempel AB", "slug": _slug(), "owner_email": "agare@example.com"}
    assert (await client.post(URL, json=body)).status_code == 404


async def test_creating_with_an_owner_email_makes_an_owner_invitation(
    admin: tuple[httpx.AsyncClient, uuid.UUID], owner_conn: AppConnection
) -> None:
    client, admin_id = admin
    slug = _slug()
    response = await client.post(
        URL,
        json={
            "name": "  Exempel   Sponsring  ",
            "slug": slug,
            "kind": "association",
            "locale": "sv",
            "template": "sponsorship",
            "owner_email": "Ny.Agare@Example.com",
        },
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["owner_membership"] is False
    assert body["invitation"]["email"] == "ny.agare@example.com"
    link: str = body["invitation"]["url"]
    token = link.rsplit("/invite/", 1)[1]
    org_id = uuid.UUID(body["organization"]["id"])

    rows = await _org_rows(owner_conn, org_id)
    assert rows["org"]["name"] == "Exempel Sponsring"
    assert rows["org"]["settings"] == {"general": {"template": "sponsorship"}}
    assert rows["members"] == []  # the platform admin gets no access
    assert [(i["email"], i["role"]) for i in rows["invitations"]] == [
        ("ny.agare@example.com", "owner")
    ]
    assert bytes(rows["invitations"][0]["token_hash"]) == hash_token(token)
    assert rows["events"] == ["created"]
    actions = {row["action"]: row for row in rows["audit"]}
    assert actions["org.created"]["actor_user_id"] == admin_id
    assert actions["org.created"]["metadata"]["template"] == "sponsorship"
    assert "member.invited" in actions

    # The link resolves to a pending owner invitation (#24's lookup; #25 accepts it).
    cur = await owner_conn.execute("select * from crm_lookup_invitation(%s)", (hash_token(token),))
    found = await cur.fetchone()
    assert found is not None and found["role"] == "owner"

    # Not a member: the new organization's pages are 404 for the platform admin.
    assert (await client.get(f"/api/o/{slug}/context")).status_code == 404


async def test_admin_can_become_the_owner(
    admin: tuple[httpx.AsyncClient, uuid.UUID], owner_conn: AppConnection
) -> None:
    client, admin_id = admin
    slug = _slug()
    response = await client.post(
        URL, json={"name": "Egen Exempel AB", "slug": slug, "admin_is_owner": True}
    )
    assert response.status_code == 201, response.text
    assert response.json()["invitation"] is None
    rows = await _org_rows(owner_conn, uuid.UUID(response.json()["organization"]["id"]))
    assert [(m["user_id"], m["role"], m["status"]) for m in rows["members"]] == [
        (admin_id, "owner", "active")
    ]
    context = await client.get(f"/api/o/{slug}/context")
    assert context.status_code == 200
    assert context.json()["membership"]["role"] == "owner"


async def test_taken_and_reserved_slugs_are_refused(
    admin: tuple[httpx.AsyncClient, uuid.UUID],
) -> None:
    client, _ = admin
    slug = _slug()
    first = {"name": "Första Exempel AB", "slug": slug, "admin_is_owner": True}
    assert (await client.post(URL, json=first)).status_code == 201

    taken = await client.post(URL, json={**first, "name": "Andra Exempel AB"})
    assert taken.status_code == 409 and taken.json()["error"]["code"] == "slug_taken"
    reserved = await client.post(URL, json={**first, "slug": "admin"})
    assert reserved.status_code == 422 and reserved.json()["error"]["code"] == "slug_reserved"
    no_owner = await client.post(URL, json={"name": "Utan Ägare AB", "slug": _slug()})
    assert no_owner.status_code == 422

    check = (await client.get(f"{URL}/slug-availability", params={"slug": slug})).json()
    assert check == {"slug": slug, "available": False, "reason": "slug_taken"}
    suggestion = (
        await client.get(f"{URL}/slug-availability", params={"name": "Örebro Exempel & Co"})
    ).json()
    assert suggestion["slug"] == "orebro-exempel-co"


async def test_the_list_has_counts_and_no_record_data(
    admin: tuple[httpx.AsyncClient, uuid.UUID],
) -> None:
    client, _ = admin
    slug = _slug()
    await client.post(URL, json={"name": "Lista Exempel AB", "slug": slug, "admin_is_owner": True})

    body = (await client.get(URL)).json()
    row = next(o for o in body["organizations"] if o["slug"] == slug)
    assert set(row) == {
        "id",
        "name",
        "slug",
        "kind",
        "default_locale",
        "active_members",
        "created_at",
        "archived",
    }
    assert row["active_members"] == 1


async def test_hooks_get_the_template_and_a_failing_hook_rolls_everything_back(
    db: Database, owner_conn: AppConnection
) -> None:
    seen: list[tuple[str, str]] = []

    async def record(conn: Any, organization: dict[str, Any], template: str) -> None:
        cur = await conn.execute(
            "select slug from organizations where id = %s", (organization["id"],)
        )
        row = await cur.fetchone()  # the same transaction sees the new organization
        seen.append((row["slug"], template))

    on_organization_created(record)
    try:
        slug = _slug()
        created = await create_organization(
            db,
            NewOrganization(
                name="Krok Exempel AB",
                slug=slug,
                template="sales_b2b",
                owner_email="agare@example.com",
            ),
            admin_user_id=None,
        )
        assert seen == [(slug, "sales_b2b")]
        rows = await _org_rows(owner_conn, created.id)
        created_row = next(r for r in rows["audit"] if r["action"] == "org.created")
        assert created_row["actor_type"] == "system" and created_row["actor_user_id"] is None
    finally:
        remove_organization_created_hook(record)

    async def fail(conn: Any, organization: dict[str, Any], template: str) -> None:
        raise RuntimeError("template seeding failed")

    on_organization_created(fail)
    failed_slug = _slug()
    try:
        with pytest.raises(RuntimeError):
            await create_organization(
                db,
                NewOrganization(
                    name="Trasig Exempel AB", slug=failed_slug, owner_email="agare@example.com"
                ),
                admin_user_id=None,
            )
    finally:
        remove_organization_created_hook(fail)
    cur = await owner_conn.execute("select crm_slug_exists(%s) as taken", (failed_slug,))
    assert (await cur.fetchone())["taken"] is False  # no orphan organization


async def test_the_system_cannot_choose_admin_is_owner(db: Database) -> None:
    with pytest.raises(ApiError):
        await create_organization(
            db,
            NewOrganization(name="System Exempel AB", slug=_slug(), admin_is_owner=True),
            admin_user_id=None,
        )


async def test_the_function_refuses_an_unscoped_transaction(owner_conn: AppConnection) -> None:
    import psycopg

    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        async with in_context(owner_conn, org_id=uuid.uuid4()):
            await owner_conn.execute(
                "select crm_create_organization(%s, 'X AB', %s, 'company', 'sv', 'empty', null)",
                (uuid.uuid4(), _slug()),
            )


async def test_accepting_the_first_owner_invitation_makes_them_owner(
    db: Database, owner_conn: AppConnection
) -> None:
    from crm.tenant import invitation_accept

    created = await create_organization(
        db,
        NewOrganization(name="Ägare Exempel AB", slug=_slug(), owner_email="ny.agare@example.com"),
        admin_user_id=None,
    )
    assert created.invitation_token is not None
    invitation = await invitation_accept.valid_invitation(db, created.invitation_token)
    assert invitation.role == "owner" and invitation.organization_id == created.id

    user = await create_user(owner_conn)
    await owner_conn.execute(
        "update users set email = 'ny.agare@example.com' where id = %s", (user,)
    )
    await invitation_accept.accept(db, invitation.id, created.id, user, "ny.agare@example.com")

    rows = await _org_rows(owner_conn, created.id)
    assert [(m["user_id"], m["role"], m["status"]) for m in rows["members"]] == [
        (user, "owner", "active")
    ]
