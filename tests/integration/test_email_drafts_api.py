"""Prepared emails (#74) against Postgres, with Microsoft Graph replaced by
httpx.MockTransport: the Graph request, idempotency on `draft_id` (also after a timeout),
the fallbacks, "Kontakta inte", isolation between two organizations, the .eml download,
history and audit. Nothing is ever sent (R1)."""

import email
import json
import uuid
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from email import policy
from typing import Any

import httpx
import pytest
from cryptography.fernet import Fernet
from fastapi import FastAPI

from crm.core.config import get_settings
from crm.gdpr.email_hash import email_hash
from crm.mail.graph.provider import DRAFT_PROPERTY_ID, GraphMailProvider
from crm.mail.provider import MailboxProfile, ProviderTokenSet
from crm.mail.registry import register_mail_provider, registered_providers
from crm.mail.repo import accounts, credentials, links
from crm.mail.scopes import MICROSOFT_MAIL_SCOPES
from crm.main import create_app
from crm.security.csrf import CSRF_HEADER
from crm.security.keyring import keyring_from_settings

from .conftest import AppConnection, HarnessDatabase
from .tenancy import add_member, create_org, create_user, in_context, sign_in

pytestmark = pytest.mark.integration

SUBJECT = "Hej Åsa, välkommen till Örebro!"
BODY = "Hej Åsa,\n\nVälkommen till Örebro! Se https://exempel.example/info\n<b>Karin</b>"


class Graph:
    """A mailbox's Drafts folder behind the Graph endpoints the CRM may call."""

    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []
        self.drafts: dict[str, dict[str, Any]] = {}
        # Per-request overrides, consumed in order: a status code, or "timeout" (the
        # draft is created, the answer never arrives).
        self.create_answers: list[int | str] = []
        self.refreshes = 0

    def creates(self) -> list[httpx.Request]:
        return [r for r in self.requests if r.method == "POST" and r.url.path.endswith("/messages")]

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        path = request.url.path
        if path.endswith("/oauth2/v2.0/token"):
            self.refreshes += 1
            return httpx.Response(
                200,
                json={
                    "access_token": f"fiktiv-access-{self.refreshes}",
                    "refresh_token": f"fiktiv-refresh-{self.refreshes}",
                    "expires_in": 3600,
                    "scope": " ".join(MICROSOFT_MAIL_SCOPES),
                },
            )
        if request.method == "POST" and path == "/v1.0/me/messages":
            answer = self.create_answers.pop(0) if self.create_answers else 201
            if isinstance(answer, int) and answer != 201:
                return httpx.Response(answer, json={"error": {"code": f"Fel{answer}"}})
            payload = json.loads(request.content.decode("utf-8"))
            correlation = payload["singleValueExtendedProperties"][0]["value"]
            number = len(self.drafts) + 1
            self.drafts[correlation] = {
                "id": f"AAMk-immutable-{number}",
                "webLink": f"https://outlook.office365.com/owa/?ItemID=AAMk-immutable-{number}",
                "internetMessageId": f"<utkast-{number}@exempel.example>",
                "conversationId": f"konversation-{number}",
                "createdDateTime": "2026-12-02T09:00:00Z",
            }
            if answer == "timeout":
                raise httpx.ReadTimeout("no answer", request=request)
            return httpx.Response(201, json=self.drafts[correlation])
        if request.method == "GET" and path == "/v1.0/me/mailFolders/drafts/messages":
            wanted = request.url.params["$filter"].rsplit("ep/value eq '", 1)[1].removesuffix("')")
            found = self.drafts.get(wanted)
            return httpx.Response(200, json={"value": [found] if found else []})
        raise AssertionError(f"unexpected call: {request.method} {path}")


@pytest.fixture
def graph() -> Graph:
    return Graph()


@pytest.fixture
def make_app(
    test_database: HarnessDatabase, monkeypatch: pytest.MonkeyPatch, graph: Graph
) -> Callable[..., Any]:
    monkeypatch.setenv("DATABASE_URL", test_database.app_url)
    monkeypatch.setenv("MICROSOFT_CLIENT_ID", "00000000-1111-2222-3333-444444444444")
    monkeypatch.setenv("MICROSOFT_CLIENT_SECRET", "fiktiv-klienthemlighet")
    monkeypatch.setenv("TOKEN_ENCRYPTION_KEYS", Fernet.generate_key().decode())
    monkeypatch.setenv("GDPR_SUPPRESSION_KEY", "fiktiv-nyckel-" + "x" * 32)
    get_settings.cache_clear()

    async def no_sleep(_seconds: float) -> None:
        return None

    @asynccontextmanager
    async def factory() -> AsyncIterator[FastAPI]:
        application = create_app()
        previous = registered_providers().get("microsoft")
        transport = httpx.MockTransport(graph.handler)
        register_mail_provider(
            "microsoft", lambda s: GraphMailProvider(s, transport=transport, sleep=no_sleep)
        )
        try:
            async with application.router.lifespan_context(application):
                yield application
        finally:
            if previous is not None:
                register_mail_provider("microsoft", previous)

    return factory


