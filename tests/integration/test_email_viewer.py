"""Synced email on records (#80), asserted on the server's JSON: the share-level matrix for
the owner and another member, the most permissive of several sources, changing the level
(and its history), the org default for new links, which emails a company and a deal show,
the timeline, pagination, a soft-deleted contact, and isolation between organizations.
Fictional data only (R2)."""

import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
from fastapi import FastAPI

from crm.core.config import get_settings
from crm.mail.repo import links
from crm.main import create_app
from crm.security.csrf import CSRF_HEADER

from .conftest import AppConnection, HarnessDatabase
from .tenancy import add_member, create_org, create_user, in_context, sign_in

pytestmark = pytest.mark.integration

T0 = datetime(2026, 11, 2, 9, 0, tzinfo=UTC)


@pytest.fixture(autouse=True)
def app_database(test_database: HarnessDatabase, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATABASE_URL", test_database.app_url)
    get_settings.cache_clear()


@asynccontextmanager
async def signed_in(app_conn: AppConnection, user: uuid.UUID) -> AsyncIterator[httpx.AsyncClient]:
    application: FastAPI = create_app()
    async with application.router.lifespan_context(application):
        client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=application),
            base_url="http://test",
            headers={**CSRF_HEADER, "Origin": application.state.settings.app_base_url},
        )
        async with client:
            await sign_in(app_conn, client, user)
            yield client


async def _one(conn: AppConnection, query: str, params: tuple[Any, ...]) -> uuid.UUID:
    cur = await conn.execute(query.encode(), params)
    row = await cur.fetchone()
    assert row is not None
    found: uuid.UUID = row["id"]
    return found


class World:
    """Org A: Anna and Bo have mailboxes, Cilla has none. Exempel Grossisten AB has the
    contacts Bertil and Cecilia and a deal with Bertil. Org B has its own Bertil with the
    same address, and Anna's mailbox is linked there too."""

    def __init__(self, **values: Any) -> None:
        self.__dict__.update(values)


async def _mailbox(owner: AppConnection, user: uuid.UUID, address: str) -> uuid.UUID:
    # Locked for good: these mailboxes are never synced, and the sync tick takes only the
    # first 50 due mailboxes in the shared test database (test_mail_sync relies on it).
    async with in_context(owner, user_id=user):
        return await _one(
            owner,
            "insert into mail_accounts (user_id, provider, email_address, provider_account_id,"
            " sync_locked_until) values (%s, 'microsoft', %s, %s, now() + interval '100 years')"
            " returning id",
            (user, address, uuid.uuid4().hex),
        )


async def _link(
    owner: AppConnection, org: uuid.UUID, user: uuid.UUID, account: uuid.UUID, level: str
) -> uuid.UUID:
    async with in_context(owner, org_id=org, user_id=user):
        return await _one(
            owner,
            "insert into mail_account_org_links (organization_id, mail_account_id, user_id,"
            " share_level) values (%s, %s, %s, %s) returning id",
            (org, account, user, level),
        )


async def _person(
    owner: AppConnection, org: uuid.UUID, first: str, company: uuid.UUID | None
) -> uuid.UUID:
    async with in_context(owner, org_id=org):
        return await _one(
            owner,
            "insert into people (organization_id, first_name, last_name, company_id,"
            " outreach_status) values (%s, %s, 'Bok', %s, 'contacted') returning id",
            (org, first, company),
        )


