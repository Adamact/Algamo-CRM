"""Addresses that are never synced, and purging what was stored (#78), against Postgres:
address and @domain exclusions (subdomains, IDN) stop ingestion; personal purges take only
that user's sources; org-wide purges take the messages; the dry run predicts the purge;
own addresses and non-admin org-wide exclusions are refused; isolation; history; a large
purge runs in batches. All addresses are fictional (example.com / .example / .test)."""

import logging
import uuid
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import replace
from datetime import UTC, datetime
from typing import Any

import httpx
import pytest
from fastapi import FastAPI

from crm.core.config import get_settings
from crm.core.db import Database
from crm.mail.exclusions import normalize_pattern
from crm.mail.ingest.ingestor import MailMessageIngestor
from crm.mail.ingest.normalize import normalize_address
from crm.mail.provider import Address, MailboxProfile, ProviderMessage
from crm.mail.purge import run_purge
from crm.mail.repo import accounts, links
from crm.mail.scopes import MICROSOFT_MAIL_SCOPES
from crm.mail.sync.ingest_port import SyncAccount, SyncLink
from crm.main import create_app
from crm.security.csrf import CSRF_HEADER

from .conftest import AppConnection, HarnessDatabase
from .tenancy import add_member, create_org, create_user, in_context, sign_in

pytestmark = pytest.mark.integration

REVISOR = "rut@exempel-revisor.test"


@pytest.fixture
async def db(test_database: HarnessDatabase) -> AsyncIterator[Database]:
    database = Database(test_database.app_url, max_size=4)
    await database.open()
    try:
        yield database
    finally:
        await database.close()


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


async def _mailbox(
    conn: AppConnection, user: uuid.UUID, address: str, orgs: list[uuid.UUID]
) -> tuple[SyncAccount, list[SyncLink]]:
    async with in_context(conn, user_id=user):
        account = await accounts.connect_account(
            conn,
            user,
            "microsoft",
            MailboxProfile(provider_account_id=uuid.uuid4().hex, email_address=address),
            MICROSOFT_MAIL_SCOPES,
        )
    found = []
    for org in orgs:
        async with in_context(conn, org_id=org, user_id=user):
            link = await links.create_link(conn, org, user, account["id"])
        found.append(SyncLink(link["id"], org, "done", 90))
    return SyncAccount(account["id"], user), found


async def _contact(owner: AppConnection, org: uuid.UUID, email: str) -> uuid.UUID:
    async with in_context(owner, org_id=org):
        cur = await owner.execute(
            "insert into people (organization_id, first_name, last_name, outreach_status)"
            " values (%s, 'Rut', 'Revisor', 'not_contacted') returning id",
            (org,),
        )
        person = (await cur.fetchone())["id"]
        await owner.execute(
            "insert into person_emails (organization_id, person_id, email, is_primary)"
            " values (%s, %s, %s, true)",
            (org, person, email),
        )
    return person


def msg(n: str, sender: str, to: list[str]) -> ProviderMessage:
    return ProviderMessage(
        provider_message_id=f"pm-{n}",
        internet_message_id=f"<{n}@exempel.example>",
        conversation_id=f"conv-{n}",
        is_draft=False,
        folder_id="inbox",
        subject=f"Ämne {n}",
        body_preview="",
        from_=Address(sender),
        to=tuple(Address(a) for a in to),
        received_at=datetime(2026, 11, 30, 10, tzinfo=UTC),
    )


async def _ingest(
    db: Database, account: SyncAccount, sync_links: list[SyncLink], messages: list[ProviderMessage]
) -> None:
    by_id = {m.provider_message_id: m for m in messages}

    async def full(provider_id: str) -> ProviderMessage:
        return replace(by_id[provider_id], body_text="Hej")

    await MailMessageIngestor(db).ingest(account, sync_links, messages, full)


async def _count(conn: AppConnection, org: uuid.UUID, table: str) -> int:
    async with in_context(conn, org_id=org):
        cur = await conn.execute(
            f"select count(*) as n from {table} where organization_id = %s",  # noqa: S608
            (org,),
        )
        return (await cur.fetchone())["n"]