async def _one(conn: AppConnection, query: str, params: tuple[Any, ...]) -> Any:
    cur = await conn.execute(query.encode(), params)
    row = await cur.fetchone()
    assert row is not None
    return row["id"]


async def _contact(
    owner: AppConnection, org: uuid.UUID, first: str, last: str, address: str
) -> uuid.UUID:
    async with in_context(owner, org_id=org):
        company = await _one(
            owner,
            "insert into companies (organization_id, name, status)"
            " values (%s, 'Ängsbacka AB', 'lead') returning id",
            (org,),
        )
        person = await _one(
            owner,
            "insert into people (organization_id, first_name, last_name, company_id,"
            " outreach_status) values (%s, %s, %s, %s, 'not_contacted') returning id",
            (org, first, last, company),
        )
        await owner.execute(
            "insert into person_emails (organization_id, person_id, email, is_primary)"
            " values (%s, %s, %s, true)",
            (org, person, address),
        )
    return person


async def _deal(owner: AppConnection, org: uuid.UUID) -> uuid.UUID:
    async with in_context(owner, org_id=org):
        pipeline = await _one(
            owner,
            "insert into pipelines (organization_id, name, kind, currency, position)"
            " values (%s, 'Utkast', 'sales', 'SEK', 97) returning id",
            (org,),
        )
        stage = await _one(
            owner,
            "insert into pipeline_stages (organization_id, pipeline_id, key, name, category,"
            " position) values (%s, %s, 'u', 'U', 'open', 0) returning id",
            (org, pipeline),
        )
        return await _one(
            owner,
            "insert into deals (organization_id, name, pipeline_id, stage_id, currency, position)"
            " values (%s, 'Sponsring 2027', %s, %s, 'SEK', 'a') returning id",
            (org, pipeline, stage),
        )


async def _template(owner: AppConnection, org: uuid.UUID) -> uuid.UUID:
    async with in_context(owner, org_id=org):
        return await _one(
            owner,
            "insert into email_templates (organization_id, name, purpose, subject, body)"
            " values (%s, 'Första kontakt', 'outreach', 'Hej', 'Hej {kontakt.fornamn}')"
            " returning id",
            (org,),
        )


@pytest.fixture
async def world(
    owner_conn: AppConnection, app_conn: AppConnection, make_app: Callable[..., Any]
) -> dict[str, Any]:
    """Two organizations with the same contact names. Anna has a mailbox linked in A;
    Bo is a member of A without one; Rut only reads; Britt is a member of B."""
    settings = get_settings()
    tag = uuid.uuid4().hex[:8]
    slug_a, slug_b = f"ua-{tag}", f"ub-{tag}"
    org_a = await create_org(owner_conn, "Utkast A AB", slug_a)
    org_b = await create_org(owner_conn, "Utkast B AB", slug_b)
    anna, bo, rut, britt = [await create_user(owner_conn) for _ in range(4)]
    await add_member(owner_conn, org_a, anna)
    await add_member(owner_conn, org_a, bo)
    await add_member(owner_conn, org_a, rut, role="read_only")
    await add_member(owner_conn, org_b, britt)
    async with in_context(app_conn, user_id=anna):
        account = await accounts.connect_account(
            app_conn,
            anna,
            "microsoft",
            MailboxProfile(
                provider_account_id=uuid.uuid4().hex, email_address=f"anna.{tag}@example.com"
            ),
            MICROSOFT_MAIL_SCOPES,
        )
        await credentials.store_tokens(
            app_conn,
            keyring_from_settings(settings),
            anna,
            account["id"],
            ProviderTokenSet(
                access_token="fiktiv-access",  # noqa: S106 - fictional
                refresh_token="fiktiv-refresh",  # noqa: S106 - fictional
                expires_at=datetime.now(UTC) + timedelta(hours=1),
                granted_scopes=MICROSOFT_MAIL_SCOPES,
            ),
        )
    async with in_context(app_conn, org_id=org_a, user_id=anna):
        await links.create_link(app_conn, org_a, anna, account["id"])
    asa = f"asa.oberg.{tag}@example.com"
    bertil = f"bertil.bok.{tag}@example.com"
    asa_b = f"asa.oberg.{tag}@b.example"
    return {
        "a": org_a,
        "b": org_b,
        "slug": slug_a,
        "slug_b": slug_b,
        "anna": anna,
        "bo": bo,
        "rut": rut,
        "britt": britt,
        "account": account["id"],
        "asa": asa,
        "bertil": bertil,
        "asa_b": asa_b,
        "contact": await _contact(owner_conn, org_a, "Åsa", "Öberg", asa),
        "colleague": await _contact(owner_conn, org_a, "Bertil", "Bok", bertil),
        "contact_b": await _contact(owner_conn, org_b, "Åsa", "Öberg", asa_b),
        "deal": await _deal(owner_conn, org_a),
        "deal_b": await _deal(owner_conn, org_b),
        "template": await _template(owner_conn, org_a),
        "template_b": await _template(owner_conn, org_b),
    }


