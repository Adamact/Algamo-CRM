"""The offert status workflow (#121): status actions, "Ny version", "Förbered e-post", the
kanban card's quote, history, timeline and audit. Fictional people and addresses only."""

import asyncio
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
from cryptography.fernet import Fernet
from fastapi import FastAPI

from crm.core import clock
from crm.core.config import get_settings
from crm.mail.provider import CreatedDraft, DraftInput, DraftLink, ProviderContext
from crm.mail.registry import register_mail_provider, registered_providers
from crm.mail.scopes import MICROSOFT_MAIL_SCOPES
from crm.main import create_app
from crm.security.csrf import CSRF_HEADER
from crm.security.forbidden_scopes import FORBIDDEN_MAIL_SCOPES
from integration.conftest import AppConnection, HarnessDatabase
from integration.follow_ups.test_drafts import _connect
from integration.kunder.test_quotes import (  # noqa: F401 - `world` is a fixture
    World,
    deal,
    err,
    events,
    new_quote,
    ok,
    stages,
    url,
    world,
)
from integration.tenancy import in_context, sign_in
from integration.test_members import Org, as_user

pytestmark = pytest.mark.integration


async def person(owner: AppConnection, org: Org, first: str, address: str | None = None) -> str:
    """A fictional contact of `org`, with an address on a reserved domain."""
    async with in_context(owner, org_id=org.id):
        cur = await owner.execute(
            "insert into people (organization_id, first_name, last_name, outreach_status,"
            " preferred_language) values (%s, %s, 'Öberg', 'not_contacted', 'sv') returning id",
            (org.id, first),
        )
        row = await cur.fetchone()
        assert row is not None
        if address:
            await owner.execute(
                "insert into person_emails (organization_id, person_id, email, is_primary)"
                " values (%s, %s, %s, true)",
                (org.id, row["id"], address),
            )
    return str(row["id"])


async def status(
    client: httpx.AsyncClient, org: Org, quote: dict[str, Any], action: str, **body: Any
) -> httpx.Response:
    return await client.post(
        url(org, f"quotes/{quote['id']}/status"),
        json={"action": action, "expected_updated_at": quote["updated_at"], **body},
    )


async def audit(owner: AppConnection, org: Org, action: str) -> list[dict[str, Any]]:
    async with in_context(owner, org_id=org.id):
        cur = await owner.execute(
            "select actor_type, actor_user_id, target_id, metadata from audit_log"
            " where organization_id = %s and action = %s order by occurred_at, id",
            (org.id, action),
        )
        return [dict(r) for r in await cur.fetchall()]


