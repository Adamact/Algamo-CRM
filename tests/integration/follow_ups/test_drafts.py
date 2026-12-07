"""**Öppna utkast** for a follow-up (#92) against Postgres, with Microsoft Graph replaced by
httpx.MockTransport: a reply in the thread when the trigger is in the member's own
mailbox, a new draft otherwise, one draft for a double click, reopening and replacing a
deleted draft, the mailto and .eml fallbacks, "Markera som skickat", an expired sign-in,
the refusals and isolation between two organizations. The CRM never sends (R1): every
test checks that no request went to a send endpoint. Fictional people and addresses."""

import asyncio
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

from crm.core import clock
from crm.core.config import Settings, get_settings
from crm.core.db import Database
from crm.follow_ups import engine
from crm.follow_ups.templates import seed_default_templates
from crm.mail.graph.provider import DRAFT_PROPERTY_ID, GraphMailProvider
from crm.mail.provider import MailboxProfile, ProviderTokenSet
from crm.mail.registry import register_mail_provider, registered_providers
from crm.mail.repo import accounts, credentials, links
from crm.mail.scopes import MICROSOFT_MAIL_SCOPES
from crm.main import create_app
from crm.security.csrf import CSRF_HEADER
from crm.security.keyring import keyring_from_settings
from crm.tenant.tx import system_tx
from integration.conftest import AppConnection, HarnessDatabase
from integration.tenancy import add_member, create_org, create_user, in_context, sign_in

pytestmark = pytest.mark.integration

SENT_AT = datetime(2026, 11, 24, 9, 30, tzinfo=UTC)
GRAPH = "/v1.0/me/messages"
THREAD = "<html><head></head><body><p>Tidigare mejl i tråden</p></body></html>"


class Mailbox:
    """One Outlook mailbox behind the Graph endpoints a draft may use. Records every
    request; a request to a send endpoint fails the test (R1)."""

    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []
        self.items: dict[str, dict[str, Any]] = {}
        self.refusal: str | None = None
        self.delay = 0.0
        self.number = 0

    def add_sent(self, item_id: str, subject: str) -> None:
        self.items[item_id] = {
            "id": item_id,
            "subject": subject,
            "isDraft": False,
            "conversationId": f"konversation-{item_id}",
            "body": {"contentType": "html", "content": THREAD},
        }

    def calls(self, method: str, suffix: str = "") -> list[httpx.Request]:
        return [
            r
            for r in self.requests
            if r.method == method and r.url.path.startswith(GRAPH) and r.url.path.endswith(suffix)
        ]

    def creates(self) -> list[httpx.Request]:
        return [
            r
            for r in self.requests
            if r.method == "POST" and (r.url.path == GRAPH or r.url.path.endswith("/createReply"))
        ]

    def graph_calls(self) -> list[httpx.Request]:
        return [r for r in self.requests if r.url.path.startswith("/v1.0/")]

    def _new(self, subject: str, to: list[Any], conversation: str, body: dict[str, Any]) -> Any:
        self.number += 1
        item_id = f"AAMk-utkast-{self.number}"
        self.items[item_id] = {
            "id": item_id,
            "subject": subject,
            "isDraft": True,
            "toRecipients": to,
            "conversationId": conversation,
            "internetMessageId": f"<utkast-{self.number}@exempel.example>",
            "webLink": f"https://outlook.office365.com/owa/?ItemID={item_id}",
            "createdDateTime": "2026-12-02T09:00:00Z",
            "body": body,
            "correlation": None,
        }
        return self.items[item_id]

    @staticmethod
    def _out(item: dict[str, Any]) -> dict[str, Any]:
        return {k: v for k, v in item.items() if k != "correlation"}

    async def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        path = request.url.path
        assert not path.lower().rstrip("/").endswith("/send"), "the CRM never sends (R1)"
        if path.endswith("/oauth2/v2.0/token"):
            if self.refusal:
                return httpx.Response(
                    400,
                    json={"error": self.refusal, "error_description": "AADSTS70008: x"},
                )
            return httpx.Response(
                200,
                json={
                    "access_token": "fiktiv-access-ny",
                    "refresh_token": "fiktiv-refresh-ny",
                    "expires_in": 3600,
                    "scope": " ".join(MICROSOFT_MAIL_SCOPES),
                },
            )
        if self.delay and request.method == "POST":
            await asyncio.sleep(self.delay)
        if request.method == "POST" and path == GRAPH:
            payload = json.loads(request.content.decode("utf-8"))
            item = self._new(
                payload["subject"],
                payload["toRecipients"],
                f"konversation-ny-{self.number + 1}",
                payload["body"],
            )
            item["correlation"] = payload["singleValueExtendedProperties"][0]["value"]
            return httpx.Response(201, json=self._out(item))
        if request.method == "POST" and path.endswith("/createReply"):
            original = self.items.get(path.removeprefix(GRAPH + "/").removesuffix("/createReply"))
            if original is None:
                return httpx.Response(404, json={"error": {"code": "ErrorItemNotFound"}})
            payload = json.loads(request.content.decode("utf-8"))
            item = self._new(
                f"SV: {original['subject']}",
                payload["message"]["toRecipients"],
                original["conversationId"],
                {"contentType": "html", "content": THREAD},
            )
            return httpx.Response(201, json=self._out(item))
        if request.method == "PATCH" and path.startswith(GRAPH + "/"):
            item = self.items[path.removeprefix(GRAPH + "/")]
            payload = json.loads(request.content.decode("utf-8"))
            item["body"] = payload["body"]
            item["correlation"] = payload["singleValueExtendedProperties"][0]["value"]
            return httpx.Response(200, json=self._out(item))
        if request.method == "GET" and path == "/v1.0/me/mailFolders/drafts/messages":
            wanted = request.url.params["$filter"].rsplit("ep/value eq '", 1)[1].removesuffix("')")
            found = [
                self._out(i)
                for i in self.items.values()
                if i["isDraft"] and i.get("correlation") == wanted
            ]
            return httpx.Response(200, json={"value": found})
        if request.method == "GET" and path.startswith(GRAPH + "/"):
            found = self.items.get(path.removeprefix(GRAPH + "/"))
            if found is None:
                return httpx.Response(404, json={"error": {"code": "ErrorItemNotFound"}})
            return httpx.Response(200, json=self._out(found))
        raise AssertionError(f"unexpected call: {request.method} {path}")