@asynccontextmanager
async def signed_in(
    make_app: Callable[..., Any], app_conn: AppConnection, user: uuid.UUID
) -> AsyncIterator[httpx.AsyncClient]:
    async with make_app() as app:
        client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://test",
            headers={**CSRF_HEADER, "Origin": app.state.settings.app_base_url},
        )
        async with client:
            await sign_in(app_conn, client, user)
            yield client


def _body(world: dict[str, Any], **values: Any) -> dict[str, Any]:
    return {
        "draft_id": str(uuid.uuid4()),
        "contact_id": str(world["contact"]),
        "to": [world["asa"]],
        "cc": [],
        "subject": SUBJECT,
        "body_text": BODY,
        "open_method": "outlook_web",
        **values,
    }


async def _rows(conn: AppConnection, org: uuid.UUID) -> list[dict[str, Any]]:
    async with in_context(conn, org_id=org):
        cur = await conn.execute(
            "select * from email_drafts where organization_id = %s order by created_at", (org,)
        )
        return await cur.fetchall()


async def test_an_outlook_draft_is_created_with_the_documented_graph_request(
    make_app: Callable[..., Any],
    world: dict[str, Any],
    app_conn: AppConnection,
    owner_conn: AppConnection,
    graph: Graph,
) -> None:
    body = _body(
        world,
        to=[world["asa"].upper()],
        cc=[world["bertil"]],
        deal_id=str(world["deal"]),
        template_id=str(world["template"]),
    )
    async with signed_in(make_app, app_conn, world["anna"]) as client:
        response = await client.post(f"/api/o/{world['slug']}/mail/drafts", json=body)
    assert response.status_code == 201, response.text
    assert response.json() == {
        "draft_id": body["draft_id"],
        "status": "created",
        "status_reason": None,
        "open_method": "outlook_web",
        "url": "https://outlook.office365.com/owa/?ItemID=AAMk-immutable-1",
    }

    (request,) = graph.creates()
    assert request.headers["Prefer"] == 'IdType="ImmutableId"'
    assert json.loads(request.content.decode("utf-8")) == {
        "subject": SUBJECT,
        "body": {
            "contentType": "HTML",
            "content": (
                "<p>Hej Åsa,</p><p>Välkommen till Örebro! Se "
                '<a href="https://exempel.example/info">https://exempel.example/info</a>'
                "<br>&lt;b&gt;Karin&lt;/b&gt;</p>"
            ),
        },
        "toRecipients": [{"emailAddress": {"address": world["asa"], "name": "Åsa Öberg"}}],
        "ccRecipients": [{"emailAddress": {"address": world["bertil"], "name": "Bertil Bok"}}],
        "singleValueExtendedProperties": [{"id": DRAFT_PROPERTY_ID, "value": body["draft_id"]}],
        "internetMessageHeaders": [{"name": "X-Algamo-CRM-Draft-Id", "value": body["draft_id"]}],
    }
    # A first call never needs to look for an earlier draft, and nothing is ever sent.
    assert [r.method for r in graph.requests] == ["POST"]
    assert not any("send" in r.url.path.lower() for r in graph.requests)

    (row,) = await _rows(owner_conn, world["a"])
    assert str(row["id"]) == body["draft_id"]
    assert (row["user_id"], row["mail_account_id"]) == (world["anna"], world["account"])
    assert (row["contact_id"], row["deal_id"]) == (world["contact"], world["deal"])
    assert row["company_id"] is not None and row["template_id"] == world["template"]
    assert row["to_addresses"] == [world["asa"]] and row["cc_addresses"] == [world["bertil"]]
    assert (row["status"], row["open_method"]) == ("created", "outlook_web")
    assert row["provider_message_id"] == "AAMk-immutable-1"
    assert row["internet_message_id"] == "<utkast-1@exempel.example>"
    assert row["conversation_id"] == "konversation-1"

    async with in_context(owner_conn, org_id=world["a"]):
        cur = await owner_conn.execute(
            "select action, field, old_value, new_value, actor_user_id from record_events"
            " where entity_type = 'email_draft' and entity_id = %s order by occurred_at, id",
            (row["id"],),
        )
        events = await cur.fetchall()
        cur = await owner_conn.execute(
            "select actor_user_id, target_type, target_id, metadata from audit_log"
            " where action = 'email_draft.created'"
        )
        audits = await cur.fetchall()
    assert {e["actor_user_id"] for e in events} == {world["anna"]}
    assert ("status", "pending", "created") in [
        (e["field"], e["old_value"], e["new_value"]) for e in events
    ]
    # Neither the text nor an address is ever part of the history or the audit log.
    stored = json.dumps([*events, *audits], default=str)
    assert "Örebro" not in stored and world["asa"] not in stored
    (audit,) = audits
    assert audit["actor_user_id"] == world["anna"]
    assert (audit["target_type"], audit["target_id"]) == ("email_draft", row["id"])
    assert audit["metadata"] == {
        "contact_id": str(world["contact"]),
        "template_id": str(world["template"]),
        "open_method": "outlook_web",
    }