async def _exclusion(
    conn: AppConnection, org: uuid.UUID, pattern: str, user: uuid.UUID | None = None
) -> uuid.UUID:
    async with in_context(conn, org_id=org):
        cur = await conn.execute(
            "insert into email_exclusions (organization_id, user_id, pattern)"
            " values (%s, %s, %s) returning id",
            (org, user, pattern),
        )
        return (await cur.fetchone())["id"]


@pytest.fixture
async def world(owner_conn: AppConnection, app_conn: AppConnection) -> dict[str, Any]:
    tag = uuid.uuid4().hex[:6]
    org_a = await create_org(owner_conn, "Undantag A AB", f"ua-{tag}")
    org_b = await create_org(owner_conn, "Undantag B AB", f"ub-{tag}")
    anna, bo = await create_user(owner_conn), await create_user(owner_conn)
    for org in (org_a, org_b):
        await add_member(owner_conn, org, anna, role="admin")
    await add_member(owner_conn, org_a, bo)
    anna_address, bo_address = f"anna.{tag}@example.com", f"bo.{tag}@example.com"
    await owner_conn.execute("update users set email = %s where id = %s", (anna_address, anna))
    anna_box, anna_links = await _mailbox(app_conn, anna, anna_address, [org_a, org_b])
    bo_box, bo_links = await _mailbox(app_conn, bo, bo_address, [org_a])
    return {
        "a": org_a,
        "b": org_b,
        "slug_a": f"ua-{tag}",
        "slug_b": f"ub-{tag}",
        "anna": anna,
        "bo": bo,
        "anna_address": anna_address,
        "bo_address": bo_address,
        "anna_box": anna_box,
        "anna_links": anna_links,
        "bo_box": bo_box,
        "bo_links": bo_links,
    }


@pytest.mark.parametrize(
    ("raw_pattern", "sender"),
    [
        (REVISOR, "Rut@Exempel-Revisor.test"),
        ("@exempel-revisor.test", REVISOR),
        ("@exempel-revisor.test", "lager@nord.exempel-revisor.test"),
        ("@Revisorkontoret-Ä.test", "rut@revisorkontoret-ä.test"),
    ],
)
async def test_address_and_domain_exclusions_stop_ingestion(
    db: Database,
    world: dict[str, Any],
    app_conn: AppConnection,
    owner_conn: AppConnection,
    raw_pattern: str,
    sender: str,
) -> None:
    address = normalize_address(sender)
    assert address is not None
    # The same contact in both orgs; only A excludes it. B proves it would be stored.
    await _contact(owner_conn, world["a"], address)
    await _contact(owner_conn, world["b"], address)
    await _exclusion(app_conn, world["a"], normalize_pattern(raw_pattern))
    page = [msg("e1", sender, [world["anna_address"]])]
    await _ingest(db, world["anna_box"], world["anna_links"], page)
    assert await _count(app_conn, world["a"], "email_messages") == 0
    assert await _count(app_conn, world["b"], "email_messages") == 1


async def test_a_personal_exclusion_purges_only_that_users_sources(
    db: Database, world: dict[str, Any], app_conn: AppConnection, owner_conn: AppConnection
) -> None:
    await _contact(owner_conn, world["a"], REVISOR)
    shared = msg("s1", REVISOR, [world["anna_address"], world["bo_address"]])
    only_anna = msg("s2", REVISOR, [world["anna_address"]])
    await _ingest(db, world["anna_box"], world["anna_links"], [shared, only_anna])
    await _ingest(
        db, world["bo_box"], world["bo_links"], [replace(shared, provider_message_id="bo-s1")]
    )
    assert await _count(app_conn, world["a"], "email_message_sources") == 3

    exclusion = await _exclusion(app_conn, world["a"], REVISOR, world["anna"])
    handled = await run_purge(db, world["a"], exclusion)
    assert handled == 2
    async with in_context(app_conn, org_id=world["a"]):
        cur = await app_conn.execute(
            "select m.dedupe_key, s.user_id from email_messages m join email_message_sources s"
            " on s.email_message_id = m.id where m.organization_id = %s",
            (world["a"],),
        )
        remaining = [(r["dedupe_key"], r["user_id"]) for r in await cur.fetchall()]
    assert remaining == [("<s1@exempel.example>", world["bo"])]
    # The same mailbox's copy in org B is untouched (org A's exclusion only).
    assert await _count(app_conn, world["b"], "email_messages") == 0  # B had no contact


