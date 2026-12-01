"""Re-matching stored email and backfilling history for contact addresses (#79), against
Postgres: Kunder services emit events that queue jobs (never Graph inline); the jobs
re-link participants in the same organization only, as the mail sync; soft-deleted
contacts keep their links; company domains re-link (free mail ignored); the address
backfill searches each member mailbox with the fake provider and stores for that org
only, within the limits; the endpoints 404 for other organizations' contacts."""

import uuid
from collections.abc import AsyncIterator
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
from cryptography.fernet import Fernet

from crm.core.config import Settings, get_settings
from crm.core.db import Database
from crm.kunder.templates import seed_kunder_defaults
from crm.mail import address_backfill
from crm.mail import events as mail_events
from crm.mail.fake_provider import FakeMailProvider
from crm.mail.ingest.ingestor import MailMessageIngestor
from crm.mail.provider import Address, MailboxProfile, ProviderMessage, ProviderTokenSet
from crm.mail.repo import accounts, credentials, links
from crm.mail.scopes import MICROSOFT_MAIL_SCOPES
from crm.mail.sync.ingest_port import SyncAccount, SyncLink
from crm.main import create_app
from crm.security.csrf import CSRF_HEADER
from crm.security.keyring import keyring_from_settings
from crm.tenant.tx import system_tx
from crm.worker.jobs.mail_rematch import (
    mail_backfill_contact,
    mail_rematch_company,
    mail_rematch_contact,
)

from .conftest import AppConnection, HarnessDatabase
from .tenancy import add_member, create_org, create_user, in_context, sign_in

pytestmark = pytest.mark.integration

BERTIL = "bertil.bok@exempel-grossisten.example"
EXTRA = "bertil.privat@exempel.test"


@pytest.fixture
def settings(test_database: HarnessDatabase, monkeypatch: pytest.MonkeyPatch) -> Settings:
    monkeypatch.setenv("DATABASE_URL", test_database.app_url)
    monkeypatch.setenv("TOKEN_ENCRYPTION_KEYS", Fernet.generate_key().decode())
    get_settings.cache_clear()
    return get_settings()


@pytest.fixture
async def db(test_database: HarnessDatabase) -> AsyncIterator[Database]:
    database = Database(test_database.app_url, max_size=4)
    await database.open()
    try:
        yield database
    finally:
        await database.close()


class FakeQueue:
    def __init__(self) -> None:
        self.jobs: list[dict[str, Any]] = []

    async def enqueue(self, job_name: str, **kwargs: Any) -> str:
        self.jobs.append({"job": job_name, **kwargs})
        return kwargs.get("_job_id", job_name)


class FakeRedis:
    """The few Redis calls the backfill makes, plus arq's enqueue_job."""

    def __init__(self) -> None:
        self.values: dict[str, Any] = {}
        self.jobs: list[dict[str, Any]] = []

    async def set(self, key: str, value: Any, ex: int | None = None, nx: bool = False) -> bool:
        if nx and key in self.values:
            return False
        self.values[key] = value
        return True

    async def get(self, key: str) -> Any:
        return self.values.get(key)

    async def incr(self, key: str) -> int:
        self.values[key] = int(self.values.get(key, 0)) + 1
        return int(self.values[key])

    async def expire(self, key: str, seconds: int) -> bool:
        return True

    async def enqueue_job(self, name: str, **kwargs: Any) -> None:
        self.jobs.append({"job": name, **kwargs})


async def _mailbox(
    conn: AppConnection, settings: Settings, user: uuid.UUID, address: str, orgs: list[uuid.UUID]
) -> tuple[SyncAccount, list[SyncLink]]:
    async with in_context(conn, user_id=user):
        account = await accounts.connect_account(
            conn,
            user,
            "microsoft",
            MailboxProfile(provider_account_id=uuid.uuid4().hex, email_address=address),
            MICROSOFT_MAIL_SCOPES,
        )
        await credentials.store_tokens(
            conn,
            keyring_from_settings(settings),
            user,
            account["id"],
            ProviderTokenSet(
                access_token="fiktiv-access",  # noqa: S106 - fictional
                refresh_token="fiktiv-refresh",  # noqa: S106 - fictional
                expires_at=datetime.now(UTC) + timedelta(hours=1),
                granted_scopes=MICROSOFT_MAIL_SCOPES,
            ),
        )
    found = []
    for org in orgs:
        async with in_context(conn, org_id=org, user_id=user):
            link = await links.create_link(conn, org, user, account["id"])
        found.append(SyncLink(link["id"], org, "done", 90))
    return SyncAccount(account["id"], user), found