async def test_the_same_draft_id_twice_gives_one_outlook_draft_and_one_row(
    make_app: Callable[..., Any],
    world: dict[str, Any],
    app_conn: AppConnection,
    owner_conn: AppConnection,
    graph: Graph,
) -> None:
    body = _body(world)
    async with signed_in(make_app, app_conn, world["anna"]) as client:
        first = await client.post(f"/api/o/{world['slug']}/mail/drafts", json=body)
        second = await client.post(f"/api/o/{world['slug']}/mail/drafts", json=body)
    assert (first.status_code, second.status_code) == (201, 200)
    assert first.json() == second.json()
    assert len(graph.creates()) == 1 and len(graph.drafts) == 1
    assert len(await _rows(owner_conn, world["a"])) == 1
    # Another member cannot take over the id.
    async with signed_in(make_app, app_conn, world["bo"]) as client:
        taken = await client.post(
            f"/api/o/{world['slug']}/mail/drafts", json={**body, "open_method": "eml"}
        )
    assert taken.status_code == 409 and taken.json()["error"]["code"] == "draft_id_conflict"


async def test_a_retry_after_a_timeout_finds_the_draft_graph_already_created(
    make_app: Callable[..., Any],
    world: dict[str, Any],
    app_conn: AppConnection,
    owner_conn: AppConnection,
    graph: Graph,
) -> None:
    graph.create_answers = ["timeout"]
    body = _body(world)
    async with signed_in(make_app, app_conn, world["anna"]) as client:
        first = await client.post(f"/api/o/{world['slug']}/mail/drafts", json=body)
        assert first.status_code == 504, first.text
        assert first.json()["error"]["code"] == "mailbox_unavailable"
        (row,) = await _rows(owner_conn, world["a"])
        assert (row["status"], row["status_reason"]) == ("unknown", "timeout")
        second = await client.post(f"/api/o/{world['slug']}/mail/drafts", json=body)
    assert second.status_code == 200, second.text
    assert second.json()["status"] == "created"
    assert second.json()["url"] == "https://outlook.office365.com/owa/?ItemID=AAMk-immutable-1"
    # One create (the one that timed out); the retry only looked the draft up.
    assert len(graph.creates()) == 1 and len(graph.drafts) == 1
    (row,) = await _rows(owner_conn, world["a"])
    assert (row["status"], row["status_reason"]) == ("created", None)
    assert row["provider_message_id"] == "AAMk-immutable-1"


async def test_a_retry_creates_the_draft_when_graph_never_got_the_first_call(
    make_app: Callable[..., Any],
    world: dict[str, Any],
    app_conn: AppConnection,
    owner_conn: AppConnection,
    graph: Graph,
) -> None:
    graph.create_answers = [500]
    body = _body(world)
    async with signed_in(make_app, app_conn, world["anna"]) as client:
        first = await client.post(f"/api/o/{world['slug']}/mail/drafts", json=body)
        assert first.status_code == 502, first.text
        assert first.json()["error"]["code"] == "draft_failed"
        assert first.json()["error"]["reason"] == "provider_unavailable"
        second = await client.post(f"/api/o/{world['slug']}/mail/drafts", json=body)
    assert second.status_code == 200 and second.json()["status"] == "created"
    assert len(graph.creates()) == 2 and len(graph.drafts) == 1
    assert len(await _rows(owner_conn, world["a"])) == 1