async def test_an_org_wide_purge_matches_the_dry_run_and_audits_once(
    make_app: Callable[..., Any],
    db: Database,
    world: dict[str, Any],
    app_conn: AppConnection,
    owner_conn: AppConnection,
) -> None:
    await _contact(owner_conn, world["a"], REVISOR)
    await _contact(owner_conn, world["b"], REVISOR)
    page = [msg(f"o{n}", REVISOR, [world["anna_address"]]) for n in range(3)]
    await _ingest(db, world["anna_box"], world["anna_links"], page)
    async with signed_in(make_app, app_conn, world["anna"]) as client:
        base = f"/api/o/{world['slug_a']}/mail/exclusions"
        dry = await client.post(
            f"{base}/dry-run", json={"pattern": "@Exempel-Revisor.test", "scope": "org"}
        )
        created = await client.post(
            base, json={"pattern": "@Exempel-Revisor.test", "scope": "org", "reason": "Revisorn"}
        )
    assert dry.json() == {"count": 3}
    assert created.status_code == 201, created.text
    exclusion = created.json()["exclusion"]
    assert exclusion["pattern"] == "@exempel-revisor.test" and exclusion["scope"] == "org"

    assert await run_purge(db, world["a"], uuid.UUID(exclusion["id"])) == 3
    for table in ("email_messages", "email_message_sources", "email_participants"):
        assert await _count(app_conn, world["a"], table) == 0
    assert await _count(app_conn, world["b"], "email_messages") == 3  # org B untouched
    async with in_context(app_conn, org_id=world["a"]):
        cur = await app_conn.execute(
            "select actor_user_id, metadata from audit_log where organization_id = %s"
            " and action = 'email_message.purged'",
            (world["a"],),
        )
        [entry] = await cur.fetchall()
        cur = await app_conn.execute(
            "select purge_status, purged_count from email_exclusions where id = %s",
            (exclusion["id"],),
        )
        progress = await cur.fetchone()
    assert entry["actor_user_id"] == world["anna"]
    assert entry["metadata"] == {"pattern": "@exempel-revisor.test", "scope": "org", "count": 3}
    assert (progress["purge_status"], progress["purged_count"]) == ("done", 3)


async def test_own_addresses_and_non_admin_org_exclusions_are_refused(
    make_app: Callable[..., Any], world: dict[str, Any], app_conn: AppConnection
) -> None:
    async with signed_in(make_app, app_conn, world["anna"]) as client:
        base = f"/api/o/{world['slug_a']}/mail/exclusions"
        own = await client.post(base, json={"pattern": world["anna_address"]})
        own_domain = await client.post(base, json={"pattern": "@example.com"})
        bad = await client.post(base, json={"pattern": "inte en adress"})
        org_wide = await client.post(base, json={"pattern": REVISOR, "scope": "org"})
    assert own.status_code == 422 and own.json()["error"]["code"] == "own_address"
    assert own_domain.status_code == 422
    assert bad.status_code == 422 and bad.json()["error"]["code"] == "invalid_exclusion_pattern"
    async with signed_in(make_app, app_conn, world["bo"]) as client:
        base = f"/api/o/{world['slug_a']}/mail/exclusions"
        create = await client.post(base, json={"pattern": "@exempel-annan.test", "scope": "org"})
        remove = await client.delete(f"{base}/{org_wide.json()['exclusion']['id']}")
        listed = (await client.get(base)).json()["exclusions"]
    assert create.status_code == 403 and remove.status_code == 403
    assert [e["pattern"] for e in listed] == [REVISOR]  # the org-wide list is visible