async def test_send_records_the_send_moves_the_deal_and_is_guarded(
    client: httpx.AsyncClient,
    app_conn: AppConnection,
    owner_conn: AppConnection,
    world: World,  # noqa: F811
) -> None:
    await as_user(app_conn, client, world.a.member)
    by_key = await stages(client, world.a)
    current = await deal(client, world.a, stage_id=by_key["meeting_booked"]["id"])
    quote = await new_quote(client, world.a, current["id"])
    assert quote["allowed_actions"] == ["send", "withdraw"]

    sent = await ok(await status(client, world.a, quote, "send"))
    assert sent["deal_moved"] is True
    quote_after = sent["quote"]
    assert quote_after["status"] == "sent" and quote_after["sent_at"] is not None
    assert quote_after["allowed_actions"] == ["accept", "reject", "withdraw", "new_version"]
    # The deal moved forward to "Offert skickad" as the quote's doing (R7).
    moves = [
        e for e in await events(owner_conn, world.a, current["id"]) if e["field"] == "stage_id"
    ]
    assert moves[-1]["new_value"] == by_key["quote_sent"]["id"]
    assert moves[-1]["source"] == "quote"

    # History: draft -> sent by the member; the Affär timeline says so; the audit log too.
    changes = [
        (e["old_value"], e["new_value"], e["actor_user_id"])
        for e in await events(owner_conn, world.a, quote["id"])
        if e["field"] == "status"
    ]
    assert changes == [("draft", "sent", world.a.member)]
    on_deal = await ok(await client.get(url(world.a, f"timeline/deal/{current['id']}")))
    keys = [i["payload"]["message_key"] for i in on_deal["items"] if i["kind"] == "child"]
    assert "kunder.child.quoteStatus.sent" in keys
    on_quote = await ok(await client.get(url(world.a, f"timeline/quote/{quote['id']}")))
    status_changes = [
        (c["old"], c["new"], i["actor"]["user_id"])
        for i in on_quote["items"]
        if i["kind"] == "history"
        for c in i["payload"].get("changes", [])
        if c["field"] == "status"
    ]
    assert status_changes == [("draft", "sent", str(world.a.member))]
    [entry] = await audit(owner_conn, world.a, "quote.status_changed")
    assert entry["metadata"] == {
        "action": "send",
        "from": "draft",
        "to": "sent",
        "deal_moved": True,
    }
    assert entry["actor_user_id"] == world.a.member

    # The version it read: a second click with the old version is 409 and changes nothing.
    stale = await status(client, world.a, quote, "withdraw")
    assert (stale.status_code, err(stale)["code"]) == (409, "stale_write")
    again = await ok(await client.get(url(world.a, f"quotes/{quote['id']}")))
    assert again["quote"]["status"] == "sent"
    # Status stays read-only in PATCH.
    patch = await client.patch(
        url(world.a, f"quotes/{quote['id']}"),
        json={"values": {"status": "accepted"}, "expected_updated_at": quote_after["updated_at"]},
    )
    assert patch.status_code == 422


async def test_a_lost_deal_gets_no_new_or_sent_quote_until_it_is_reopened(
    client: httpx.AsyncClient,
    app_conn: AppConnection,
    owner_conn: AppConnection,
    world: World,  # noqa: F811
) -> None:
    await as_user(app_conn, client, world.a.member)
    by_key = await stages(client, world.a)
    current = await deal(client, world.a, stage_id=by_key["meeting_booked"]["id"])
    draft = await new_quote(client, world.a, current["id"])

    async def move_to(stage: str, **extra: Any) -> dict[str, Any]:
        latest = await ok(await client.get(url(world.a, f"deals/{current['id']}")))
        moved = await client.post(
            url(world.a, f"deals/{current['id']}/move"),
            json={
                "stage_id": by_key[stage]["id"],
                "expected_updated_at": latest["deal"]["updated_at"],
                **extra,
            },
        )
        return await ok(moved)

    await move_to("lost", lost_reason="För dyrt")
    send = await status(client, world.a, draft, "send")
    create = await client.post(url(world.a, "quotes"), json={"deal_id": current["id"]})
    for refused in (send, create):
        assert (refused.status_code, err(refused)["code"]) == (409, "deal_lost"), refused.text
    # Nothing changed: the quote is still a draft and the deal still lost.
    still = await ok(await client.get(url(world.a, f"quotes/{draft['id']}")))
    assert still["quote"]["status"] == "draft"
    assert [e for e in await audit(owner_conn, world.a, "quote.status_changed")] == []

    # Reopened, the same quote can be sent.
    await move_to("meeting_booked")
    sent = await ok(await status(client, world.a, still["quote"], "send"))
    assert sent["quote"]["status"] == "sent"


async def test_illegal_transitions_are_409_and_readers_are_refused(
    client: httpx.AsyncClient,
    app_conn: AppConnection,
    world: World,  # noqa: F811
) -> None:
    await as_user(app_conn, client, world.a.member)
    current = await deal(client, world.a)
    quote = await new_quote(client, world.a, current["id"])
    for action in ("accept", "reject", "expire"):
        response = await status(client, world.a, quote, action, reason="Pris")
        assert response.status_code == 409, (action, response.text)
        assert err(response) == {
            "code": "illegal_transition",
            "status": "draft",
            "action": action,
        }
    unknown = await status(client, world.a, quote, "archive")
    assert unknown.status_code == 422
    sent = (await ok(await status(client, world.a, quote, "send")))["quote"]
    # `expire` is the job's alone, also on a sent quote.
    response = await status(client, world.a, sent, "expire")
    assert (response.status_code, err(response)["code"]) == (409, "illegal_transition")
    # Sending a quote whose date has passed would expire it tonight.
    other = await new_quote(
        client, world.a, current["id"], valid_until=(clock.today() - timedelta(days=1)).isoformat()
    )
    response = await status(client, world.a, other, "send")
    assert response.status_code == 422
    assert err(response)["field"] == "valid_until"
    await as_user(app_conn, client, world.a.reader)
    response = await status(client, world.a, sent, "accept")
    assert response.status_code == 403