@pytest.mark.parametrize(
    ("status", "reason"), [(403, "forbidden"), (404, "mailbox_not_found"), (400, "provider_error")]
)
async def test_a_graph_refusal_marks_the_draft_failed(
    make_app: Callable[..., Any],
    world: dict[str, Any],
    app_conn: AppConnection,
    owner_conn: AppConnection,
    graph: Graph,
    status: int,
    reason: str,
) -> None:
    graph.create_answers = [status]
    async with signed_in(make_app, app_conn, world["anna"]) as client:
        response = await client.post(f"/api/o/{world['slug']}/mail/drafts", json=_body(world))
    assert response.status_code == 502, response.text
    assert response.json()["error"]["reason"] == reason
    (row,) = await _rows(owner_conn, world["a"])
    assert (row["status"], row["status_reason"]) == ("failed", reason)


async def test_a_401_refreshes_the_token_once_and_tries_again(
    make_app: Callable[..., Any],
    world: dict[str, Any],
    app_conn: AppConnection,
    owner_conn: AppConnection,
    graph: Graph,
) -> None:
    graph.create_answers = [401]
    async with signed_in(make_app, app_conn, world["anna"]) as client:
        response = await client.post(f"/api/o/{world['slug']}/mail/drafts", json=_body(world))
    assert response.status_code == 201, response.text
    assert graph.refreshes == 1
    first, second = graph.creates()
    assert first.headers["Authorization"] == "Bearer fiktiv-access"
    assert second.headers["Authorization"] == "Bearer fiktiv-access-1"
    (row,) = await _rows(owner_conn, world["a"])
    assert row["status"] == "created"


async def test_a_second_401_asks_the_member_to_sign_in_again(
    make_app: Callable[..., Any],
    world: dict[str, Any],
    app_conn: AppConnection,
    owner_conn: AppConnection,
    graph: Graph,
) -> None:
    graph.create_answers = [401, 401]
    async with signed_in(make_app, app_conn, world["anna"]) as client:
        response = await client.post(f"/api/o/{world['slug']}/mail/drafts", json=_body(world))
    assert response.status_code == 409 and response.json()["error"]["code"] == "reauth"
    (row,) = await _rows(owner_conn, world["a"])
    assert (row["status"], row["status_reason"]) == ("failed", "unauthorized")


async def test_outlook_needs_a_mailbox_linked_in_this_organization(
    make_app: Callable[..., Any],
    world: dict[str, Any],
    app_conn: AppConnection,
    owner_conn: AppConnection,
    graph: Graph,
) -> None:
    # Bo has no mailbox at all.
    async with signed_in(make_app, app_conn, world["bo"]) as client:
        response = await client.post(f"/api/o/{world['slug']}/mail/drafts", json=_body(world))
    assert response.status_code == 409, response.text
    assert response.json()["error"]["code"] == "mailbox_not_linked"

    # Anna's mailbox is linked, but the link is removed in this organization.
    async with in_context(app_conn, org_id=world["a"], user_id=world["anna"]):
        await app_conn.execute(
            "update mail_account_org_links set status = 'removed', deleted_at = now()"
            " where organization_id = %s and user_id = %s",
            (world["a"], world["anna"]),
        )
    async with signed_in(make_app, app_conn, world["anna"]) as client:
        response = await client.post(f"/api/o/{world['slug']}/mail/drafts", json=_body(world))
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "mailbox_not_linked"
    assert graph.requests == [] and await _rows(owner_conn, world["a"]) == []


async def test_a_mailbox_that_needs_sign_in_is_refused_before_anything_is_stored(
    make_app: Callable[..., Any],
    world: dict[str, Any],
    app_conn: AppConnection,
    owner_conn: AppConnection,
    graph: Graph,
) -> None:
    async with in_context(app_conn, user_id=world["anna"]):
        await accounts.set_status(
            app_conn, world["anna"], world["account"], "needs_reauth", "invalid_grant"
        )
    async with signed_in(make_app, app_conn, world["anna"]) as client:
        response = await client.post(f"/api/o/{world['slug']}/mail/drafts", json=_body(world))
    assert response.status_code == 409 and response.json()["error"]["code"] == "reauth"
    assert graph.requests == [] and await _rows(owner_conn, world["a"]) == []