async def _person(owner: AppConnection, org: uuid.UUID, emails: list[str]) -> uuid.UUID:
    async with in_context(owner, org_id=org):
        cur = await owner.execute(
            "insert into people (organization_id, first_name, last_name, outreach_status)"
            " values (%s, 'Bertil', 'Bok', 'not_contacted') returning id",
            (org,),
        )
        person = (await cur.fetchone())["id"]
        for index, email in enumerate(emails):
            await owner.execute(
                "insert into person_emails (organization_id, person_id, email, is_primary)"
                " values (%s, %s, %s, %s)",
                (org, person, email, index == 0),
            )
    return person


def msg(n: str, sender: str, to: list[str], when: datetime | None = None) -> ProviderMessage:
    when = when or datetime.now(UTC) - timedelta(days=3)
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
        received_at=when,
        sent_at=when,
    )


async def _ingest(db: Database, account: SyncAccount, sync_links: list[SyncLink], messages) -> None:
    by_id = {m.provider_message_id: m for m in messages}

    async def full(provider_id: str) -> ProviderMessage:
        return replace(by_id[provider_id], body_text="Hej")

    await MailMessageIngestor(db).ingest(account, sync_links, messages, full)


async def _participants(conn: AppConnection, org: uuid.UUID, address: str) -> list[dict[str, Any]]:
    async with in_context(conn, org_id=org):
        cur = await conn.execute(
            "select id, contact_id, company_id, matched_by from email_participants"
            " where organization_id = %s and address = %s",
            (org, address),
        )
        return await cur.fetchall()


def _ctx(db: Database, settings: Settings, redis: FakeRedis | None = None) -> dict[str, Any]:
    return {"db": db, "settings": settings, "redis": redis or FakeRedis()}


@pytest.fixture
async def world(
    owner_conn: AppConnection, app_conn: AppConnection, settings: Settings
) -> dict[str, Any]:
    tag = uuid.uuid4().hex[:6]
    org_a = await create_org(owner_conn, "Rematch A AB", f"ra-{tag}")
    org_b = await create_org(owner_conn, "Rematch B AB", f"rb-{tag}")
    anna = await create_user(owner_conn)
    for org in (org_a, org_b):
        await add_member(owner_conn, org, anna)
    address = f"anna.{tag}@example.com"
    box, box_links = await _mailbox(app_conn, settings, anna, address, [org_a, org_b])
    return {
        "a": org_a,
        "b": org_b,
        "slug_a": f"ra-{tag}",
        "anna": anna,
        "anna_address": address,
        "box": box,
        "links": box_links,
    }


async def test_a_new_address_links_existing_participants_in_the_same_org_only(
    db: Database,
    settings: Settings,
    world: dict[str, Any],
    app_conn: AppConnection,
    owner_conn: AppConnection,
) -> None:
    person_a = await _person(owner_conn, world["a"], [BERTIL])
    await _person(owner_conn, world["b"], [BERTIL])
    # Both orgs store a message that also has EXTRA on it, unlinked so far.
    await _ingest(
        db, world["box"], world["links"], [msg("m1", BERTIL, [world["anna_address"], EXTRA])]
    )
    assert [p["contact_id"] for p in await _participants(app_conn, world["a"], EXTRA)] == [None]

    async with in_context(owner_conn, org_id=world["a"]):
        await owner_conn.execute(
            "insert into person_emails (organization_id, person_id, email) values (%s, %s, %s)",
            (world["a"], person_a, EXTRA),
        )
    result = await mail_rematch_contact(
        _ctx(db, settings), org_id=str(world["a"]), person_id=str(person_a)
    )
    assert result["linked"] == 1
    [linked] = await _participants(app_conn, world["a"], EXTRA)
    assert (linked["contact_id"], linked["matched_by"]) == (person_a, "contact")
    assert [p["contact_id"] for p in await _participants(app_conn, world["b"], EXTRA)] == [None]

    # History: the link change is the mail sync's.
    async with in_context(app_conn, org_id=world["a"]):
        cur = await app_conn.execute(
            "select actor_type, source, new_value from record_events where entity_id = %s"
            " and field = 'contact_id'",
            (linked["id"],),
        )
        [event] = await cur.fetchall()
    assert (event["actor_type"], event["source"], event["new_value"]) == (
        "system",
        "email-sync",
        str(person_a),
    )

    # Removing the address unlinks it again.
    async with in_context(owner_conn, org_id=world["a"]):
        await owner_conn.execute(
            "update person_emails set deleted_at = now() where person_id = %s and email = %s",
            (person_a, EXTRA),
        )
    result = await mail_rematch_contact(
        _ctx(db, settings), org_id=str(world["a"]), person_id=str(person_a)
    )
    assert result["unlinked"] == 1
    assert [p["contact_id"] for p in await _participants(app_conn, world["a"], EXTRA)] == [None]


