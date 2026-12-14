"""The compose dialog's reads and the "Öppna utkast i" preference (#75) against Postgres:
what the dialog gets for a contact (addresses, Kopia candidates, open deals, the caller's
mailbox, other members' recent drafts), and a preference that is stored per organization
and member with field history."""

import uuid
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from typing import Any

import httpx
import pytest
from fastapi import FastAPI

from crm.core.config import get_settings
from crm.main import create_app
from crm.security.csrf import CSRF_HEADER

from .conftest import AppConnection, HarnessDatabase
from .tenancy import add_member, create_org, create_user, in_context, sign_in

pytestmark = pytest.mark.integration


@pytest.fixture
def make_app(test_database: HarnessDatabase, monkeypatch: pytest.MonkeyPatch) -> Callable[..., Any]:
    monkeypatch.setenv("DATABASE_URL", test_database.app_url)
    get_settings.cache_clear()

    @asynccontextmanager
    async def factory() -> AsyncIterator[FastAPI]:
        application = create_app()
        async with application.router.lifespan_context(application):
            yield application

    return factory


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


async def _one(conn: AppConnection, query: str, params: tuple[Any, ...]) -> Any:
    cur = await conn.execute(query.encode(), params)
    row = await cur.fetchone()
    assert row is not None
    return row["id"]


async def _person(
    owner: AppConnection,
    org: uuid.UUID,
    first: str,
    last: str,
    company: uuid.UUID | None,
    addresses: tuple[str, ...],
    **columns: Any,
) -> uuid.UUID:
    person = await _one(
        owner,
        "insert into people (organization_id, first_name, last_name, company_id,"
        " outreach_status, preferred_language, do_not_contact)"
        " values (%s, %s, %s, %s, 'not_contacted', %s, %s) returning id",
        (
            org,
            first,
            last,
            company,
            columns.get("language", "sv"),
            columns.get("do_not_contact", False),
        ),
    )
    for index, address in enumerate(addresses):
        await owner.execute(
            "insert into person_emails (organization_id, person_id, email, is_primary)"
            " values (%s, %s, %s, %s)",
            (org, person, address, index == 0),
        )
    return person


async def _side(owner: AppConnection, org: uuid.UUID, tag: str) -> dict[str, Any]:
    async with in_context(owner, org_id=org):
        company = await _one(
            owner,
            "insert into companies (organization_id, name, status)"
            " values (%s, 'Ängsbacka AB', 'lead') returning id",
            (org,),
        )
        asa = await _person(
            owner, org, "Åsa", "Öberg", company,
            (f"asa.{tag}@example.com", f"asa.privat.{tag}@example.com"), language="en",
        )  # fmt: skip
        bertil = await _person(owner, org, "Bertil", "Bok", company, (f"bertil.{tag}@example.com",))
        await _person(
            owner, org, "Cecilia", "Ceder", company, (f"cecilia.{tag}@example.com",),
            do_not_contact=True,
        )  # fmt: skip
        await _person(owner, org, "David", "Utan", company, ())
        loner = await _person(owner, org, "Ensam", "Varg", None, ())
        pipeline = await _one(
            owner,
            "insert into pipelines (organization_id, name, kind, currency, position)"
            " values (%s, 'Skriv', 'sales', 'SEK', 96) returning id",
            (org,),
        )
        stages = {}
        for position, category in enumerate(("open", "won")):
            stages[category] = await _one(
                owner,
                "insert into pipeline_stages (organization_id, pipeline_id, key, name, category,"
                " position) values (%s, %s, %s, %s, %s, %s) returning id",
                (org, pipeline, category, category, category, position),
            )
        deals = {}
        for name, stage, deal_company, contact in (
            ("Företagets öppna", "open", company, None),
            ("Kontaktens öppna", "open", None, asa),
            ("Vunnen", "won", company, asa),
        ):
            deals[name] = await _one(
                owner,
                "insert into deals (organization_id, name, pipeline_id, stage_id, currency,"
                " position, company_id, primary_contact_id)"
                " values (%s, %s, %s, %s, 'SEK', %s, %s, %s) returning id",
                (org, name, pipeline, stages[stage], name[:1].lower(), deal_company, contact),
            )
    return {"asa": asa, "bertil": bertil, "loner": loner, "deals": deals, "company": company}