async def test_the_fallbacks_need_no_mailbox_and_make_no_graph_call(
    make_app: Callable[..., Any],
    world: dict[str, Any],
    app_conn: AppConnection,
    owner_conn: AppConnection,
    graph: Graph,
) -> None:
    results = {}
    async with signed_in(make_app, app_conn, world["bo"]) as client:
        for method in ("eml", "mailto", "clipboard"):
            body = _body(world, open_method=method, cc=[world["bertil"]])
            response = await client.post(f"/api/o/{world['slug']}/mail/drafts", json=body)
            assert response.status_code == 201, response.text
            results[method] = (body["draft_id"], response.json())
    assert graph.requests == []

    rows = await _rows(owner_conn, world["a"])
    assert [(r["open_method"], r["status"], r["mail_account_id"]) for r in rows] == [
        ("eml", "created", None),
        ("mailto", "created", None),
        ("clipboard", "created", None),
    ]
    assert {r["user_id"] for r in rows} == {world["bo"]}

    draft_id, result = results["mailto"]
    assert result["status"] == "created" and result["open_method"] == "mailto"
    assert result["eml_url"] == f"/api/o/{world['slug']}/mail/drafts/{draft_id}/eml"
    assert result["mailto_url"].startswith(f"mailto:{world['asa']}?cc={world['bertil']}&subject=")
    assert "%0D%0A" in result["mailto_url"] and result["mailto_reason"] is None
    assert result["clipboard"] == {
        "subject_line": f"Ämne: {SUBJECT}",
        "body": BODY,
        "recipients": world["asa"],
        "cc": world["bertil"],
    }
    assert "url" not in result


async def test_a_long_text_gives_no_mailto_link(
    make_app: Callable[..., Any], world: dict[str, Any], app_conn: AppConnection
) -> None:
    body = _body(world, open_method="mailto", body_text="Hej Åsa! " * 300)
    async with signed_in(make_app, app_conn, world["bo"]) as client:
        response = await client.post(f"/api/o/{world['slug']}/mail/drafts", json=body)
    assert response.status_code == 201, response.text
    assert response.json()["mailto_url"] is None
    assert response.json()["mailto_reason"] == "too_long"
    assert response.json()["eml_url"].endswith("/eml")


async def test_do_not_contact_and_erased_addresses_are_refused(
    make_app: Callable[..., Any],
    world: dict[str, Any],
    app_conn: AppConnection,
    owner_conn: AppConnection,
) -> None:
    url = f"/api/o/{world['slug']}/mail/drafts"
    async with in_context(owner_conn, org_id=world["a"]):
        await owner_conn.execute(
            "update people set do_not_contact = true, objected_at = now() where id = %s",
            (world["colleague"],),
        )
    async with signed_in(make_app, app_conn, world["bo"]) as client:
        # "Kontakta inte" on the recipient, and on a Cc.
        to_flagged = await client.post(
            url,
            json=_body(
                world,
                open_method="eml",
                contact_id=str(world["colleague"]),
                to=[world["bertil"]],
            ),
        )
        cc_flagged = await client.post(
            url, json=_body(world, open_method="eml", cc=[world["bertil"]])
        )
        # An address on the GDPR suppression list (#116).
        async with in_context(owner_conn, org_id=world["a"]):
            await owner_conn.execute(
                "insert into gdpr_suppressions (organization_id, email_hash, reason)"
                " values (%s, %s, 'subject_request')",
                (world["a"], email_hash(get_settings(), world["a"], world["asa"])),
            )
        suppressed = await client.post(url, json=_body(world, open_method="eml"))
        # A reason lets "Kontakta inte" through (#112), never a suppression.
        suppressed_with_reason = await client.post(
            url, json=_body(world, open_method="eml", override_reason="Svar på fråga")
        )
    for response in (to_flagged, cc_flagged):
        assert response.status_code == 409, response.text
        assert response.json()["error"]["code"] == "do_not_contact"
    # Only the recipient's objection can be overridden, not a Cc's.
    assert to_flagged.json()["error"]["overridable"] is True
    assert "overridable" not in cc_flagged.json()["error"]
    for response in (suppressed, suppressed_with_reason):
        assert response.status_code == 409, response.text
        assert response.json()["error"]["code"] == "email_suppressed"
    assert await _rows(owner_conn, world["a"]) == []