async def test_accept_asks_before_the_deal_is_won_and_reject_needs_a_reason(
    client: httpx.AsyncClient,
    app_conn: AppConnection,
    owner_conn: AppConnection,
    world: World,  # noqa: F811
) -> None:
    await as_user(app_conn, client, world.a.member)
    by_key = await stages(client, world.a)
    won_key = next(k for k, s in by_key.items() if s["category"] == "won")
    current = await deal(client, world.a)
    first = await new_quote(client, world.a, current["id"])
    first = (await ok(await status(client, world.a, first, "send")))["quote"]

    # [Nej]: the quote is accepted, the deal stays open.
    accepted = await ok(await status(client, world.a, first, "accept"))
    assert accepted["deal_moved"] is False
    assert accepted["quote"]["status"] == "accepted"
    assert accepted["quote"]["decided_at"] is not None
    assert accepted["quote"]["allowed_actions"] == ["new_version"]
    deal_now = (await ok(await client.get(url(world.a, f"deals/{current['id']}"))))["deal"]
    assert deal_now["stage_id"] == by_key["quote_sent"]["id"]

    # [Ja]: moved to Vunnen through the deal service, as the quote's doing.
    second = await new_quote(client, world.a, current["id"])
    second = (await ok(await status(client, world.a, second, "send")))["quote"]
    moved = await ok(await status(client, world.a, second, "accept", move_deal_to_won=True))
    assert moved["deal_moved"] is True
    deal_now = (await ok(await client.get(url(world.a, f"deals/{current['id']}"))))["deal"]
    assert deal_now["stage_id"] == by_key[won_key]["id"]
    last = [e for e in await events(owner_conn, world.a, current["id"]) if e["field"] == "stage_id"]
    assert (last[-1]["new_value"], last[-1]["source"]) == (by_key[won_key]["id"], "quote")

    # "Markera som avböjd" needs an Orsak; it is stored and shown on the quote.
    other_deal = await deal(client, world.a)
    third = await new_quote(client, world.a, other_deal["id"])
    third = (await ok(await status(client, world.a, third, "send")))["quote"]
    response = await status(client, world.a, third, "reject", reason="   ")
    assert response.status_code == 422
    assert (err(response)["field"], err(response)["reason"]) == ("reason", "required")
    response = await status(client, world.a, third, "reject", move_deal_to_won=True, reason="x")
    assert response.status_code == 422
    rejected = await ok(await status(client, world.a, third, "reject", reason="För dyrt i år"))
    assert rejected["quote"]["status"] == "rejected"
    assert rejected["quote"]["decision_reason"] == "För dyrt i år"
    assert rejected["deal_moved"] is False
    # "Återkalla" from a draft.
    fourth = await new_quote(client, world.a, other_deal["id"])
    withdrawn = await ok(await status(client, world.a, fourth, "withdraw"))
    assert withdrawn["quote"]["status"] == "withdrawn"
    actions = [
        e["metadata"]["action"] for e in await audit(owner_conn, world.a, "quote.status_changed")
    ]
    assert actions.count("accept") == 2 and "reject" in actions and "withdraw" in actions