@pytest.fixture
async def w(owner_conn: AppConnection) -> World:
    tag = uuid.uuid4().hex[:6]
    org_a = await create_org(owner_conn, "Epost A AB", f"ea-{tag}")
    org_b = await create_org(owner_conn, "Epost B AB", f"eb-{tag}")
    anna, bo, cilla = [await create_user(owner_conn) for _ in range(3)]
    for user in (anna, bo, cilla):
        await add_member(owner_conn, org_a, user)
    await add_member(owner_conn, org_b, anna)
    anna_box = await _mailbox(owner_conn, anna, f"anna.{tag}@example.com")
    bo_box = await _mailbox(owner_conn, bo, f"bo.{tag}@example.com")
    anna_link = await _link(owner_conn, org_a, anna, anna_box, "metadata")
    await _link(owner_conn, org_b, anna, anna_box, "full")
    await _link(owner_conn, org_a, bo, bo_box, "metadata")
    async with in_context(owner_conn, org_id=org_a):
        company = await _one(
            owner_conn,
            "insert into companies (organization_id, name, status)"
            " values (%s, 'Exempel Grossisten AB', 'lead') returning id",
            (org_a,),
        )
        other_company = await _one(
            owner_conn,
            "insert into companies (organization_id, name, status)"
            " values (%s, 'Annat Bolag AB', 'lead') returning id",
            (org_a,),
        )
    bertil = await _person(owner_conn, org_a, "Bertil", company)
    cecilia = await _person(owner_conn, org_a, "Cecilia", company)
    stranger = await _person(owner_conn, org_a, "Doris", other_company)
    bertil_b = await _person(owner_conn, org_b, "Bertil", None)
    async with in_context(owner_conn, org_id=org_a):
        pipeline = await _one(
            owner_conn,
            "insert into pipelines (organization_id, name, kind, currency, position)"
            " values (%s, 'Försäljning', 'sales', 'SEK', 99) returning id",
            (org_a,),
        )
        stage = await _one(
            owner_conn,
            "insert into pipeline_stages (organization_id, pipeline_id, key, name, category,"
            " position) values (%s, %s, 'ny', 'Ny', 'open', 0) returning id",
            (org_a, pipeline),
        )
        deal = await _one(
            owner_conn,
            "insert into deals (organization_id, name, pipeline_id, stage_id, currency,"
            " position, company_id, primary_contact_id)"
            " values (%s, 'Sponsring 2027', %s, %s, 'SEK', 'a0', %s, %s) returning id",
            (org_a, pipeline, stage, company, bertil),
        )
    return World(
        tag=tag,
        a=org_a,
        b=org_b,
        slug_a=f"ea-{tag}",
        slug_b=f"eb-{tag}",
        anna=anna,
        bo=bo,
        cilla=cilla,
        anna_box=anna_box,
        bo_box=bo_box,
        anna_link=anna_link,
        company=company,
        bertil=bertil,
        cecilia=cecilia,
        stranger=stranger,
        bertil_b=bertil_b,
        deal=deal,
        bertil_address=f"bertil.{tag}@exempel-grossisten.example",
    )


async def message(
    owner: AppConnection,
    w: World,
    *,
    contact: uuid.UUID,
    company: uuid.UUID | None = None,
    sources: tuple[tuple[uuid.UUID, uuid.UUID], ...] | None = None,
    at: datetime = T0,
    org: uuid.UUID | None = None,
    subject: str = "SV: Sponsring 2027",
    body: str = "Hej Anna, det låter bra.",
    conversation: str = "conv-1",
    direction: str = "inbound",
) -> uuid.UUID:
    """A stored message with Bertil (or `contact`) as the sender, found in the mailboxes
    `sources` ((user, mail_account) pairs; Anna's by default)."""
    org = org or w.a
    sources = sources or ((w.anna, w.anna_box),)
    async with in_context(owner, org_id=org):
        message_id = await _one(
            owner,
            "insert into email_messages (organization_id, dedupe_key, conversation_id,"
            " direction, subject, body_preview, body_text, from_address, from_name, sent_at,"
            " received_at) values (%s, %s, %s, %s, %s, %s, %s, %s, 'Bertil Bok', %s, %s)"
            " returning id",
            (
                org,
                f"<{uuid.uuid4().hex}@exempel.example>",
                conversation,
                direction,
                subject,
                body[:40],
                body,
                w.bertil_address,
                at,
                at,
            ),
        )
        await owner.execute(
            "insert into email_participants (organization_id, email_message_id, role, address,"
            " display_name, contact_id, company_id, matched_by)"
            " values (%s, %s, 'from', %s, 'Bertil Bok', %s, %s, 'contact')",
            (org, message_id, w.bertil_address, contact, company),
        )
        for user, account in sources:
            await owner.execute(
                "insert into email_message_sources (organization_id, email_message_id,"
                " mail_account_id, user_id, provider_message_id, folder_id, web_link)"
                " values (%s, %s, %s, %s, %s, 'inbox', %s)",
                (
                    org,
                    message_id,
                    account,
                    user,
                    uuid.uuid4().hex,
                    f"https://outlook.example/{user}",
                ),
            )
    return message_id


async def emails(
    client: httpx.AsyncClient, slug: str, entity: str, record: uuid.UUID, **params: str
) -> dict[str, Any]:
    response = await client.get(f"/api/o/{slug}/records/{entity}/{record}/emails", params=params)
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


