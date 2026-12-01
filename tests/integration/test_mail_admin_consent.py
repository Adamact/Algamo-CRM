"""Admin consent for locked-down Microsoft 365 tenants (#71), end to end with Microsoft
mocked: the connect callback sends consent errors to the guide page, a link request is
recorded once per organization and tenant, Microsoft's redirect stores `granted` and shows
the banner to the affected members only, forged and expired states store nothing, and the
public helper works signed out without touching the database."""

import json
import uuid
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from datetime import timedelta
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from cryptography.fernet import Fernet
from fastapi import FastAPI

from crm.core import clock
from crm.core.config import get_settings
from crm.mail import admin_consent
from crm.mail.graph.provider import GraphMailProvider
from crm.mail.registry import register_mail_provider, registered_providers
from crm.main import create_app
from crm.security.csrf import CSRF_HEADER

from .conftest import AppConnection, HarnessDatabase
from .tenancy import add_member, create_org, create_user, in_context, sign_in
from .test_mail_connect import microsoft

pytestmark = pytest.mark.integration

TENANT = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
DOMAIN = "student.universitet.example"
CALLBACK = "/api/mail/microsoft/admin-consent/callback"


@pytest.fixture
def make_app(test_database: HarnessDatabase, monkeypatch: pytest.MonkeyPatch) -> Callable[..., Any]:
    @asynccontextmanager
    async def factory(**env: str) -> AsyncIterator[FastAPI]:
        monkeypatch.setenv("DATABASE_URL", test_database.app_url)
        monkeypatch.setenv("MICROSOFT_CLIENT_ID", "00000000-1111-2222-3333-444444444444")
        monkeypatch.setenv("MICROSOFT_CLIENT_SECRET", "fiktiv-klienthemlighet")
        monkeypatch.setenv("TOKEN_ENCRYPTION_KEYS", Fernet.generate_key().decode())
        for name, value in env.items():
            monkeypatch.setenv(name, value)
        get_settings.cache_clear()
        application = create_app()
        application.state.rate_limit_namespace = f"crm:test:{uuid.uuid4().hex}"
        previous = registered_providers().get("microsoft")
        transport = microsoft(oid=f"oid-{uuid.uuid4().hex[:10]}")
        register_mail_provider("microsoft", lambda s: GraphMailProvider(s, transport=transport))
        try:
            async with application.router.lifespan_context(application):
                yield application
        finally:
            if previous is not None:
                register_mail_provider("microsoft", previous)
            get_settings.cache_clear()

    return factory


@pytest.fixture
async def world(owner_conn: AppConnection) -> dict[str, Any]:
    slug_a, slug_b = f"a-{uuid.uuid4().hex[:8]}", f"b-{uuid.uuid4().hex[:8]}"
    org_a = await create_org(owner_conn, "Samtycke A", slug_a)
    org_b = await create_org(owner_conn, "Samtycke B", slug_b)
    user, colleague = await create_user(owner_conn), await create_user(owner_conn)
    for org in (org_a, org_b):
        await add_member(owner_conn, org, user)
    await add_member(owner_conn, org_a, colleague)
    return {"user": user, "colleague": colleague, "a": (org_a, slug_a), "b": (org_b, slug_b)}


def _client(app: FastAPI) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://test",
        headers={**CSRF_HEADER, "Origin": app.state.settings.app_base_url},
    )


async def _consents(owner_conn: AppConnection, org: uuid.UUID) -> list[dict[str, Any]]:
    async with in_context(owner_conn, org_id=org):
        cur = await owner_conn.execute(
            "select id, status, provider_tenant_id, tenant_domain, requested_by_user_id,"
            " granted_at from mail_tenant_consents where organization_id = %s"
            " and deleted_at is null order by created_at",
            (org,),
        )
        return await cur.fetchall()


async def _audit(owner_conn: AppConnection, org: uuid.UUID) -> list[dict[str, Any]]:
    async with in_context(owner_conn, org_id=org):
        cur = await owner_conn.execute(
            "select action, actor_type, actor_user_id, metadata from audit_log"
            " where organization_id = %s and action like 'mail_tenant_consent.%%'"
            " order by occurred_at, action desc",
            (org,),
        )
        return await cur.fetchall()