@pytest.fixture
def mailbox() -> Mailbox:
    return Mailbox()


@pytest.fixture
def make_app(
    test_database: HarnessDatabase, monkeypatch: pytest.MonkeyPatch, mailbox: Mailbox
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
        transport = httpx.MockTransport(mailbox.handler)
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


@pytest.fixture
async def db(test_database: HarnessDatabase) -> AsyncIterator[Database]:
    database = Database(test_database.app_url, max_size=4)
    await database.open()
    try:
        yield database
    finally:
        await database.close()


async def _connect(
    app_conn: AppConnection,
    settings: Settings,
    user: uuid.UUID,
    org: uuid.UUID,
    *,
    expires_at: datetime | None = None,
) -> uuid.UUID:
    """A Microsoft mailbox of `user`, linked in `org`."""
    async with in_context(app_conn, user_id=user):
        account = await accounts.connect_account(
            app_conn,
            user,
            "microsoft",
            MailboxProfile(
                provider_account_id=uuid.uuid4().hex,
                email_address=f"brevlada.{uuid.uuid4().hex[:8]}@example.com",
            ),
            MICROSOFT_MAIL_SCOPES,
        )
        await credentials.store_tokens(
            app_conn,
            keyring_from_settings(settings),
            user,
            account["id"],
            ProviderTokenSet(
                access_token="fiktiv-access",  # noqa: S106 - fictional
                refresh_token="fiktiv-refresh",  # noqa: S106 - fictional
                expires_at=expires_at or datetime.now(UTC) + timedelta(hours=1),
                granted_scopes=MICROSOFT_MAIL_SCOPES,
            ),
        )
    async with in_context(app_conn, org_id=org, user_id=user):
        await links.create_link(app_conn, org, user, account["id"])
    found: uuid.UUID = account["id"]
    return found


async def _one(conn: AppConnection, query: str, params: tuple[Any, ...]) -> Any:
    cur = await conn.execute(query.encode(), params)
    row = await cur.fetchone()
    assert row is not None
    return row["id"]


async def _contact(
    owner: AppConnection,
    org: uuid.UUID,
    first: str,
    last: str,
    address: str | None,
    *,
    do_not_contact: bool = False,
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
            " outreach_status, preferred_language, do_not_contact)"
            " values (%s, %s, %s, %s, 'not_contacted', 'sv', %s) returning id",
            (org, first, last, company, do_not_contact),
        )
        if address:
            await owner.execute(
                "insert into person_emails (organization_id, person_id, email, is_primary)"
                " values (%s, %s, %s, true)",
                (org, person, address),
            )
    return person


async def _sent(db: Database, org: uuid.UUID, contact: uuid.UUID, actor: uuid.UUID) -> Any:
    """A logged send (as "Logga utskick" would) and the follow-up it started."""
    with clock.freeze(SENT_AT):
        async with system_tx(db, org) as conn:
            event = await engine.record_outreach_sent(
                conn,
                org,
                contact_id=contact,
                occurred_at=SENT_AT,
                actor_user_id=actor,
                subject="Offert våren 2027",
            )
            cur = await conn.execute(
                "select id from follow_ups where organization_id = %s and trigger_event_id = %s",
                (org, event),
            )
            row = await cur.fetchone()
    assert row is not None
    return event, row["id"]


async def _in_mailbox(
    owner: AppConnection,
    org: uuid.UUID,
    event: uuid.UUID,
    account: uuid.UUID,
    user: uuid.UUID,
    provider_id: str,
) -> None:
    """The send's message as MAIL's sync stores it: a copy in this mailbox."""
    async with in_context(owner, org_id=org):
        message = await _one(
            owner,
            "insert into email_messages (organization_id, dedupe_key, direction, subject,"
            " sent_at) values (%s, %s, 'outbound', 'Offert våren 2027', %s) returning id",
            (org, f"<{provider_id}@exempel.example>", SENT_AT),
        )
        await owner.execute(
            "insert into email_message_sources (organization_id, email_message_id,"
            " mail_account_id, user_id, provider_message_id, folder_id)"
            " values (%s, %s, %s, %s, %s, 'sentitems')",
            (org, message, account, user, provider_id),
        )
        await owner.execute(
            "update outreach_events set email_message_id = %s where organization_id = %s"
            " and id = %s",
            (message, org, event),
        )


@pytest.fixture
async def world(
    owner_conn: AppConnection, app_conn: AppConnection, db: Database, make_app: Any
) -> dict[str, Any]:
    """Organization A: Anna (mailbox linked), Karl (his own mailbox), Bo (no mailbox),
    Åsa Öberg with a follow-up for attempt 1. Organization B: Britt and B's own follow-up
    and template. A has the six default follow-up templates."""
    settings = get_settings()
    tag = uuid.uuid4().hex[:8]
    slug, slug_b = f"fa-{tag}", f"fb-{tag}"
    org, org_b = (
        await create_org(owner_conn, "Utkast A AB", slug),
        await create_org(owner_conn, "Utkast B AB", slug_b),
    )
    anna, karl, bo, britt = [await create_user(owner_conn) for _ in range(4)]
    for user, name in ((anna, "Anna Exempel"), (karl, "Karl Exempel"), (bo, "Bo Exempel")):
        await add_member(owner_conn, org, user)
        await owner_conn.execute("update users set display_name = %s where id = %s", (name, user))
    await add_member(owner_conn, org_b, britt)
    for each in (org, org_b):
        async with in_context(owner_conn, org_id=each):
            await seed_default_templates(owner_conn, each)
    account = await _connect(app_conn, settings, anna, org)
    karl_account = await _connect(app_conn, settings, karl, org)
    asa = f"asa.oberg.{tag}@example.com"
    contact = await _contact(owner_conn, org, "Åsa", "Öberg", asa)
    event, follow_up = await _sent(db, org, contact, anna)
    contact_b = await _contact(owner_conn, org_b, "Åsa", "Öberg", f"asa.{tag}@b.example")
    _, follow_up_b = await _sent(db, org_b, contact_b, britt)
    async with in_context(owner_conn, org_id=org_b):
        cur = await owner_conn.execute(
            "select id from email_templates where organization_id = %s limit 1", (org_b,)
        )
        template_b = (await cur.fetchone())["id"]
    return {
        "org": org,
        "slug": slug,
        "org_b": org_b,
        "anna": anna,
        "karl": karl,
        "bo": bo,
        "britt": britt,
        "account": account,
        "karl_account": karl_account,
        "asa": asa,
        "contact": contact,
        "event": event,
        "follow_up": follow_up,
        "follow_up_b": follow_up_b,
        "template_b": template_b,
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


def _url(world: dict[str, Any], follow_up: uuid.UUID | None = None) -> str:
    return f"/api/o/{world['slug']}/follow-ups/{follow_up or world['follow_up']}/draft"


async def _drafts(conn: AppConnection, org: uuid.UUID) -> list[dict[str, Any]]:
    async with in_context(conn, org_id=org):
        cur = await conn.execute(
            "select * from email_drafts where organization_id = %s order by created_at", (org,)
        )
        return list(await cur.fetchall())


async def _follow_ups(conn: AppConnection, org: uuid.UUID) -> list[dict[str, Any]]:
    async with in_context(conn, org_id=org):
        cur = await conn.execute(
            "select * from follow_ups where organization_id = %s order by created_at", (org,)
        )
        return list(await cur.fetchall())


def _never_sent(mailbox: Mailbox) -> None:
    for request in mailbox.requests:
        segments = [s.lower() for s in request.url.path.split("/") if s]
        assert not request.url.path.lower().endswith("/send"), request.url.path
        assert not {"send", "sendmail", "reply", "replyall", "forward"} & set(segments)


async def test_a_trigger_in_the_own_mailbox_gives_a_reply_in_the_thread(
    make_app: Callable[..., Any],
    world: dict[str, Any],
    app_conn: AppConnection,
    owner_conn: AppConnection,
    mailbox: Mailbox,
) -> None:
    mailbox.add_sent("AAMk-original-1", "Offert våren 2027")
    await _in_mailbox(
        owner_conn, world["org"], world["event"], world["account"], world["anna"], "AAMk-original-1"
    )
    async with signed_in(make_app, app_conn, world["anna"]) as client:
        response = await client.post(_url(world), json={})
        assert response.status_code == 200, response.text
        timeline = await client.get(f"/api/o/{world['slug']}/timeline/person/{world['contact']}")
        queue = await client.get(f"/api/o/{world['slug']}/follow-ups/queue?owner=all")
    answer = response.json()
    assert answer["open_method"] == "outlook_web" and answer["status"] == "created"
    assert answer["url"] == "https://outlook.office365.com/owa/?ItemID=AAMk-utkast-1"
    assert (answer["reused"], answer["missing"], answer["reconnect"]) == (False, [], False)

    # 1. createReply with the recipient set explicitly (a reply to one's own sent item
    #    would go to oneself), and nothing else: no `comment`.
    (reply,) = mailbox.calls("POST", "/createReply")
    assert reply.url.path == f"{GRAPH}/AAMk-original-1/createReply"
    assert json.loads(reply.content.decode("utf-8")) == {
        "message": {
            "toRecipients": [{"emailAddress": {"address": world["asa"], "name": "Åsa Öberg"}}]
        }
    }
    # 2. PATCH: the template's text above the quoted thread, and the correlation id.
    (patch,) = mailbox.calls("PATCH")
    patched = json.loads(patch.content.decode("utf-8"))
    assert patched["singleValueExtendedProperties"] == [
        {"id": DRAFT_PROPERTY_ID, "value": answer["draft_id"]}
    ]
    content = patched["body"]["content"]
    assert content.startswith("<html><head></head><body><p>Hej Åsa,</p>")
    assert "mejl från 24 november." in content
    assert content.endswith("<p>Tidigare mejl i tråden</p></body></html>")
    assert mailbox.calls("POST", "/messages") == []  # no new draft beside the reply
    _never_sent(mailbox)

    (row,) = await _drafts(owner_conn, world["org"])
    assert row["follow_up_id"] == world["follow_up"]
    assert row["subject"] == "SV: Offert våren 2027"
    assert row["provider_message_id"] == "AAMk-utkast-1"
    assert row["conversation_id"] == "konversation-AAMk-original-1"
    assert row["template_id"] is not None
    async with in_context(owner_conn, org_id=world["org"]):
        cur = await owner_conn.execute(
            "select metadata from audit_log where organization_id = %s"
            " and action = 'email_draft.created'",
            (world["org"],),
        )
        (audit,) = await cur.fetchall()
    assert audit["metadata"]["follow_up_id"] == str(world["follow_up"])

    entries = [
        i["payload"]
        for i in timeline.json()["items"]
        if i["payload"].get("event") == "draft_opened"
    ]
    assert entries == [
        {
            "event": "draft_opened",
            "follow_up_id": str(world["follow_up"]),
            "kind": "no_reply",
            "attempt": 1,
            "draft_id": answer["draft_id"],
            "open_method": "outlook_web",
        }
    ]
    rows = [r for s in queue.json()["sections"] for r in s["rows"]]
    (mine,) = [r for r in rows if r["follow_up"]["id"] == str(world["follow_up"])]
    assert mine["draft_opened"] is True
    assert mine["draft"] == {"available": True, "reason": None}


async def test_a_trigger_in_another_members_mailbox_gives_a_new_draft(
    make_app: Callable[..., Any],
    world: dict[str, Any],
    app_conn: AppConnection,
    owner_conn: AppConnection,
    mailbox: Mailbox,
) -> None:
    mailbox.add_sent("AAMk-karls-1", "Offert våren 2027")
    await _in_mailbox(
        owner_conn,
        world["org"],
        world["event"],
        world["karl_account"],
        world["karl"],
        "AAMk-karls-1",
    )
    async with signed_in(make_app, app_conn, world["anna"]) as client:
        response = await client.post(_url(world))
    assert response.status_code == 200, response.text
    assert mailbox.calls("POST", "/createReply") == []
    (created,) = mailbox.calls("POST", "/messages")
    payload = json.loads(created.content.decode("utf-8"))
    assert payload["subject"] == "Följer upp mitt tidigare mejl"
    assert payload["toRecipients"] == [
        {"emailAddress": {"address": world["asa"], "name": "Åsa Öberg"}}
    ]
    assert payload["body"]["content"].startswith("<p>Hej Åsa,</p>")
    _never_sent(mailbox)
    (row,) = await _drafts(owner_conn, world["org"])
    assert row["subject"] == "Följer upp mitt tidigare mejl"


async def test_a_double_click_makes_one_draft(
    make_app: Callable[..., Any],
    world: dict[str, Any],
    app_conn: AppConnection,
    owner_conn: AppConnection,
    mailbox: Mailbox,
) -> None:
    mailbox.delay = 0.3  # Graph is slow: the second click arrives while the first works
    async with signed_in(make_app, app_conn, world["anna"]) as client:
        first, second = await asyncio.gather(
            client.post(_url(world), json={}), client.post(_url(world), json={})
        )
    assert first.status_code == second.status_code == 200, (first.text, second.text)
    assert first.json()["draft_id"] == second.json()["draft_id"]
    assert first.json()["url"] == second.json()["url"]
    assert sorted([first.json()["reused"], second.json()["reused"]]) == [False, True]
    assert len(mailbox.creates()) == 1
    assert len(await _drafts(owner_conn, world["org"])) == 1
    _never_sent(mailbox)


async def test_a_later_click_reopens_the_draft_and_a_deleted_one_is_made_again(
    make_app: Callable[..., Any],
    world: dict[str, Any],
    app_conn: AppConnection,
    owner_conn: AppConnection,
    mailbox: Mailbox,
) -> None:
    async with signed_in(make_app, app_conn, world["anna"]) as client:
        first = (await client.post(_url(world))).json()
        again = await client.post(_url(world))
        assert again.status_code == 200
        assert (again.json()["draft_id"], again.json()["reused"]) == (first["draft_id"], True)
        assert len(mailbox.creates()) == 1

        # Deleted in Outlook (404): a new draft, and the old row says so.
        del mailbox.items["AAMk-utkast-1"]
        replaced = await client.post(_url(world))
        assert replaced.status_code == 200, replaced.text
        assert replaced.json()["draft_id"] != first["draft_id"]
        assert replaced.json()["reused"] is False
        assert replaced.json()["url"].endswith("AAMk-utkast-2")
        assert len(mailbox.creates()) == 2

        # The member sent it from Outlook: recorded as sent, the follow-up is done and the
        # next attempt is scheduled.
        mailbox.items["AAMk-utkast-2"]["isDraft"] = False
        sent = await client.post(_url(world))
    assert sent.status_code == 409
    assert sent.json()["error"]["code"] == "follow_up_state"
    old, new = await _drafts(owner_conn, world["org"])
    assert (old["status"], old["status_reason"]) == ("created", "not_found")
    assert new["status"] == "sent"
    follow_ups = await _follow_ups(owner_conn, world["org"])
    assert [(f["attempt_number"], f["status"], f["resolution"]) for f in follow_ups] == [
        (1, "done", "sent"),
        (2, "open", None),
    ]
    _never_sent(mailbox)


async def test_without_a_mailbox_the_mailto_link_encodes_swedish_letters(
    make_app: Callable[..., Any],
    world: dict[str, Any],
    app_conn: AppConnection,
    owner_conn: AppConnection,
    mailbox: Mailbox,
) -> None:
    async with signed_in(make_app, app_conn, world["bo"]) as client:
        response = await client.post(_url(world))
        again = await client.post(_url(world))
    assert response.status_code == 200, response.text
    answer = response.json()
    assert answer["open_method"] == "mailto" and answer["reconnect"] is False
    link = answer["mailto_url"]
    assert link.startswith(f"mailto:{world['asa']}?")
    for encoded in ("%C3%A5", "%C3%A4", "%C3%B6", "%0D%0A"):  # å ä ö and a line break
        assert encoded in link, encoded
    assert "Hej%20%C3%85sa" in link
    assert answer["clipboard"]["subject_line"] == "Ämne: Följer upp mitt tidigare mejl"
    # Asked again within the hour: the same prepared text.
    assert (again.json()["draft_id"], again.json()["reused"]) == (answer["draft_id"], True)
    assert mailbox.requests == []  # no Graph call at all
    (row,) = await _drafts(owner_conn, world["org"])
    assert (row["open_method"], row["follow_up_id"]) == ("mailto", world["follow_up"])


async def test_a_long_text_gives_an_unsent_eml_file(
    make_app: Callable[..., Any],
    world: dict[str, Any],
    app_conn: AppConnection,
    owner_conn: AppConnection,
    mailbox: Mailbox,
) -> None:
    async with in_context(owner_conn, org_id=world["org"]):
        template = await _one(
            owner_conn,
            "insert into email_templates (organization_id, name, purpose, subject, body)"
            " values (%s, 'Lång', 'follow_up', 'Följer upp', %s) returning id",
            (world["org"], "Hej {kontakt.fornamn},\n\n" + "Lång text på svenska. " * 200),
        )
    async with signed_in(make_app, app_conn, world["bo"]) as client:
        response = await client.post(_url(world), json={"template_id": str(template)})
        assert response.status_code == 200, response.text
        answer = response.json()
        eml = await client.get(answer["eml_url"])
    assert answer["open_method"] == "eml"
    assert (answer["mailto_url"], answer["mailto_reason"]) == (None, "too_long")
    assert eml.status_code == 200
    message = email.message_from_bytes(eml.content, policy=policy.default)
    assert message["X-Unsent"] == "1"
    assert message["Subject"] == "Följer upp"
    assert world["asa"] in message["To"]
    assert mailbox.requests == []


async def test_marking_a_fallback_as_sent_fulfils_the_follow_up(
    make_app: Callable[..., Any],
    world: dict[str, Any],
    app_conn: AppConnection,
    owner_conn: AppConnection,
) -> None:
    async with signed_in(make_app, app_conn, world["bo"]) as client:
        draft = (await client.post(_url(world))).json()
        marked = await client.post(
            f"/api/o/{world['slug']}/mail/drafts/{draft['draft_id']}/mark-sent"
        )
        assert marked.status_code == 200, marked.text
        closed = await client.post(_url(world))
    assert closed.status_code == 409 and closed.json()["error"]["code"] == "follow_up_state"
    async with in_context(owner_conn, org_id=world["org"]):
        cur = await owner_conn.execute(
            "select source, email_draft_id, fulfilled_follow_up_id from outreach_events"
            " where organization_id = %s and email_draft_id is not null",
            (world["org"],),
        )
        (event,) = await cur.fetchall()
    assert event["source"] == "manual"
    assert event["email_draft_id"] == uuid.UUID(draft["draft_id"])
    assert event["fulfilled_follow_up_id"] == world["follow_up"]
    follow_ups = await _follow_ups(owner_conn, world["org"])
    assert [(f["attempt_number"], f["status"], f["resolution"]) for f in follow_ups] == [
        (1, "done", "sent"),
        (2, "open", None),
    ]


async def test_an_expired_sign_in_falls_back_and_asks_to_reconnect(
    make_app: Callable[..., Any],
    world: dict[str, Any],
    app_conn: AppConnection,
    owner_conn: AppConnection,
    mailbox: Mailbox,
) -> None:
    # Karl's access token has expired and Microsoft refuses the refresh token.
    async with in_context(app_conn, user_id=world["karl"]):
        await credentials.store_tokens(
            app_conn,
            keyring_from_settings(get_settings()),
            world["karl"],
            world["karl_account"],
            ProviderTokenSet(
                access_token="fiktiv-access-gammal",  # noqa: S106 - fictional
                refresh_token="fiktiv-refresh-gammal",  # noqa: S106 - fictional
                expires_at=datetime.now(UTC) - timedelta(minutes=5),
                granted_scopes=MICROSOFT_MAIL_SCOPES,
            ),
        )
    mailbox.refusal = "invalid_grant"
    async with signed_in(make_app, app_conn, world["karl"]) as client:
        response = await client.post(_url(world))
        again = await client.post(_url(world))
    assert response.status_code == 200, response.text
    answer = response.json()
    assert answer["open_method"] == "mailto" and answer["reconnect"] is True
    assert answer["mailto_url"].startswith(f"mailto:{world['asa']}?")
    assert mailbox.graph_calls() == []  # only the refused token refresh
    # Now the account needs a new sign-in: no Graph call, the fallback again.
    assert again.status_code == 200
    assert (again.json()["reconnect"], again.json()["open_method"]) == (True, "mailto")
    async with in_context(app_conn, user_id=world["karl"]):
        cur = await app_conn.execute(
            "select status, status_reason from mail_accounts where id = %s",
            (world["karl_account"],),
        )
        account = await cur.fetchone()
    assert (account["status"], account["status_reason"]) == ("needs_reauth", "invalid_grant")


async def test_missing_values_are_asked_about_first(
    make_app: Callable[..., Any],
    world: dict[str, Any],
    app_conn: AppConnection,
    owner_conn: AppConnection,
) -> None:
    async with in_context(owner_conn, org_id=world["org"]):
        template = await _one(
            owner_conn,
            "insert into email_templates (organization_id, name, purpose, subject, body)"
            " values (%s, 'Affär', 'follow_up', 'Om {affar.namn}', 'Hej {kontakt.fornamn}')"
            " returning id",
            (world["org"],),
        )
    body = {"template_id": str(template)}
    async with signed_in(make_app, app_conn, world["bo"]) as client:
        asked = await client.post(_url(world), json=body)
        assert await _drafts(owner_conn, world["org"]) == []
        anyway = await client.post(_url(world), json={**body, "open_anyway": True})
    assert asked.status_code == 409
    assert asked.json()["error"]["code"] == "missing_values"
    assert asked.json()["error"]["missing"] == ["affar.namn"]
    assert anyway.status_code == 200, anyway.text
    assert anyway.json()["missing"] == ["affar.namn"]
    assert anyway.json()["clipboard"]["subject_line"] == "Ämne: Om"


async def test_refusals_and_the_queue_rows_reason(
    make_app: Callable[..., Any],
    world: dict[str, Any],
    app_conn: AppConnection,
    owner_conn: AppConnection,
    db: Database,
    mailbox: Mailbox,
) -> None:
    org = world["org"]
    blocked = await _contact(owner_conn, org, "Dora", "Döss", "dora@example.com")
    _, blocked_follow_up = await _sent(db, org, blocked, world["anna"])
    async with in_context(owner_conn, org_id=org):
        await owner_conn.execute(
            "update people set do_not_contact = true where id = %s", (blocked,)
        )
    silent = await _contact(owner_conn, org, "Ebbe", "Ödman", "ebbe@example.com")
    _, silent_follow_up = await _sent(db, org, silent, world["anna"])
    async with in_context(owner_conn, org_id=org):
        await owner_conn.execute(
            "update person_emails set deleted_at = now() where person_id = %s", (silent,)
        )
    async with signed_in(make_app, app_conn, world["anna"]) as client:
        refused = await client.post(_url(world, blocked_follow_up))
        no_email = await client.post(_url(world, silent_follow_up))
        queue = await client.get(f"/api/o/{world['slug']}/follow-ups/queue?owner=all")
    assert refused.status_code == 409
    assert refused.json()["error"]["code"] == "do_not_contact"
    assert no_email.status_code == 422 and no_email.json()["error"]["code"] == "no_email"
    rows = {r["follow_up"]["id"]: r for s in queue.json()["sections"] for r in s["rows"]}
    if str(blocked_follow_up) in rows:  # "Kontakta inte" may have closed it already
        assert rows[str(blocked_follow_up)]["draft"]["reason"] == "do_not_contact"
    assert rows[str(silent_follow_up)]["draft"] == {"available": False, "reason": "no_email"}
    assert rows[str(world["follow_up"])]["draft"] == {"available": True, "reason": None}
    assert mailbox.requests == []


async def _deal(
    owner_conn: AppConnection, org: uuid.UUID, owner: uuid.UUID, contact: uuid.UUID | None
) -> uuid.UUID:
    async with in_context(owner_conn, org_id=org):
        pipeline = await _one(
            owner_conn,
            "insert into pipelines (organization_id, name, kind, currency, position)"
            " values (%s, 'Försäljning', 'sales', 'SEK', 99) returning id",
            (org,),
        )
        stage = await _one(
            owner_conn,
            "insert into pipeline_stages (organization_id, pipeline_id, key, name, category,"
            " position) values (%s, %s, 'ny', 'Ny', 'open', 0) returning id",
            (org, pipeline),
        )
        deal: uuid.UUID = await _one(
            owner_conn,
            "insert into deals (organization_id, name, pipeline_id, stage_id, currency,"
            " position, owner_user_id, primary_contact_id)"
            " values (%s, 'Årsavtal', %s, %s, 'SEK', 'a0', %s, %s) returning id",
            (org, pipeline, stage, owner, contact),
        )
    return deal


async def test_a_deal_reminder_goes_to_the_deals_contact_and_needs_one(
    make_app: Callable[..., Any],
    world: dict[str, Any],
    app_conn: AppConnection,
    owner_conn: AppConnection,
    mailbox: Mailbox,
) -> None:
    """A follow-up on a deal (no contact of its own) is written to the deal's primary
    contact; a deal without one is refused with `no_contact`, before any Graph call."""
    org = world["org"]
    with_contact = await _deal(owner_conn, org, world["anna"], world["contact"])
    without = await _deal(owner_conn, org, world["anna"], None)
    base = f"/api/o/{world['slug']}"
    async with signed_in(make_app, app_conn, world["anna"]) as client:
        reminders = []
        for deal in (with_contact, without):
            made = await client.post(
                f"{base}/follow-ups", json={"deal_id": str(deal), "due_date": "2026-12-15"}
            )
            assert made.status_code == 201, made.text
            reminders.append(uuid.UUID(made.json()["follow_up"]["id"]))
        refused = await client.post(_url(world, reminders[1]))
        assert refused.status_code == 422 and refused.json()["error"]["code"] == "no_contact"
        assert mailbox.requests == []
        response = await client.post(_url(world, reminders[0]))
    assert response.status_code == 200, response.text
    (created,) = mailbox.calls("POST", "/messages")
    payload = json.loads(created.content.decode("utf-8"))
    assert payload["toRecipients"] == [
        {"emailAddress": {"address": world["asa"], "name": "Åsa Öberg"}}
    ]
    _never_sent(mailbox)
    (row,) = await _drafts(owner_conn, org)
    assert row["follow_up_id"] == reminders[0] and row["contact_id"] == world["contact"]


async def test_another_organizations_follow_up_or_template_does_not_exist(
    make_app: Callable[..., Any],
    world: dict[str, Any],
    app_conn: AppConnection,
    owner_conn: AppConnection,
    mailbox: Mailbox,
) -> None:
    async with signed_in(make_app, app_conn, world["anna"]) as client:
        theirs = await client.post(_url(world, world["follow_up_b"]), json={})
        their_template = await client.post(
            _url(world), json={"template_id": str(world["template_b"])}
        )
        unknown = await client.post(_url(world, uuid.uuid4()), json={})
    for response in (theirs, their_template, unknown):
        assert response.status_code == 404, response.text
    assert mailbox.requests == []  # no Graph call
    assert await _drafts(owner_conn, world["org"]) == []
    assert await _drafts(owner_conn, world["org_b"]) == []