async def test_two_members_accepting_at_once_one_gets_409(
    client: httpx.AsyncClient,
    app_conn: AppConnection,
    world: World,  # noqa: F811
    app: FastAPI,
) -> None:
    await as_user(app_conn, client, world.a.member)
    current = await deal(client, world.a)
    quote = await new_quote(client, world.a, current["id"])
    quote = (await ok(await status(client, world.a, quote, "send")))["quote"]
    other = httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://test",
        headers={**CSRF_HEADER, "Origin": app.state.settings.app_base_url},
    )
    async with other:
        await sign_in(app_conn, other, world.a.admin)
        first, second = await asyncio.gather(
            status(client, world.a, quote, "accept"), status(other, world.a, quote, "accept")
        )
    assert sorted([first.status_code, second.status_code]) == [200, 409]
    loser = first if first.status_code == 409 else second
    assert err(loser)["code"] in ("stale_write", "illegal_transition")


async def test_an_expired_quote_is_resent_only_with_a_new_future_date(
    client: httpx.AsyncClient,
    app_conn: AppConnection,
    owner_conn: AppConnection,
    world: World,  # noqa: F811
) -> None:
    await as_user(app_conn, client, world.a.member)
    current = await deal(client, world.a)
    quote = await new_quote(client, world.a, current["id"])
    async with in_context(owner_conn, org_id=world.a.id):
        await owner_conn.execute(
            "update quotes set status = 'expired', valid_until = %s where id = %s",
            (clock.today() - timedelta(days=2), quote["id"]),
        )
    quote = (await ok(await client.get(url(world.a, f"quotes/{quote['id']}"))))["quote"]
    assert quote["allowed_actions"] == ["send", "new_version"]
    for valid_until, reason in (
        (None, "required"),
        (clock.today().isoformat(), "not_in_future"),
    ):
        response = await status(client, world.a, quote, "send", valid_until=valid_until)
        assert response.status_code == 422
        assert (err(response)["field"], err(response)["reason"]) == ("valid_until", reason)
    later = (clock.today() + timedelta(days=14)).isoformat()
    resent = (await ok(await status(client, world.a, quote, "send", valid_until=later)))["quote"]
    assert (resent["status"], resent["valid_until"]) == ("sent", later)


async def test_new_version_links_the_old_and_the_new_quote_both_ways(
    client: httpx.AsyncClient,
    app_conn: AppConnection,
    owner_conn: AppConnection,
    world: World,  # noqa: F811
) -> None:
    await as_user(app_conn, client, world.a.member)
    current = await deal(client, world.a)
    contact = await person(owner_conn, world.a, "Åsa", "asa.version@example.com")
    draft = await new_quote(
        client, world.a, current["id"], contact_person_id=contact, notes="Rabatt första året"
    )
    response = await client.post(
        url(world.a, f"quotes/{draft['id']}/new-version"),
        json={"expected_updated_at": draft["updated_at"]},
    )
    assert (response.status_code, err(response)["code"]) == (409, "illegal_transition")
    sent = (await ok(await status(client, world.a, draft, "send")))["quote"]
    rejected = (await ok(await status(client, world.a, sent, "reject", reason="Pris")))["quote"]
    response = await client.post(
        url(world.a, f"quotes/{rejected['id']}/new-version"),
        json={"expected_updated_at": draft["updated_at"]},
    )
    assert (response.status_code, err(response)["code"]) == (409, "stale_write")

    created = await ok(
        await client.post(
            url(world.a, f"quotes/{rejected['id']}/new-version"),
            json={"expected_updated_at": rejected["updated_at"]},
        )
    )
    new = created["quote"]
    assert new["status"] == "draft"
    assert new["quote_number"] != rejected["quote_number"]
    assert new["supersedes"] == {
        "id": rejected["id"],
        "quote_number": rejected["quote_number"],
        "deleted": False,
    }
    assert (new["contact_person_id"], new["notes"], new["amount_minor"]) == (
        contact,
        "Rabatt första året",
        rejected["amount_minor"],
    )
    assert new["sent_at"] is None and new["decision_reason"] is None
    old = (await ok(await client.get(url(world.a, f"quotes/{rejected['id']}"))))["quote"]
    assert old["superseded_by"] == {"id": new["id"], "quote_number": new["quote_number"]}
    assert old["allowed_actions"] == []
    # Only one new version per quote.
    response = await client.post(
        url(world.a, f"quotes/{rejected['id']}/new-version"),
        json={"expected_updated_at": old["updated_at"]},
    )
    assert (response.status_code, err(response)["code"]) == (409, "illegal_transition")
    [entry] = await audit(owner_conn, world.a, "quote.new_version")
    assert entry["metadata"]["new_quote_id"] == new["id"]
    assert str(entry["target_id"]) == rejected["id"]