async def _link(client: httpx.AsyncClient, slug: str, domain: str | None = DOMAIN) -> Any:
    return await client.post(f"/api/o/{slug}/mail/admin-consent/link", json={"domain": domain})


def _state(url: str) -> str:
    return parse_qs(urlsplit(url).query)["state"][0]


async def test_a_consent_error_from_microsoft_leads_to_the_guide_page(
    make_app: Callable[..., Any],
    world: dict[str, Any],
    app_conn: AppConnection,
    owner_conn: AppConnection,
) -> None:
    org, slug = world["a"]
    user = world["user"]

    async def refuse(client: httpx.AsyncClient, description: str) -> str:
        start = await client.get(f"/api/o/{slug}/mail/microsoft/connect")
        state = _state(start.headers["location"])
        response = await client.get(
            "/api/mail/microsoft/callback",
            params={"state": state, "error": "access_denied", "error_description": description},
        )
        assert response.status_code == 302
        return response.headers["location"]

    async def account() -> dict[str, Any]:
        async with in_context(owner_conn, user_id=user):
            cur = await owner_conn.execute(
                "select status, status_reason from mail_accounts where user_id = %s", (user,)
            )
            return await cur.fetchone()

    async with make_app() as app, _client(app) as client:
        await sign_in(app_conn, client, user)
        # No mailbox yet: the guide page with the reason as a code, nothing stored.
        location = await refuse(client, "AADSTS90094: Admin consent is required for Anna")
        assert location == f"/o/{slug}/settings/email/admin-consent?reason=admin_approval_required"
        assert await account() is None
        assert await _consents(owner_conn, org) == []

        # A connected, working mailbox is left alone by a later refusal ...
        start = await client.get(f"/api/o/{slug}/mail/microsoft/connect")
        await client.get(
            "/api/mail/microsoft/callback",
            params={"state": _state(start.headers["location"]), "code": "kod"},
        )
        assert (await account())["status"] == "active"
        await refuse(client, "AADSTS90095: request sent")
        assert (await account())["status"] == "active"

        # ... and one that already waits for the user is marked with the reason.
        async with in_context(owner_conn, user_id=user):
            await owner_conn.execute(
                "update mail_accounts set status = 'needs_reauth' where user_id = %s", (user,)
            )
        location = await refuse(client, "AADSTS50105: not assigned")
        assert location.endswith("/admin-consent?reason=not_assigned")
        assert await account() == {"status": "consent_required", "status_reason": "not_assigned"}

        overview = (await client.get(f"/api/o/{slug}/mail/admin-consent")).json()
        assert overview["reason"] == "not_assigned"
        # The mock's tenant is unknown (no tid in the profile): the page asks for a domain.
        assert overview["tenant_known"] is False
        assert overview["banner"] is False

        # The user cancelling is still an ordinary error on the E-post page.
        assert (await refuse(client, "")).endswith("/settings/email?mail_error=cancelled")


async def test_a_link_request_is_recorded_once_per_organization_and_tenant(
    make_app: Callable[..., Any],
    world: dict[str, Any],
    app_conn: AppConnection,
    owner_conn: AppConnection,
) -> None:
    org, slug = world["a"]
    async with make_app() as app, _client(app) as client:
        await sign_in(app_conn, client, world["user"])
        missing = await _link(client, slug, None)
        assert (missing.status_code, missing.json()["error"]["code"]) == (422, "domain_required")
        for bad, code in (("inte en domän", "invalid_domain"), ("outlook.com", "personal_account")):
            refused = await _link(client, slug, bad)
            assert (refused.status_code, refused.json()["error"]["code"]) == (422, code)
        assert await _consents(owner_conn, org) == []

        first = await _link(client, slug, " Student.Universitet.Example ")
        assert first.status_code == 200, first.text
        again = await _link(client, slug)

    body = first.json()
    url = urlsplit(body["url"])
    assert url.path == f"/{DOMAIN}/v2.0/adminconsent"
    assert body["domain"] == DOMAIN
    assert body["scopes"] == [
        "openid",
        "email",
        "offline_access",
        "User.Read",
        "Mail.ReadWrite",
        "profile",
    ]
    assert body["consent"]["status"] == "requested"
    assert again.json()["consent"]["id"] == body["consent"]["id"]

    rows = await _consents(owner_conn, org)
    assert [(r["status"], r["tenant_domain"], r["requested_by_user_id"]) for r in rows] == [
        ("requested", DOMAIN, world["user"])
    ]
    audit = await _audit(owner_conn, org)
    assert [(a["action"], a["actor_type"], a["actor_user_id"]) for a in audit] == [
        ("mail_tenant_consent.requested", "user", world["user"])
    ]
    assert audit[0]["metadata"]["tenant_domain"] == DOMAIN
    # The state names this organization, member and row, and nothing else.
    content = admin_consent.verify_state(get_settings(), _state(body["url"]))
    assert content.organization_id == org
    assert content.requested_by_user_id == world["user"]
    assert str(content.consent_id) == body["consent"]["id"]