async def set_level(owner: AppConnection, w: World, account: uuid.UUID, level: str) -> None:
    async with in_context(owner, org_id=w.a):
        await owner.execute(
            "update mail_account_org_links set share_level = %s"
            " where organization_id = %s and mail_account_id = %s",
            (level, w.a, account),
        )


# --- the matrix ----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("level", "subject", "preview", "marker"),
    [
        ("metadata", None, None, "subject_and_body"),
        ("subject", "SV: Sponsring 2027", None, "body"),
        ("full", "SV: Sponsring 2027", "Hej Anna, det låter bra.", None),
    ],
)
async def test_each_level_for_the_owner_and_another_member(
    owner_conn: AppConnection,
    app_conn: AppConnection,
    w: World,
    level: str,
    subject: str | None,
    preview: str | None,
    marker: str | None,
) -> None:
    await set_level(owner_conn, w, w.anna_box, level)
    message_id = await message(owner_conn, w, contact=w.bertil, company=w.company)

    async with signed_in(app_conn, w.anna) as client:
        (own,) = (await emails(client, w.slug_a, "person", w.bertil))["items"]
        full_own = (await client.get(f"/api/o/{w.slug_a}/emails/{message_id}")).json()["message"]
    assert (own["subject"], own["redacted"], own["access"]) == ("SV: Sponsring 2027", None, "owner")
    assert own["web_link"] == f"https://outlook.example/{w.anna}"
    assert full_own["body_text"] == "Hej Anna, det låter bra."

    async with signed_in(app_conn, w.cilla) as client:
        (seen,) = (await emails(client, w.slug_a, "person", w.bertil))["items"]
        one = (await client.get(f"/api/o/{w.slug_a}/emails/{message_id}")).json()["message"]
    assert (seen["subject"], seen["body_preview"], seen["redacted"]) == (subject, preview, marker)
    assert seen["web_link"] is None and one["web_link"] is None
    assert one["body_text"] == ("Hej Anna, det låter bra." if level == "full" else None)
    # Sender and date are always there; who holds the content is named for the placeholder.
    assert seen["from"]["address"] == w.bertil_address and seen["at"] == T0.isoformat()
    assert seen["shared_by_user_id"] == str(w.anna) and seen["event"] == "received"


async def test_with_two_sources_the_most_permissive_level_applies(
    owner_conn: AppConnection, app_conn: AppConnection, w: World
) -> None:
    await set_level(owner_conn, w, w.bo_box, "full")  # Anna's stays metadata
    await message(owner_conn, w, contact=w.bertil, sources=((w.anna, w.anna_box), (w.bo, w.bo_box)))
    async with signed_in(app_conn, w.cilla) as client:
        (seen,) = (await emails(client, w.slug_a, "person", w.bertil))["items"]
    assert (seen["subject"], seen["redacted"], seen["shared_by_user_id"]) == (
        "SV: Sponsring 2027",
        None,
        str(w.bo),
    )
    assert seen["web_link"] is None
    async with signed_in(app_conn, w.bo) as client:
        (bos,) = (await emails(client, w.slug_a, "person", w.bertil))["items"]
    assert bos["web_link"] == f"https://outlook.example/{w.bo}"  # his own source's link


async def test_changing_the_level_applies_at_once_and_is_recorded(
    owner_conn: AppConnection, app_conn: AppConnection, w: World
) -> None:
    await message(owner_conn, w, contact=w.bertil)
    async with signed_in(app_conn, w.cilla) as client:
        before = (await emails(client, w.slug_a, "person", w.bertil))["items"][0]
    async with signed_in(app_conn, w.anna) as client:
        response = await client.put(
            f"/api/o/{w.slug_a}/mail/visibility", json={"share_level": "full"}
        )
        assert response.status_code == 200 and response.json()["share_level"] == "full"
        refused = await client.put(
            f"/api/o/{w.slug_a}/mail/visibility", json={"share_level": "allt"}
        )
        assert refused.status_code == 422
    async with signed_in(app_conn, w.cilla) as client:
        after = (await emails(client, w.slug_a, "person", w.bertil))["items"][0]
        # Cilla has no mailbox here: nothing to change.
        none = await client.put(f"/api/o/{w.slug_a}/mail/visibility", json={"share_level": "full"})
    assert before["subject"] is None and after["subject"] == "SV: Sponsring 2027"
    assert none.status_code == 404
    async with in_context(owner_conn, org_id=w.a):
        cur = await owner_conn.execute(
            "select old_value, new_value, actor_user_id from record_events"
            " where entity_type = 'mail_account_link' and entity_id = %s and field = 'share_level'",
            (w.anna_link,),
        )
        assert await cur.fetchall() == [
            {"old_value": "metadata", "new_value": "full", "actor_user_id": w.anna}
        ]
    # B is untouched: the same mailbox keeps its own level there.
    async with in_context(owner_conn, org_id=w.b):
        cur = await owner_conn.execute(
            "select share_level from mail_account_org_links where organization_id = %s", (w.b,)
        )
        assert [r["share_level"] for r in await cur.fetchall()] == ["full"]