async def test_a_soft_deleted_contact_keeps_its_links_through_a_restore(
    db: Database,
    settings: Settings,
    world: dict[str, Any],
    app_conn: AppConnection,
    owner_conn: AppConnection,
) -> None:
    person = await _person(owner_conn, world["a"], [BERTIL])
    await _ingest(db, world["box"], world["links"], [msg("d1", BERTIL, [world["anna_address"]])])
    async with in_context(owner_conn, org_id=world["a"]):
        await owner_conn.execute("update people set deleted_at = now() where id = %s", (person,))
    await mail_rematch_contact(_ctx(db, settings), org_id=str(world["a"]), person_id=str(person))
    assert [p["contact_id"] for p in await _participants(app_conn, world["a"], BERTIL)] == [person]
    async with in_context(owner_conn, org_id=world["a"]):
        await owner_conn.execute("update people set deleted_at = null where id = %s", (person,))
    await mail_rematch_contact(_ctx(db, settings), org_id=str(world["a"]), person_id=str(person))
    assert [p["contact_id"] for p in await _participants(app_conn, world["a"], BERTIL)] == [person]


async def test_a_company_domain_relinks_participants_and_ignores_free_mail(
    db: Database,
    settings: Settings,
    world: dict[str, Any],
    app_conn: AppConnection,
    owner_conn: AppConnection,
) -> None:
    await _person(owner_conn, world["a"], [BERTIL])
    lager = "lager@nord.exempel-bryggeri.test"
    await _ingest(
        db, world["box"], world["links"], [msg("c1", BERTIL, [world["anna_address"], lager])]
    )
    async with in_context(owner_conn, org_id=world["a"]):
        cur = await owner_conn.execute(
            "insert into companies (organization_id, name, status, domain)"
            " values (%s, 'Exempel Bryggeri AB', 'lead', 'exempel-bryggeri.test') returning id",
            (world["a"],),
        )
        company = (await cur.fetchone())["id"]
    result = await mail_rematch_company(
        _ctx(db, settings), org_id=str(world["a"]), company_id=str(company)
    )
    assert result["linked"] == 1
    [p] = await _participants(app_conn, world["a"], lager)
    assert (p["company_id"], p["matched_by"]) == (company, "company_domain")

    # The domain changes to a free-mail domain: the link goes, nothing new is linked.
    async with in_context(owner_conn, org_id=world["a"]):
        await owner_conn.execute(
            "update companies set domain = 'gmail.com' where id = %s", (company,)
        )
    result = await mail_rematch_company(
        _ctx(db, settings), org_id=str(world["a"]), company_id=str(company)
    )
    assert result == {"linked": 0, "unlinked": 1}
    assert [p["company_id"] for p in await _participants(app_conn, world["a"], lager)] == [None]


async def test_services_queue_jobs_and_never_call_graph_inline(
    db: Database,
    settings: Settings,
    world: dict[str, Any],
    app_conn: AppConnection,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async with system_tx(db, world["a"]) as conn:
        await seed_kunder_defaults(conn, world["a"], "sales_b2b")
    queue = FakeQueue()
    monkeypatch.setattr(mail_events, "default_queue", lambda: queue)
    application = create_app()
    async with application.router.lifespan_context(application):
        client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=application),
            base_url="http://test",
            headers={**CSRF_HEADER, "Origin": application.state.settings.app_base_url},
        )
        async with client:
            await sign_in(app_conn, client, world["anna"])
            base = f"/api/o/{world['slug_a']}"
            created = await client.post(
                f"{base}/people", json={"first_name": "Bertil", "emails": [{"email": BERTIL}]}
            )
            assert created.status_code == 201, created.text
            person = created.json()["person"]["id"]
            added = await client.post(f"{base}/people/{person}/emails", json={"email": EXTRA})
            assert added.status_code in (200, 201), added.text
            company = await client.post(
                f"{base}/companies", json={"name": "Exempel AB", "domain": "exempel-ab.test"}
            )
            assert company.status_code == 201, company.text
    jobs = [(job["job"], str(job.get("person_id") or job.get("company_id"))) for job in queue.jobs]
    assert ("mail_rematch_contact", person) in jobs and ("mail_backfill_contact", person) in jobs
    assert ("mail_rematch_company", company.json()["company"]["id"]) in jobs
    assert all(job["_defer_by"] > 0 and "@" not in str(job) for job in queue.jobs)