@pytest.fixture
async def world(owner_conn: AppConnection) -> dict[str, Any]:
    tag = uuid.uuid4().hex[:8]
    slug_a, slug_b = f"sa-{tag}", f"sb-{tag}"
    org_a = await create_org(owner_conn, "Skriv A AB", slug_a)
    org_b = await create_org(owner_conn, "Skriv B AB", slug_b)
    anna, bo, both = [await create_user(owner_conn) for _ in range(3)]
    await add_member(owner_conn, org_a, anna)
    await add_member(owner_conn, org_a, bo)
    await add_member(owner_conn, org_a, both)
    await add_member(owner_conn, org_b, both)
    await owner_conn.execute("update users set display_name = 'Bo Ek' where id = %s", (bo,))
    return {
        "a": org_a,
        "b": org_b,
        "slug": slug_a,
        "slug_b": slug_b,
        "tag": tag,
        "anna": anna,
        "bo": bo,
        "both": both,
        "side_a": await _side(owner_conn, org_a, f"a.{tag}"),
        "side_b": await _side(owner_conn, org_b, f"b.{tag}"),
    }


async def _draft(
    owner: AppConnection,
    org: uuid.UUID,
    user: uuid.UUID,
    contact: uuid.UUID,
    status: str,
    age: str = "1 day",
) -> None:
    async with in_context(owner, org_id=org):
        await owner.execute(
            "insert into email_drafts (id, organization_id, user_id, contact_id, to_addresses,"
            " subject, body_text, open_method, status, created_at)"
            " values (gen_random_uuid(), %s, %s, %s, %s, 'Hej', 'Hej', 'eml', %s,"
            " now() - %s::interval)",
            (org, user, contact, ["nagon@example.com"], status, age),
        )


async def test_the_dialog_gets_addresses_colleagues_open_deals_and_the_mailbox_state(
    make_app: Callable[..., Any], world: dict[str, Any], app_conn: AppConnection
) -> None:
    side, tag = world["side_a"], world["tag"]
    async with signed_in(make_app, app_conn, world["anna"]) as client:
        response = await client.get(f"/api/o/{world['slug']}/mail/compose/{side['asa']}")
        with_deal = await client.get(
            f"/api/o/{world['slug']}/mail/compose/{side['asa']}",
            params={"deal_id": str(side["deals"]["Vunnen"])},
        )
        loner = await client.get(f"/api/o/{world['slug']}/mail/compose/{side['loner']}")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["contact"] == {
        "id": str(side["asa"]),
        "name": "Åsa Öberg",
        "preferred_language": "en",
        "do_not_contact": False,
        # The primary address first.
        "emails": [f"asa.a.{tag}@example.com", f"asa.privat.a.{tag}@example.com"],
        "company": {"id": str(side["company"]), "name": "Ängsbacka AB"},
    }
    # Kopia: colleagues with an address, never one marked "Kontakta inte".
    assert body["colleagues"] == [
        {"id": str(side["bertil"]), "name": "Bertil Bok", "email": f"bertil.a.{tag}@example.com"}
    ]
    assert {d["name"] for d in body["deals"]} == {"Företagets öppna", "Kontaktens öppna"}
    # The deal the dialog was opened from is offered even when it is closed.
    assert {d["name"] for d in with_deal.json()["deals"]} == {
        "Företagets öppna",
        "Kontaktens öppna",
        "Vunnen",
    }
    assert body["mailbox"] == {
        "state": "none",
        "email_address": None,
        "detects_sent": False,
        "provider": None,
        "gmail_detects_sent": False,
    }
    assert body["recent_drafts"] == [] and body["default_open_method"] == "outlook_web"
    # A contact without a company or an address: nothing to pick, and no error.
    assert loner.json()["contact"]["emails"] == [] and loner.json()["contact"]["company"] is None
    assert loner.json()["colleagues"] == [] and loner.json()["deals"] == []