async def test_a_new_link_gets_the_organizations_default(
    owner_conn: AppConnection, app_conn: AppConnection, w: World
) -> None:
    newcomer = await create_user(owner_conn)
    await add_member(owner_conn, w.a, newcomer)
    box = await _mailbox(owner_conn, newcomer, f"ny.{w.tag}@example.com")
    async with in_context(owner_conn, org_id=w.a, user_id=newcomer):
        first = await links.create_link(owner_conn, w.a, newcomer, box)
    assert first["share_level"] == "subject"  # the built-in default
    async with in_context(owner_conn, org_id=w.a):
        await owner_conn.execute(
            "update organizations set settings = jsonb_set(coalesce(settings, '{}'), '{mail}',"
            " coalesce(settings -> 'mail', '{}') || '{\"default_email_share_level\": \"full\"}')"
            " where id = %s",
            (w.a,),
        )
        await owner_conn.execute(
            "update mail_account_org_links set deleted_at = now(), status = 'removed'"
            " where id = %s",
            (first["id"],),
        )
    async with in_context(owner_conn, org_id=w.a, user_id=newcomer):
        again = await links.create_link(owner_conn, w.a, newcomer, box)
    assert again["share_level"] == "full"


# --- which emails a record shows ------------------------------------------------------------


async def test_company_and_deal_show_their_contacts_emails_and_drafts(
    owner_conn: AppConnection, app_conn: AppConnection, w: World
) -> None:
    to_bertil = await message(owner_conn, w, contact=w.bertil, company=w.company)
    to_cecilia = await message(
        owner_conn, w, contact=w.cecilia, at=T0 + timedelta(hours=1), conversation="conv-2"
    )
    elsewhere = await message(
        owner_conn, w, contact=w.stranger, at=T0 + timedelta(hours=2), conversation="conv-3"
    )
    async with in_context(owner_conn, org_id=w.a):
        draft = await _one(
            owner_conn,
            "insert into email_drafts (id, organization_id, user_id, contact_id, company_id,"
            " deal_id, to_addresses, subject, body_text, open_method, status, created_at)"
            " values (gen_random_uuid(), %s, %s, %s, %s, %s, %s, 'Förslag', 'Hej', 'eml',"
            " 'created', %s) returning id",
            (w.a, w.anna, w.bertil, w.company, w.deal, [w.bertil_address], T0 - timedelta(days=1)),
        )
    async with signed_in(app_conn, w.cilla) as client:
        person = await emails(client, w.slug_a, "person", w.bertil)
        company = await emails(client, w.slug_a, "company", w.company)
        deal = await emails(client, w.slug_a, "deal", w.deal)
        drafts_only = await emails(client, w.slug_a, "company", w.company, filter="drafts")
        received = await emails(client, w.slug_a, "company", w.company, filter="received")
        sent = await emails(client, w.slug_a, "company", w.company, filter="sent")
        bad = await client.get(
            f"/api/o/{w.slug_a}/records/company/{w.company}/emails", params={"filter": "x"}
        )

    def ids(page: dict[str, Any]) -> list[str]:
        return [item["id"] for item in page["items"]]

    assert ids(person) == [str(to_bertil), str(draft)]
    assert ids(company) == [str(to_cecilia), str(to_bertil), str(draft)]
    assert ids(deal) == [str(to_cecilia), str(to_bertil), str(draft)]
    assert str(elsewhere) not in ids(company)
    assert ids(drafts_only) == [str(draft)] and drafts_only["items"][0]["status"] == "not_sent_yet"
    assert ids(received) == [str(to_cecilia), str(to_bertil)] and sent["items"] == []
    assert bad.status_code == 422
    assert person["mailbox_linked"] is False