async def test_isolation_and_history(
    make_app: Callable[..., Any],
    db: Database,
    world: dict[str, Any],
    app_conn: AppConnection,
    owner_conn: AppConnection,
) -> None:
    await _contact(owner_conn, world["a"], REVISOR)
    await _contact(owner_conn, world["b"], REVISOR)
    b_exclusion = await _exclusion(app_conn, world["b"], REVISOR)
    # B's exclusion does not stop A, though the mailbox feeds both.
    await _ingest(
        db, world["anna_box"], world["anna_links"], [msg("i1", REVISOR, [world["anna_address"]])]
    )
    assert await _count(app_conn, world["a"], "email_messages") == 1
    assert await _count(app_conn, world["b"], "email_messages") == 0

    async with signed_in(make_app, app_conn, world["anna"]) as client:
        base = f"/api/o/{world['slug_a']}/mail/exclusions"
        foreign = await client.delete(f"{base}/{b_exclusion}")
        created = await client.post(base, json={"pattern": "@exempel-familj.test"})
        removed = await client.delete(f"{base}/{created.json()['exclusion']['id']}")
    assert foreign.status_code == 404
    assert removed.status_code == 204
    exclusion_id = created.json()["exclusion"]["id"]
    async with in_context(app_conn, org_id=world["a"]):
        cur = await app_conn.execute(
            "select action from record_events where entity_id = %s order by occurred_at",
            (exclusion_id,),
        )
        actions = [r["action"] for r in await cur.fetchall()]
        cur = await app_conn.execute("select organization_id from email_exclusions")
        orgs = {r["organization_id"] for r in await cur.fetchall()}
        cur = await app_conn.execute(
            "select 1 from audit_log where organization_id = %s"
            " and action = 'email_exclusion.removed'",
            (world["a"],),
        )
        assert await cur.fetchone() is not None
    assert actions[0] == "created" and "deleted" in actions
    assert orgs <= {world["a"]}


async def test_a_large_purge_runs_in_batches(
    db: Database,
    world: dict[str, Any],
    app_conn: AppConnection,
    caplog: pytest.LogCaptureFixture,
) -> None:
    org = world["a"]
    async with in_context(app_conn, org_id=org):
        await app_conn.execute(
            "insert into email_messages (organization_id, dedupe_key, direction)"
            " select %s, 'bulk-' || n, 'inbound' from generate_series(1, 1200) n",
            (org,),
        )
        await app_conn.execute(
            "insert into email_participants (organization_id, email_message_id, role, address)"
            " select organization_id, id, 'from', %s from email_messages"
            " where organization_id = %s and dedupe_key like 'bulk-%%'",
            (REVISOR, org),
        )
        await app_conn.execute(
            "insert into email_message_sources (organization_id, email_message_id,"
            " mail_account_id, user_id, provider_message_id, folder_id)"
            " select organization_id, id, %s, %s, dedupe_key, 'inbox' from email_messages"
            " where organization_id = %s and dedupe_key like 'bulk-%%'",
            (world["anna_box"].mail_account_id, world["anna"], org),
        )
    exclusion = await _exclusion(app_conn, org, "@exempel-revisor.test")
    with caplog.at_level(logging.INFO, logger="crm.mail.purge"):
        assert await run_purge(db, org, exclusion, batch_size=500) == 1200
    progress = [r.__dict__["total"] for r in caplog.records if r.getMessage() == "mail purge batch"]
    assert progress == [500, 1000, 1200]
    assert await _count(app_conn, org, "email_messages") == 0


async def test_an_erased_persons_mail_is_never_stored_again(
    db: Database, world: dict[str, Any], app_conn: AppConnection, owner_conn: AppConnection
) -> None:
    """The GDPR suppression list (#116) stops ingestion like an exclusion, per organization
    (security review 2026-12-06, finding 7)."""
    from crm.gdpr.email_hash import email_hash

    await _contact(owner_conn, world["a"], REVISOR)
    await _contact(owner_conn, world["b"], REVISOR)
    async with in_context(owner_conn, org_id=world["a"]):
        await owner_conn.execute(
            "insert into gdpr_suppressions (organization_id, email_hash, reason)"
            " values (%s, %s, 'subject_request')",
            (world["a"], email_hash(get_settings(), world["a"], REVISOR)),
        )
    page = [msg("g1", REVISOR, [world["anna_address"]])]
    await _ingest(db, world["anna_box"], world["anna_links"], page)
    assert await _count(app_conn, world["a"], "email_messages") == 0
    assert await _count(app_conn, world["b"], "email_messages") == 1