async def test_the_callback_stores_granted_and_only_affected_members_see_the_banner(
    make_app: Callable[..., Any],
    world: dict[str, Any],
    app_conn: AppConnection,
    owner_conn: AppConnection,
) -> None:
    (org_a, slug_a), (org_b, slug_b) = world["a"], world["b"]
    async with make_app() as app:
        async with _client(app) as client:
            await sign_in(app_conn, client, world["user"])
            url = (await _link(client, slug_a)).json()["url"]
            # The same member asks for the same tenant in organization B: a separate row.
            await _link(client, slug_b)
            assert (await client.get(f"/api/o/{slug_a}/mail/admin-consent")).json()[
                "banner"
            ] is False

        # The administrator is not a CRM user: no session, no CSRF header.
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as admin:
            params = {"state": _state(url), "admin_consent": "True", "tenant": TENANT}
            response = await admin.get(CALLBACK, params=params)
            assert response.status_code == 302
            assert response.headers["location"] == (
                f"/admin-consent/result?status=granted&domain={DOMAIN}"
            )
            # Microsoft's redirect opened twice changes nothing.
            await admin.get(CALLBACK, params=params)

        rows = await _consents(owner_conn, org_a)
        assert len(rows) == 1
        assert (rows[0]["status"], rows[0]["provider_tenant_id"]) == ("granted", TENANT)
        assert rows[0]["granted_at"] is not None
        audit = await _audit(owner_conn, org_a)
        assert [a["action"] for a in audit] == [
            "mail_tenant_consent.requested",
            "mail_tenant_consent.granted",
        ]
        granted = audit[1]
        assert (granted["actor_type"], granted["actor_user_id"]) == ("system", None)
        assert granted["metadata"]["actor"] == "system:admin-consent"
        assert granted["metadata"]["provider_tenant_id"] == TENANT

        # Isolation: organization B's row for the same tenant is untouched and B sees
        # nothing of A's approval.
        rows_b = await _consents(owner_conn, org_b)
        assert [(r["status"], r["provider_tenant_id"]) for r in rows_b] == [("requested", None)]
        assert [a["action"] for a in await _audit(owner_conn, org_b)] == [
            "mail_tenant_consent.requested"
        ]

        async with _client(app) as client:
            await sign_in(app_conn, client, world["user"])
            in_a = (await client.get(f"/api/o/{slug_a}/mail/admin-consent")).json()
            in_b = (await client.get(f"/api/o/{slug_b}/mail/admin-consent")).json()
        assert in_a["banner"] is True  # the member who asked IT, no mailbox yet
        assert [c["status"] for c in in_a["consents"]] == ["granted"]
        assert in_b["banner"] is False
        assert [c["status"] for c in in_b["consents"]] == ["requested"]
        assert TENANT not in json.dumps(in_a) + json.dumps(in_b)  # the tenant id stays inside

        async with _client(app) as client:
            await sign_in(app_conn, client, world["colleague"])
            colleague = (await client.get(f"/api/o/{slug_a}/mail/admin-consent")).json()
            assert colleague["banner"] is False  # did not ask and has no waiting mailbox
            # A colleague whose mailbox waits for consent on that tenant sees it.
            async with in_context(owner_conn, user_id=world["colleague"]):
                await owner_conn.execute(
                    "insert into mail_accounts (user_id, provider, email_address,"
                    " provider_account_id, provider_tenant_id, status)"
                    " values (%s, 'microsoft', 'kollega@student.universitet.example', %s, %s,"
                    " 'consent_required')",
                    (world["colleague"], uuid.uuid4().hex, TENANT),
                )
            waiting = (await client.get(f"/api/o/{slug_a}/mail/admin-consent")).json()
            assert waiting["banner"] is True
            assert waiting["tenant_known"] is True