async def test_the_timeline_interleaves_email_with_history_by_real_time(
    owner_conn: AppConnection, app_conn: AppConnection, w: World
) -> None:
    old = await message(owner_conn, w, contact=w.bertil, at=T0 - timedelta(days=400))
    new = await message(owner_conn, w, contact=w.bertil, at=datetime.now(UTC) + timedelta(days=1))
    async with signed_in(app_conn, w.anna) as client:
        response = await client.get(f"/api/o/{w.slug_a}/timeline/person/{w.bertil}")
    items = response.json()["items"]
    kinds = [(i["kind"], i["id"]) for i in items]
    # Newest first: the future message, then the creation of the contact, then the old one.
    assert kinds[0] == ("email", str(new)) and kinds[-1] == ("email", str(old))
    assert any(kind == "history" for kind, _ in kinds[1:-1])
    assert items[0]["payload"]["access"] == "owner"


async def test_two_hundred_messages_page_by_fifty_without_duplicates(
    owner_conn: AppConnection, app_conn: AppConnection, w: World
) -> None:
    for n in range(200):
        await message(
            owner_conn, w, contact=w.bertil, at=T0 + timedelta(minutes=n // 2), conversation=f"c{n}"
        )
    seen: list[str] = []
    cursor: str | None = None
    pages = 0
    async with signed_in(app_conn, w.cilla) as client:
        while True:
            page = await emails(
                client, w.slug_a, "person", w.bertil, **({"cursor": cursor} if cursor else {})
            )
            pages += 1
            assert len(page["items"]) <= 50
            seen += [item["id"] for item in page["items"]]
            cursor = page["next_cursor"]
            if cursor is None:
                break
    assert pages == 4 and len(seen) == 200 and len(set(seen)) == 200


async def test_html_in_a_body_comes_back_as_text(
    owner_conn: AppConnection, app_conn: AppConnection, w: World
) -> None:
    await set_level(owner_conn, w, w.anna_box, "full")
    payload = '<script>alert("x")</script><b>Hej</b>'
    message_id = await message(owner_conn, w, contact=w.bertil, body=payload)
    async with signed_in(app_conn, w.cilla) as client:
        one = (await client.get(f"/api/o/{w.slug_a}/emails/{message_id}")).json()["message"]
    assert one["body_text"] == payload


async def test_restoring_a_soft_deleted_contact_brings_the_emails_back(
    owner_conn: AppConnection, app_conn: AppConnection, w: World
) -> None:
    message_id = await message(owner_conn, w, contact=w.bertil)
    async with signed_in(app_conn, w.cilla) as client:
        before = await emails(client, w.slug_a, "person", w.bertil)
        async with in_context(owner_conn, org_id=w.a):
            await owner_conn.execute(
                "update people set deleted_at = now() where id = %s", (w.bertil,)
            )
        async with in_context(owner_conn, org_id=w.a):
            await owner_conn.execute(
                "update people set deleted_at = null where id = %s", (w.bertil,)
            )
        after = await emails(client, w.slug_a, "person", w.bertil)
    assert [i["id"] for i in after["items"]] == [str(message_id)]
    assert after["items"] == before["items"]


# --- isolation ----------------------------------------------------------------------------


async def test_another_organizations_record_or_message_is_never_shown(
    owner_conn: AppConnection, app_conn: AppConnection, w: World
) -> None:
    # The same address is Bertil in both organizations; B's message is fully shared there.
    in_b = await message(owner_conn, w, contact=w.bertil_b, org=w.b)
    in_a = await message(owner_conn, w, contact=w.bertil)
    async with signed_in(app_conn, w.anna) as client:
        a_page = await emails(client, w.slug_a, "person", w.bertil)
        b_page = await emails(client, w.slug_b, "person", w.bertil_b)
        foreign_record = await client.get(f"/api/o/{w.slug_a}/records/person/{w.bertil_b}/emails")
        foreign_message = await client.get(f"/api/o/{w.slug_a}/emails/{in_b}")
        unknown_type = await client.get(f"/api/o/{w.slug_a}/records/task/{w.bertil}/emails")
    assert [i["id"] for i in a_page["items"]] == [str(in_a)]
    assert [i["id"] for i in b_page["items"]] == [str(in_b)]
    assert foreign_record.status_code == 404
    assert foreign_message.status_code == 404
    assert unknown_type.status_code == 404