async def test_a_draft_for_someone_who_objected_needs_a_reason(
    make_app: Callable[..., Any],
    world: dict[str, Any],
    app_conn: AppConnection,
    owner_conn: AppConnection,
) -> None:
    """GDPR art. 21 (#112): the person may need an answer to their own question."""
    url = f"/api/o/{world['slug']}/mail/drafts"
    async with in_context(owner_conn, org_id=world["a"]):
        await owner_conn.execute(
            "update people set do_not_contact = true, objected_at = now() where id = %s",
            (world["contact"],),
        )
    async with signed_in(make_app, app_conn, world["bo"]) as client:
        blank = await client.post(url, json=_body(world, open_method="eml", override_reason="   "))
        made = await client.post(
            url,
            json=_body(
                world, open_method="eml", override_reason="  Svar på personens  egen fråga "
            ),
        )
        timeline = await client.get(f"/api/o/{world['slug']}/timeline/person/{world['contact']}")
    assert blank.status_code == 409
    assert blank.json()["error"]["code"] == "do_not_contact"
    assert made.status_code == 201, made.text
    [row] = await _rows(owner_conn, world["a"])
    assert row["dnc_override_reason"] == "Svar på personens egen fråga"
    async with in_context(owner_conn, org_id=world["a"]):
        cur = await owner_conn.execute(
            "select target_type, target_id, metadata from audit_log"
            " where organization_id = %s and action = 'privacy.dnc_override'",
            (world["a"],),
        )
        [audit] = await cur.fetchall()
    assert (audit["target_type"], audit["target_id"]) == ("person", world["contact"])
    assert audit["metadata"] == {"draft_id": str(row["id"])}
    assert timeline.status_code == 200, timeline.text
    drafts = [
        item["payload"]
        for item in timeline.json()["items"]
        if item["kind"] == "email" and item["payload"]["type"] == "draft"
    ]
    assert drafts[0]["dnc_override_reason"] == "Svar på personens egen fråga"


async def test_recipients_must_be_the_contacts_own_addresses(
    make_app: Callable[..., Any],
    world: dict[str, Any],
    app_conn: AppConnection,
    owner_conn: AppConnection,
) -> None:
    url = f"/api/o/{world['slug']}/mail/drafts"
    async with signed_in(make_app, app_conn, world["bo"]) as client:
        stranger = await client.post(
            url, json=_body(world, open_method="eml", to=["nagon.annan@example.com"])
        )
        colleague = await client.post(
            url, json=_body(world, open_method="eml", to=[world["bertil"]])
        )
        not_an_address = await client.post(
            url, json=_body(world, open_method="eml", to=["Åsa <asa@example.com>"])
        )
        unknown_cc = await client.post(
            url, json=_body(world, open_method="eml", cc=["nagon.annan@example.com"])
        )
        blank = await client.post(url, json=_body(world, open_method="eml", subject="  "))
    for response in (stranger, colleague, not_an_address, blank):
        assert response.status_code == 422, response.text
        assert response.json()["error"]["code"] == "invalid_field"
    assert stranger.json()["error"]["reason"] == "not_contact_email"
    assert unknown_cc.status_code == 404
    assert await _rows(owner_conn, world["a"]) == []


async def test_records_of_another_organization_do_not_exist(
    make_app: Callable[..., Any],
    world: dict[str, Any],
    app_conn: AppConnection,
    owner_conn: AppConnection,
    graph: Graph,
) -> None:
    url = f"/api/o/{world['slug']}/mail/drafts"
    async with signed_in(make_app, app_conn, world["britt"]) as client:
        made = await client.post(
            f"/api/o/{world['slug_b']}/mail/drafts",
            json=_body(
                world, open_method="eml", contact_id=str(world["contact_b"]), to=[world["asa_b"]]
            ),
        )
        assert made.status_code == 201, made.text
        draft_b = made.json()["draft_id"]
    async with signed_in(make_app, app_conn, world["anna"]) as client:
        attempts = {
            "contact": _body(world, contact_id=str(world["contact_b"]), to=[world["asa_b"]]),
            "deal": _body(world, deal_id=str(world["deal_b"])),
            "template": _body(world, template_id=str(world["template_b"])),
            "cc": _body(world, cc=[world["asa_b"]]),
        }
        for name, body in attempts.items():
            response = await client.post(url, json=body)
            assert response.status_code == 404, (name, response.text)
        mine = await client.post(url, json=_body(world, open_method="eml"))
        assert mine.status_code == 201
        listed_other = await client.get(url, params={"contact_id": str(world["contact_b"])})
        listed = await client.get(url, params={"contact_id": str(world["contact"])})
        everything = await client.get(url)
        eml_other = await client.get(f"{url}/{draft_b}/eml")
        # B's draft id cannot be reused to read or overwrite B's draft.
        reuse = await client.post(url, json=_body(world, open_method="eml", draft_id=draft_b))
    assert graph.requests == []
    assert listed_other.status_code == 404 and eml_other.status_code == 404
    assert reuse.status_code == 409 and reuse.json()["error"]["code"] == "draft_id_conflict"
    assert [d["id"] for d in listed.json()["drafts"]] == [mine.json()["draft_id"]]
    assert draft_b not in listed.text and world["asa_b"] not in listed.text
    assert everything.json() == listed.json()

    # Raw SQL as the application role: organization A sees only its own rows.
    async with in_context(app_conn, org_id=world["a"], user_id=world["anna"]):
        cur = await app_conn.execute("select organization_id from email_drafts")
        assert {r["organization_id"] for r in await cur.fetchall()} == {world["a"]}
    (row_b,) = await _rows(owner_conn, world["b"])
    assert str(row_b["id"]) == draft_b and row_b["subject"] == SUBJECT