async def test_the_mailbox_state_follows_the_link_and_the_account_status(
    make_app: Callable[..., Any],
    world: dict[str, Any],
    app_conn: AppConnection,
    owner_conn: AppConnection,
) -> None:
    address = f"anna.{world['tag']}@example.com"
    async with in_context(owner_conn, user_id=world["anna"]):
        account = await _one(
            owner_conn,
            "insert into mail_accounts (user_id, provider, email_address, provider_account_id)"
            " values (%s, 'microsoft', %s, %s) returning id",
            (world["anna"], address, uuid.uuid4().hex),
        )
    async with in_context(owner_conn, org_id=world["a"], user_id=world["anna"]):
        await owner_conn.execute(
            "insert into mail_account_org_links (organization_id, mail_account_id, user_id)"
            " values (%s, %s, %s)",
            (world["a"], account, world["anna"]),
        )
    url = f"/api/o/{world['slug']}/mail/compose/{world['side_a']['asa']}"
    params: dict[str, str] = {}
    async with signed_in(make_app, app_conn, world["anna"]) as client:
        linked = await client.get(url, params=params)
        # Linked but not synced here: the CRM cannot see the send, so the dialog asks.
        async with in_context(owner_conn, org_id=world["a"], user_id=world["anna"]):
            await owner_conn.execute(
                "update mail_account_org_links set sync_enabled = false"
                " where organization_id = %s and mail_account_id = %s",
                (world["a"], account),
            )
        unsynced = await client.get(url, params=params)
        async with in_context(owner_conn, user_id=world["anna"]):
            await owner_conn.execute(
                "update mail_accounts set status = 'needs_reauth' where id = %s", (account,)
            )
        expired = await client.get(url, params=params)
    # Another member never sees Anna's mailbox.
    async with signed_in(make_app, app_conn, world["bo"]) as client:
        other = await client.get(url, params=params)
    assert linked.json()["mailbox"] == {
        "state": "linked",
        "email_address": address,
        "detects_sent": True,
        "provider": "microsoft",
        "gmail_detects_sent": False,
    }
    assert unsynced.json()["mailbox"] == {
        "state": "linked",
        "email_address": address,
        "detects_sent": False,
        "provider": "microsoft",
        "gmail_detects_sent": False,
    }
    assert expired.json()["mailbox"] == {
        "state": "needs_reauth",
        "email_address": address,
        "detects_sent": False,
        "provider": "microsoft",
        "gmail_detects_sent": False,
    }
    assert other.json()["mailbox"] == {
        "state": "none",
        "email_address": None,
        "detects_sent": False,
        "provider": None,
        "gmail_detects_sent": False,
    }


async def test_recent_drafts_by_other_members_are_reported(
    make_app: Callable[..., Any],
    world: dict[str, Any],
    app_conn: AppConnection,
    owner_conn: AppConnection,
) -> None:
    asa = world["side_a"]["asa"]
    await _draft(owner_conn, world["a"], world["bo"], asa, "created", "2 days")
    await _draft(owner_conn, world["a"], world["bo"], asa, "sent", "8 days")  # too old
    await _draft(owner_conn, world["a"], world["bo"], asa, "failed")  # never existed
    await _draft(owner_conn, world["a"], world["anna"], asa, "created")  # the caller's own
    await _draft(owner_conn, world["a"], world["bo"], world["side_a"]["bertil"], "sent")
    async with signed_in(make_app, app_conn, world["anna"]) as client:
        response = await client.get(f"/api/o/{world['slug']}/mail/compose/{asa}")
    (recent,) = response.json()["recent_drafts"]
    assert recent["user_name"] == "Bo Ek" and recent["status"] == "created"
    assert set(recent) == {"id", "user_name", "status", "created_at"}