async def test_the_kanban_card_shows_the_latest_live_quote(
    client: httpx.AsyncClient,
    app_conn: AppConnection,
    world: World,  # noqa: F811
) -> None:
    await as_user(app_conn, client, world.a.member)
    current = await deal(client, world.a)
    first = await new_quote(client, world.a, current["id"], amount_minor=100_000)
    second = await new_quote(client, world.a, current["id"], amount_minor=250_000)
    await ok(await status(client, world.a, second, "send"))

    async def card() -> dict[str, Any]:
        board = await ok(await client.get(url(world.a, "deals/board")))
        return next(
            c for column in board["columns"] for c in column["cards"] if c["id"] == current["id"]
        )

    latest = (await card())["latest_quote"]
    assert (latest["id"], latest["status"], latest["amount_minor"]) == (
        second["id"],
        "sent",
        250_000,
    )
    await ok(await client.delete(url(world.a, f"quotes/{second['id']}")))
    assert (await card())["latest_quote"]["id"] == first["id"]


async def test_prepare_draft_changes_no_status_and_shows_on_the_quote(
    client: httpx.AsyncClient,
    app_conn: AppConnection,
    owner_conn: AppConnection,
    world: World,  # noqa: F811
) -> None:
    await as_user(app_conn, client, world.a.member)
    current = await deal(client, world.a)
    no_contact = await new_quote(client, world.a, current["id"])
    response = await client.post(url(world.a, f"quotes/{no_contact['id']}/draft"), json={})
    assert (response.status_code, err(response)["code"]) == (422, "no_contact")

    contact = await person(owner_conn, world.a, "Åsa", "asa.offert@example.com")
    quote = await new_quote(client, world.a, current["id"], contact_person_id=contact)
    answer = await ok(await client.post(url(world.a, f"quotes/{quote['id']}/draft"), json={}))
    # No mailbox here: the mailto link (or .eml) and the text to copy.
    assert answer["open_method"] in ("mailto", "eml")
    subject = answer["clipboard"]["subject_line"]
    assert subject == f"Ämne: Offert {quote['quote_number']} \N{EN DASH} {quote['title']}"
    assert "Hej Åsa" in answer["clipboard"]["body"]
    assert answer["clipboard"]["recipients"] == "asa.offert@example.com"
    after = (await ok(await client.get(url(world.a, f"quotes/{quote['id']}"))))["quote"]
    assert after["status"] == "draft" and after["updated_at"] == quote["updated_at"]
    async with in_context(owner_conn, org_id=world.a.id):
        cur = await owner_conn.execute(
            "select quote_id, deal_id, status from email_drafts where id = %s",
            (answer["draft_id"],),
        )
        row = await cur.fetchone()
    assert row is not None and str(row["quote_id"]) == quote["id"]
    [entry] = await audit(owner_conn, world.a, "quote.draft_prepared")
    assert entry["metadata"]["draft_id"] == answer["draft_id"]
    timeline = await ok(await client.get(url(world.a, f"timeline/quote/{quote['id']}")))
    keys = [i["payload"]["message_key"] for i in timeline["items"] if i["kind"] == "child"]
    assert keys == ["kunder.child.quoteDraftPrepared"]

    # A removed Kontaktperson: no draft.
    async with in_context(owner_conn, org_id=world.a.id):
        await owner_conn.execute("update people set deleted_at = now() where id = %s", (contact,))
    response = await client.post(url(world.a, f"quotes/{quote['id']}/draft"), json={})
    assert (response.status_code, err(response)["code"]) == (422, "contact_deleted")


# --- "Förbered e-post" with a mailbox: only create_draft, never a send --------------------------