async def test_the_address_backfill_searches_each_member_mailbox_for_that_org_only(
    db: Database,
    settings: Settings,
    world: dict[str, Any],
    app_conn: AppConnection,
    owner_conn: AppConnection,
) -> None:
    person = await _person(owner_conn, world["a"], [BERTIL])
    redis = FakeRedis()
    planned = await mail_backfill_contact(
        _ctx(db, settings, redis), org_id=str(world["a"]), person_id=str(person)
    )
    assert planned == 1 and redis.jobs[0]["job"] == "mail_backfill_mailbox"
    assert "@" not in str(redis.jobs)
    # The same address again within the hour plans nothing.
    assert (
        await mail_backfill_contact(
            _ctx(db, settings, redis), org_id=str(world["a"]), person_id=str(person)
        )
        == 0
    )

    fake = FakeMailProvider(
        [
            msg("old1", BERTIL, [world["anna_address"]]),
            msg("old2", world["anna_address"], [BERTIL]),
            msg(
                "ancient", BERTIL, [world["anna_address"]], datetime.now(UTC) - timedelta(days=400)
            ),
            msg("other", "okand@exempel.test", [world["anna_address"]]),
        ]
    )
    job = redis.jobs[0]
    stored = await address_backfill.backfill_mailbox(
        db,
        settings,
        fake,
        redis,
        world["a"],
        person,
        uuid.UUID(job["mail_account_id"]),
        world["anna"],
    )
    assert stored == 2
    async with in_context(app_conn, org_id=world["a"]):
        cur = await app_conn.execute(
            "select dedupe_key from email_messages where organization_id = %s", (world["a"],)
        )
        assert {r["dedupe_key"] for r in await cur.fetchall()} == {
            "<old1@exempel.example>",
            "<old2@exempel.example>",
        }
    async with in_context(app_conn, org_id=world["b"]):
        cur = await app_conn.execute(
            "select count(*) as n from email_messages where organization_id = %s", (world["b"],)
        )
        assert (await cur.fetchone())["n"] == 0
    assert await address_backfill.read_status(redis, person) == {"status": "done", "found": 2}


async def test_bulk_imports_stay_within_the_mailbox_limit(
    db: Database, settings: Settings, world: dict[str, Any], owner_conn: AppConnection
) -> None:
    redis = FakeRedis()
    planned = 0
    for n in range(address_backfill.MAILBOX_DAILY_LIMIT + 20):
        person = await _person(owner_conn, world["a"], [f"kontakt{n}@exempel-import.test"])
        planned += await mail_backfill_contact(
            _ctx(db, settings, redis), org_id=str(world["a"]), person_id=str(person)
        )
    assert planned == address_backfill.MAILBOX_DAILY_LIMIT
    assert len(redis.jobs) == address_backfill.MAILBOX_DAILY_LIMIT


async def test_the_backfill_endpoints_404_for_another_orgs_contact(
    settings: Settings, world: dict[str, Any], app_conn: AppConnection, owner_conn: AppConnection
) -> None:
    theirs = await _person(owner_conn, world["b"], [BERTIL])
    mine = await _person(owner_conn, world["a"], [EXTRA])
    application = create_app()
    async with application.router.lifespan_context(application):
        client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=application),
            base_url="http://test",
            headers={**CSRF_HEADER, "Origin": application.state.settings.app_base_url},
        )
        async with client:
            await sign_in(app_conn, client, world["anna"])
            base = f"/api/o/{world['slug_a']}/people"
            post = await client.post(f"{base}/{theirs}/email-backfill")
            get = await client.get(f"{base}/{theirs}/email-backfill")
            status = await client.get(f"{base}/{mine}/email-backfill")
    assert post.status_code == 404 and get.status_code == 404
    assert status.status_code == 200 and status.json()["status"] in ("idle", "done", "running")