async def test_only_the_active_organizations_records_reach_the_dialog(
    make_app: Callable[..., Any],
    world: dict[str, Any],
    app_conn: AppConnection,
    owner_conn: AppConnection,
) -> None:
    a, b = world["side_a"], world["side_b"]
    await _draft(owner_conn, world["b"], world["both"], b["asa"], "created")
    url = f"/api/o/{world['slug']}/mail/compose"
    async with signed_in(make_app, app_conn, world["both"]) as client:
        foreign = await client.get(f"{url}/{b['asa']}")
        own = await client.get(f"{url}/{a['asa']}", params={"deal_id": str(b["deals"]["Vunnen"])})
    assert foreign.status_code == 404
    assert own.status_code == 200
    text = own.text
    for value in (b["asa"], b["bertil"], b["company"], *b["deals"].values()):
        assert str(value) not in text
    assert f"b.{world['tag']}@example.com" not in text


async def test_a_read_only_member_cannot_open_the_dialog(
    make_app: Callable[..., Any],
    world: dict[str, Any],
    app_conn: AppConnection,
    owner_conn: AppConnection,
) -> None:
    reader = await create_user(owner_conn)
    await add_member(owner_conn, world["a"], reader, role="read_only")
    async with signed_in(make_app, app_conn, reader) as client:
        response = await client.get(
            f"/api/o/{world['slug']}/mail/compose/{world['side_a']['asa']}",
        )
    assert response.status_code == 403


async def test_the_preference_is_stored_per_organization_and_member_with_history(
    make_app: Callable[..., Any],
    world: dict[str, Any],
    app_conn: AppConnection,
    owner_conn: AppConnection,
) -> None:
    url_a = f"/api/o/{world['slug']}/mail/preferences"
    url_b = f"/api/o/{world['slug_b']}/mail/preferences"
    async with signed_in(make_app, app_conn, world["both"]) as client:
        assert (await client.get(url_a)).json() == {"default_open_method": "outlook_web"}
        first = await client.put(url_a, json={"default_open_method": "eml"})
        again = await client.put(url_a, json={"default_open_method": "eml"})
        second = await client.put(url_a, json={"default_open_method": "mailto"})
        refused = await client.put(url_a, json={"default_open_method": "clipboard"})
        unknown = await client.put(
            url_a, json={"default_open_method": "eml", "user_id": str(world["anna"])}
        )
        assert first.status_code == again.status_code == second.status_code == 200
        assert refused.status_code == 422 and unknown.status_code == 422
        assert (await client.get(url_a)).json() == {"default_open_method": "mailto"}
        # The other organization keeps its own (default) value.
        assert (await client.get(url_b)).json() == {"default_open_method": "outlook_web"}
        compose = await client.get(
            f"/api/o/{world['slug']}/mail/compose/{world['side_a']['asa']}",
        )
        assert compose.json()["default_open_method"] == "mailto"
        await client.put(url_b, json={"default_open_method": "eml"})
    # Another member of A still has the default.
    async with signed_in(make_app, app_conn, world["anna"]) as client:
        assert (await client.get(url_a)).json() == {"default_open_method": "outlook_web"}

    async with in_context(owner_conn, org_id=world["a"]):
        cur = await owner_conn.execute(
            "select field, old_value, new_value, actor_user_id from record_events"
            " where entity_type = 'membership_mail_preference' and action = 'updated'"
            " order by occurred_at, id"
        )
        changes = await cur.fetchall()
    # One change (eml -> mailto): saving the same value again wrote nothing.
    assert changes == [
        {
            "field": "default_open_method",
            "old_value": "eml",
            "new_value": "mailto",
            "actor_user_id": world["both"],
        }
    ]
    # Raw SQL as the application role: organization A sees only its own row.
    async with in_context(app_conn, org_id=world["a"], user_id=world["both"]):
        cur = await app_conn.execute(
            "select organization_id, default_open_method from membership_mail_preferences"
        )
        assert await cur.fetchall() == [
            {"organization_id": world["a"], "default_open_method": "mailto"}
        ]