async def test_forged_expired_and_mismatched_states_store_nothing(
    make_app: Callable[..., Any],
    world: dict[str, Any],
    app_conn: AppConnection,
    owner_conn: AppConnection,
) -> None:
    org, slug = world["a"]
    async with make_app() as app, _client(app) as client:
        await sign_in(app_conn, client, world["user"])
        state = _state((await _link(client, slug)).json()["url"])
        client.cookies.clear()

        async def answer(state: str, **params: str) -> str:
            query = {"state": state, "admin_consent": "True", "tenant": TENANT, **params}
            response = await client.get(CALLBACK, params=query)
            assert response.status_code == 302
            return response.headers["location"]

        body, signature = state.split(".")
        invalid = "/admin-consent/result?status=invalid"
        assert await answer(f"{body}A.{signature}") == invalid
        assert await answer("") == invalid
        assert await answer(state, tenant="inte-ett-id") == invalid
        assert await answer(state, tenant=admin_consent.CONSUMER_TENANT_ID) == invalid
        with clock.freeze(clock.now() + timedelta(days=15)):
            assert await answer(state) == invalid
        rows = await _consents(owner_conn, org)
        assert [(r["status"], r["provider_tenant_id"]) for r in rows] == [("requested", None)]

        # The administrator declined: recorded, and the member can ask again.
        denied = await answer(state, admin_consent="", error="access_denied")
        assert denied == f"/admin-consent/result?status=denied&domain={DOMAIN}"
        assert [r["status"] for r in await _consents(owner_conn, org)] == ["denied"]
        await sign_in(app_conn, client, world["user"])
        assert (await _link(client, slug)).json()["consent"]["status"] == "requested"
    assert [a["action"] for a in await _audit(owner_conn, org)] == [
        "mail_tenant_consent.requested",
        "mail_tenant_consent.requested",
    ]


async def test_the_public_helper_works_signed_out_and_writes_nothing(
    make_app: Callable[..., Any], owner_conn: AppConnection
) -> None:
    async def counts() -> tuple[int, int, int]:
        cur = await owner_conn.execute(
            "select (select count(*) from mail_tenant_consents) as consents,"
            " (select count(*) from audit_log) as audit,"
            " (select count(*) from oauth_states) as states"
        )
        row = await cur.fetchone()
        return row["consents"], row["audit"], row["states"]

    limits = json.dumps({"public_default": {"limit": 4, "window_seconds": 60}})
    async with make_app(RATE_LIMITS=limits) as app, _client(app) as client:
        before = await counts()
        response = await client.post(
            "/api/public/mail/admin-consent-link", json={"domain": f"anna@{DOMAIN}"}
        )
        assert response.status_code == 200, response.text
        body = response.json()
        assert urlsplit(body["url"]).path == f"/{DOMAIN}/v2.0/adminconsent"
        content = admin_consent.verify_state(get_settings(), _state(body["url"]))
        assert (content.organization_id, content.requested_by_user_id, content.consent_id) == (
            None,
            None,
            None,
        )
        refused = await client.post(
            "/api/public/mail/admin-consent-link", json={"domain": "hotmail.com"}
        )
        assert refused.json()["error"]["code"] == "personal_account"

        answer = await client.get(
            CALLBACK,
            params={"state": _state(body["url"]), "admin_consent": "True", "tenant": TENANT},
        )
        assert answer.headers["location"] == f"/admin-consent/result?status=granted&domain={DOMAIN}"
        assert await counts() == before

        # Rate limited per IP prefix (#109): the fifth request in the window is refused.
        again = await client.post("/api/public/mail/admin-consent-link", json={"domain": DOMAIN})
        limited = await client.post("/api/public/mail/admin-consent-link", json={"domain": DOMAIN})
        assert (again.status_code, limited.status_code) == (200, 429)
        assert limited.json()["error"]["code"] == "rate_limited"