@dataclass
class DraftOnlyProvider:
    """A provider with the draft calls alone: there is no send method to call (R1)."""

    calls: list[str] = field(default_factory=list)
    drafts: list[DraftInput] = field(default_factory=list)
    id: str = "microsoft"

    async def create_draft(self, ctx: ProviderContext, draft: DraftInput) -> CreatedDraft:
        self.calls.append("create_draft")
        self.drafts.append(draft)
        return CreatedDraft(
            provider_message_id=f"AAMk-offert-{len(self.drafts)}",
            internet_message_id=f"<offert-{len(self.drafts)}@exempel.example>",
            conversation_id="konversation-offert",
        )

    async def find_draft(
        self, ctx: ProviderContext, correlation_id: str, folder_id: str | None = None
    ) -> CreatedDraft | None:
        self.calls.append("find_draft")
        return None

    async def get_draft_link(self, ctx: ProviderContext, draft: CreatedDraft) -> DraftLink:
        self.calls.append("get_draft_link")
        return DraftLink(
            url=f"https://outlook.office365.com/owa/?ItemID={draft.provider_message_id}",
            opens_in_edit_mode=True,
        )


@pytest.fixture
async def outlook_app(
    test_database: HarnessDatabase, monkeypatch: pytest.MonkeyPatch
) -> AsyncIterator[tuple[FastAPI, DraftOnlyProvider]]:
    monkeypatch.setenv("DATABASE_URL", test_database.app_url)
    monkeypatch.setenv("MICROSOFT_CLIENT_ID", "00000000-1111-2222-3333-444444444444")
    monkeypatch.setenv("MICROSOFT_CLIENT_SECRET", "fiktiv-klienthemlighet")
    monkeypatch.setenv("TOKEN_ENCRYPTION_KEYS", Fernet.generate_key().decode())
    get_settings.cache_clear()
    provider = DraftOnlyProvider()
    previous = registered_providers().get("microsoft")
    register_mail_provider("microsoft", lambda _settings: provider)  # type: ignore[arg-type,return-value]
    application = create_app()
    application.state.rate_limit_namespace = f"crm:test:{uuid.uuid4().hex}"
    try:
        async with application.router.lifespan_context(application):
            yield application, provider
    finally:
        if previous is not None:
            register_mail_provider("microsoft", previous)
        get_settings.cache_clear()


async def test_prepare_draft_only_creates_a_draft_in_the_mailbox(
    outlook_app: tuple[FastAPI, DraftOnlyProvider],
    app_conn: AppConnection,
    owner_conn: AppConnection,
    world: World,  # noqa: F811
) -> None:
    app, provider = outlook_app
    assert not hasattr(provider, "send") and not hasattr(provider, "send_mail")
    # The scopes the mailbox is connected with include no send-capable one (R1).
    assert not set(MICROSOFT_MAIL_SCOPES) & set(FORBIDDEN_MAIL_SCOPES)
    await _connect(
        app_conn,
        app.state.settings,
        world.a.member,
        world.a.id,
        expires_at=datetime.now(UTC) + timedelta(hours=1),
    )
    client = httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://test",
        headers={**CSRF_HEADER, "Origin": app.state.settings.app_base_url},
    )
    async with client:
        await sign_in(app_conn, client, world.a.member)
        current = await deal(client, world.a)
        contact = await person(owner_conn, world.a, "Åsa", "asa.outlook@example.com")
        quote = await new_quote(client, world.a, current["id"], contact_person_id=contact)
        answer = await ok(await client.post(url(world.a, f"quotes/{quote['id']}/draft")))
        assert answer["open_method"] == "outlook_web"
        assert answer["url"].startswith("https://outlook.office365.com/")
        after = (await ok(await client.get(url(world.a, f"quotes/{quote['id']}"))))["quote"]
    assert provider.calls == ["create_draft", "get_draft_link"]
    [draft] = provider.drafts
    assert [a.address for a in draft.to] == ["asa.outlook@example.com"]
    assert draft.subject == f"Offert {quote['quote_number']} \N{EN DASH} {quote['title']}"
    # Preparing a draft is not sending: the status stays.
    assert after["status"] == "draft"