async def test_every_member_sees_a_contacts_drafts_but_only_the_owner_gets_the_link(
    make_app: Callable[..., Any],
    world: dict[str, Any],
    app_conn: AppConnection,
    graph: Graph,
) -> None:
    url = f"/api/o/{world['slug']}/mail/drafts"
    async with signed_in(make_app, app_conn, world["anna"]) as client:
        made = await client.post(url, json=_body(world))
        own = await client.get(url, params={"contact_id": str(world["contact"])})
    async with signed_in(make_app, app_conn, world["rut"]) as client:
        others = await client.get(url, params={"contact_id": str(world["contact"])})
        later = await client.get(
            url, params={"contact_id": str(world["contact"]), "since": "2100-01-01T00:00:00Z"}
        )
        refused = await client.post(url, json=_body(world, open_method="eml"))
    assert made.status_code == 201 and own.status_code == others.status_code == 200
    (mine,) = own.json()["drafts"]
    (theirs,) = others.json()["drafts"]
    assert mine["url"] == made.json()["url"] and theirs["url"] is None
    assert theirs["subject"] == SUBJECT and theirs["status"] == "created"
    assert theirs["user_id"] == str(world["anna"]) and theirs["to"] == [world["asa"]]
    assert "body_text" not in theirs
    assert later.json() == {"drafts": []}
    # A read-only member cannot prepare an email.
    assert refused.status_code == 403


async def test_one_drafts_status_can_be_read_without_its_text(
    make_app: Callable[..., Any], world: dict[str, Any], app_conn: AppConnection
) -> None:
    """The compose dialog polls this while it waits to see the send in Skickat (#81)."""
    url = f"/api/o/{world['slug']}/mail/drafts"
    async with signed_in(make_app, app_conn, world["bo"]) as client:
        made = await client.post(url, json=_body(world, open_method="mailto"))
        draft_id = made.json()["draft_id"]
        waiting = await client.get(f"{url}/{draft_id}")
        await client.post(f"{url}/{draft_id}/mark-sent", json={})
        sent = await client.get(f"{url}/{draft_id}")
        missing = await client.get(f"{url}/{uuid.uuid4()}")
    assert waiting.status_code == 200
    draft = waiting.json()["draft"]
    assert (draft["id"], draft["status"], draft["sent_at"]) == (draft_id, "created", None)
    assert "body_text" not in draft
    assert sent.json()["draft"]["status"] == "sent"
    assert sent.json()["draft"]["match_method"] == "manual"
    assert missing.status_code == 404


async def test_the_eml_download_is_the_owners_own_unsent_message(
    make_app: Callable[..., Any], world: dict[str, Any], app_conn: AppConnection
) -> None:
    url = f"/api/o/{world['slug']}/mail/drafts"
    body = _body(world, open_method="eml", cc=[world["bertil"]])
    async with signed_in(make_app, app_conn, world["bo"]) as client:
        made = await client.post(url, json=body)
        assert made.status_code == 201, made.text
        response = await client.get(made.json()["eml_url"])
        missing = await client.get(f"{url}/{uuid.uuid4()}/eml")
    async with signed_in(make_app, app_conn, world["anna"]) as client:
        other_member = await client.get(made.json()["eml_url"])
    assert response.status_code == 200, response.text
    assert response.headers["content-type"] == "message/rfc822"
    assert response.headers["content-disposition"] == (
        'attachment; filename="utkast-hej-asa-valkommen-till-orebro.eml"'
    )
    assert response.headers["cache-control"] == "no-store"
    parsed = email.message_from_bytes(response.content, policy=policy.default)
    assert parsed["X-Unsent"] == "1" and parsed["From"] is None and parsed["Date"] is None
    assert parsed["Subject"] == SUBJECT
    assert parsed["X-Algamo-CRM-Draft-Id"] == body["draft_id"]
    assert [(a.display_name, a.addr_spec) for a in parsed["To"].addresses] == [
        ("Åsa Öberg", world["asa"])
    ]
    assert [(a.display_name, a.addr_spec) for a in parsed["Cc"].addresses] == [
        ("Bertil Bok", world["bertil"])
    ]
    plain = parsed.get_body(preferencelist=("plain",))
    html = parsed.get_body(preferencelist=("html",))
    assert plain is not None and html is not None
    assert plain.get_content().replace("\r\n", "\n").rstrip("\n") == BODY
    assert "&lt;b&gt;Karin&lt;/b&gt;" in html.get_content()
    # Another member of the same organization, and an id that does not exist.
    assert other_member.status_code == 404 and missing.status_code == 404
