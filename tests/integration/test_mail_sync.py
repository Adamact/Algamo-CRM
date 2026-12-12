"""The mail sync engine and its controls against Postgres (#76), with Microsoft Graph
mocked by recorded-style fictional responses: initial sync through nextLinks to a
deltaLink, delta-only follow-ups, resuming mid-pagination, 410 resyncs, 429 throttling,
the lease, two organizations, per-org backfills, the due-mailbox function, "Synka nu", the
link toggle, isolation and log hygiene."""

import asyncio
import logging
import uuid
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from cryptography.fernet import Fernet
from fastapi import FastAPI

from crm.core.config import Settings, get_settings
from crm.core.db import Database
from crm.mail.graph.provider import GraphMailProvider
from crm.mail.provider import MailboxProfile, ProviderTokenSet
from crm.mail.repo import accounts, credentials, links
from crm.mail.scopes import MICROSOFT_MAIL_SCOPES
from crm.mail.sync.engine import sync_mailbox
from crm.mail.sync.ingest_port import CountingIngestor
from crm.main import create_app
from crm.security.csrf import CSRF_HEADER
from crm.security.keyring import keyring_from_settings
from crm.worker.jobs import mail_sync
from crm.worker.jobs.mail_sync import due_mailboxes, mail_sync_tick

from .conftest import AppConnection, HarnessDatabase
from .tenancy import add_member, create_org, create_user, in_context, sign_in

pytestmark = pytest.mark.integration

GRAPH = "https://graph.microsoft.com/v1.0"
SUBJECT = "Hemlig offert till Ängsbacka"
SENDER = "bertil.bok@exempel-grossisten.example"


def graph_message(n: int, folder: str = "inbox") -> dict[str, Any]:
    when = (datetime(2026, 11, 1, tzinfo=UTC) + timedelta(hours=n)).isoformat()
    return {
        "id": f"{folder}-{n}",
        "conversationId": f"conv-{n}",
        "internetMessageId": f"<{folder}-{n}@exempel.example>",
        "subject": f"{SUBJECT} {n}",
        "bodyPreview": "Hej!",
        "from": {"emailAddress": {"address": SENDER, "name": "Bertil Bok"}},
        "toRecipients": [{"emailAddress": {"address": "anna@example.com"}}],
        "receivedDateTime": when,
        "sentDateTime": when,
        "isDraft": False,
        "parentFolderId": "AAMk-folder",
        "webLink": "https://outlook.office.com/owa/?ItemID=x",
        "hasAttachments": False,
    }


class FakeGraph:
    """Delta for `inbox` (two initial pages, then whatever `new` holds) and an empty
    `sentitems`; plain listings for backfills. `fail` queues error responses."""

    def __init__(self) -> None:
        self.requests: list[str] = []
        self.new: list[dict[str, Any]] = []
        self.fail: list[httpx.Response] = []
        self.delay = 0.0
        self.delta_round = 0

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self.handle)

    async def handle(self, request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        self.requests.append(url)
        if self.delay:
            await asyncio.sleep(self.delay)
        if self.fail:
            return self.fail.pop(0)
        path = request.url.path
        query = parse_qs(urlsplit(url).query)
        folder = path.split("/mailFolders/")[1].split("/")[0] if "/mailFolders/" in path else ""
        if path.endswith("/messages/delta"):
            base = f"{GRAPH}/me/mailFolders/{folder}/messages/delta"
            if folder != "inbox":
                return httpx.Response(
                    200, json={"value": [], "@odata.deltaLink": f"{base}?$deltatoken=s1"}
                )
            if "$skiptoken" in query:
                return httpx.Response(
                    200,
                    json={
                        "value": [graph_message(3), graph_message(4)],
                        "@odata.deltaLink": f"{base}?$deltatoken=d1",
                    },
                )
            if "$deltatoken" in query:
                self.delta_round += 1
                changes, self.new = self.new, []
                return httpx.Response(
                    200,
                    json={
                        "value": changes,
                        "@odata.deltaLink": f"{base}?$deltatoken=d{self.delta_round + 1}",
                    },
                )
            return httpx.Response(
                200,
                json={
                    "value": [graph_message(1), graph_message(2)],
                    "@odata.nextLink": f"{base}?$skiptoken=p2",
                },
            )
        if path.endswith("/messages"):
            items = [graph_message(n) for n in (1, 2, 3, 4)] if folder == "inbox" else []
            return httpx.Response(200, json={"value": items})
        return httpx.Response(404, json={"error": {"code": "ResourceNotFound"}})

    def count(self, fragment: str) -> int:
        return sum(fragment in url for url in self.requests)


@pytest.fixture
def settings(test_database: HarnessDatabase, monkeypatch: pytest.MonkeyPatch) -> Settings:
    monkeypatch.setenv("DATABASE_URL", test_database.app_url)
    monkeypatch.setenv("TOKEN_ENCRYPTION_KEYS", Fernet.generate_key().decode())
    monkeypatch.setenv("MICROSOFT_CLIENT_ID", "00000000-1111-2222-3333-444444444444")
    monkeypatch.setenv("MICROSOFT_CLIENT_SECRET", "fiktiv-klienthemlighet")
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


@pytest.fixture
def graph() -> FakeGraph:
    return FakeGraph()


@pytest.fixture
def provider(settings: Settings, graph: FakeGraph) -> GraphMailProvider:
    async def no_wait(_seconds: float) -> None:
        return None

    return GraphMailProvider(settings, transport=graph.transport(), sleep=no_wait)


async def _seed(
    conn: AppConnection, settings: Settings, user: uuid.UUID, orgs: list[uuid.UUID]
) -> dict[str, Any]:
    oid = uuid.uuid4().hex
    async with in_context(conn, user_id=user):
        account = await accounts.connect_account(
            conn,
            user,
            "microsoft",
            MailboxProfile(provider_account_id=oid, email_address=f"{oid[:8]}@example.com"),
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
    link_ids = {}
    for org in orgs:
        async with in_context(conn, org_id=org, user_id=user):
            link_ids[org] = (await links.create_link(conn, org, user, account["id"]))["id"]
    return {"account": account["id"], "links": link_ids}


@pytest.fixture
async def world(owner_conn: AppConnection) -> dict[str, Any]:
    slug_a, slug_b = f"a-{uuid.uuid4().hex[:8]}", f"b-{uuid.uuid4().hex[:8]}"
    org_a = await create_org(owner_conn, "Synk A AB", slug_a)
    org_b = await create_org(owner_conn, "Synk B AB", slug_b)
    user, other = [await create_user(owner_conn) for _ in range(2)]
    for org in (org_a, org_b):
        await add_member(owner_conn, org, user)
        await add_member(owner_conn, org, other)
    return {"user": user, "other": other, "a": (org_a, slug_a), "b": (org_b, slug_b)}


async def _cursor(conn: AppConnection, user: uuid.UUID, folder: str) -> dict[str, Any]:
    async with in_context(conn, user_id=user):
        cur = await conn.execute(
            "select * from mail_sync_cursors where user_id = %s and folder_id = %s",
            (user, folder),
        )
        row = await cur.fetchone()
    assert row is not None
    return row


async def _run(
    db: Database,
    settings: Settings,
    provider: GraphMailProvider,
    ingestor: CountingIngestor,
    seeded: dict[str, Any],
    user: uuid.UUID,
    **kwargs: Any,
):
    return await sync_mailbox(db, settings, provider, ingestor, seeded["account"], user, **kwargs)


async def test_initial_sync_pages_to_a_delta_link_then_asks_for_changes_only(
    db: Database,
    settings: Settings,
    provider: GraphMailProvider,
    graph: FakeGraph,
    world: dict[str, Any],
    app_conn: AppConnection,
) -> None:
    (org_a, _), (org_b, _) = world["a"], world["b"]
    seeded = await _seed(app_conn, settings, world["user"], [org_a, org_b])
    ingestor = CountingIngestor()

    first = await _run(db, settings, provider, ingestor, seeded, world["user"])
    assert first.status == "synced" and first.messages == 4
    # Fetched once per run, handed to both organizations.
    assert graph.count("/inbox/messages/delta?") == 2
    assert ingestor.offered[org_a] == ingestor.offered[org_b] == {f"inbox-{n}" for n in range(1, 5)}
    inbox = await _cursor(app_conn, world["user"], "inbox")
    assert inbox["delta_link"].endswith("$deltatoken=d1") and inbox["next_link"] is None
    assert inbox["initial_sync_completed_at"] is not None
    assert (
        "receivedDateTime+ge" in graph.requests[0] or "receivedDateTime%20ge" in graph.requests[0]
    )

    graph.requests.clear()
    graph.new = [graph_message(5)]
    second = await _run(db, settings, provider, ingestor, seeded, world["user"])
    assert second.status == "synced" and second.messages == 1
    inbox_calls = [u for u in graph.requests if "/inbox/" in u]
    assert len(inbox_calls) == 1 and "$deltatoken=d1" in inbox_calls[0]
    assert "inbox-5" in ingestor.offered[org_a]


async def test_a_run_cut_off_mid_pagination_resumes_from_the_next_link(
    db: Database,
    settings: Settings,
    provider: GraphMailProvider,
    graph: FakeGraph,
    world: dict[str, Any],
    app_conn: AppConnection,
) -> None:
    org_a, _ = world["a"]
    seeded = await _seed(app_conn, settings, world["user"], [org_a])
    ingestor = CountingIngestor()
    seen: list[str] = []
    original = ingestor.ingest

    async def record(account, links_, messages, fetch):
        seen.extend(m.provider_message_id for m in messages)
        return await original(account, links_, messages, fetch)

    ingestor.ingest = record  # type: ignore[method-assign]
    cut = {"on": True}

    def clock_after_first_page() -> float:
        return 10_000.0 if cut["on"] and graph.requests else 0.0

    partial = await _run(
        db, settings, provider, ingestor, seeded, world["user"], monotonic=clock_after_first_page
    )
    assert partial.status == "partial"
    assert (await _cursor(app_conn, world["user"], "inbox"))["next_link"].endswith("$skiptoken=p2")

    cut["on"] = False
    graph.requests.clear()
    resumed = await _run(db, settings, provider, ingestor, seeded, world["user"])
    assert resumed.status == "synced"
    assert "$skiptoken=p2" in graph.requests[0]
    assert sorted(seen) == [f"inbox-{n}" for n in range(1, 5)]  # nothing twice


async def test_a_410_restarts_the_initial_sync(
    db: Database,
    settings: Settings,
    provider: GraphMailProvider,
    graph: FakeGraph,
    world: dict[str, Any],
    app_conn: AppConnection,
) -> None:
    org_a, _ = world["a"]
    seeded = await _seed(app_conn, settings, world["user"], [org_a])
    ingestor = CountingIngestor()
    await _run(db, settings, provider, ingestor, seeded, world["user"])
    graph.requests.clear()
    graph.fail = [httpx.Response(410, json={"error": {"code": "SyncStateNotFound"}})]

    outcome = await _run(db, settings, provider, ingestor, seeded, world["user"])
    assert outcome.status == "synced"
    assert "$deltatoken=d1" in graph.requests[0]
    assert "$filter" in graph.requests[1] or "%24filter" in graph.requests[1]  # initial again
    assert ingestor.offered[org_a] == {f"inbox-{n}" for n in range(1, 5)}
    assert (await _cursor(app_conn, world["user"], "inbox"))["delta_link"].endswith("d1")


async def test_a_429_throttles_the_mailbox_until_retry_after(
    db: Database,
    settings: Settings,
    provider: GraphMailProvider,
    graph: FakeGraph,
    world: dict[str, Any],
    app_conn: AppConnection,
) -> None:
    org_a, _ = world["a"]
    seeded = await _seed(app_conn, settings, world["user"], [org_a])
    throttled = httpx.Response(
        429, headers={"Retry-After": "30"}, json={"error": {"code": "TooManyRequests"}}
    )
    graph.fail = [throttled, throttled, throttled]

    outcome = await _run(db, settings, provider, CountingIngestor(), seeded, world["user"])
    assert outcome.folders["inbox"] == "throttled"
    for folder in ("inbox", "sentitems"):
        until = (await _cursor(app_conn, world["user"], folder))["throttled_until"]
        assert timedelta(seconds=20) < until - datetime.now(UTC) <= timedelta(seconds=31)
    assert seeded["account"] not in [account for account, _ in await due_mailboxes(db, 500)]


async def test_the_lease_keeps_two_runs_off_the_same_mailbox(
    db: Database,
    settings: Settings,
    provider: GraphMailProvider,
    graph: FakeGraph,
    world: dict[str, Any],
    app_conn: AppConnection,
) -> None:
    org_a, _ = world["a"]
    seeded = await _seed(app_conn, settings, world["user"], [org_a])
    graph.delay = 0.2
    first, second = await asyncio.gather(
        _run(db, settings, provider, CountingIngestor(), seeded, world["user"]),
        _run(db, settings, provider, CountingIngestor(), seeded, world["user"]),
    )
    assert sorted([first.status, second.status]) == ["locked", "synced"]
    assert graph.count("/inbox/messages/delta?") == 2  # one run's two pages


async def test_a_new_link_gets_a_backfill_for_that_org_only(
    db: Database,
    settings: Settings,
    provider: GraphMailProvider,
    graph: FakeGraph,
    world: dict[str, Any],
    app_conn: AppConnection,
) -> None:
    (org_a, _), (org_b, _) = world["a"], world["b"]
    seeded = await _seed(app_conn, settings, world["user"], [org_a])
    ingestor = CountingIngestor()
    await _run(db, settings, provider, ingestor, seeded, world["user"])
    async with in_context(app_conn, org_id=org_a):
        cur = await app_conn.execute(
            "select backfill_status from mail_account_org_links where id = %s",
            (seeded["links"][org_a],),
        )
        assert (await cur.fetchone())["backfill_status"] == "done"

    async with in_context(app_conn, org_id=org_b, user_id=world["user"]):
        link_b = (await links.create_link(app_conn, org_b, world["user"], seeded["account"]))["id"]
    graph.requests.clear()
    await _run(db, settings, provider, ingestor, seeded, world["user"])
    assert any("/inbox/messages?" in url for url in graph.requests)  # a plain listing
    assert ingestor.offered[org_b] == {f"inbox-{n}" for n in range(1, 5)}
    async with in_context(app_conn, org_id=org_b):
        cur = await app_conn.execute(
            "select backfill_status from mail_account_org_links where id = %s", (link_b,)
        )
        assert (await cur.fetchone())["backfill_status"] == "done"


async def test_due_mailboxes_returns_ids_only_and_rls_still_hides_other_users(
    db: Database, settings: Settings, world: dict[str, Any], app_conn: AppConnection
) -> None:
    org_a, _ = world["a"]
    mine = await _seed(app_conn, settings, world["user"], [org_a])
    theirs = await _seed(app_conn, settings, world["other"], [org_a])
    async with in_context(app_conn):
        cur = await app_conn.execute("select * from crm_mail_due_mailboxes(100)")
        rows = await cur.fetchall()
    assert set(rows[0].keys()) == {"mail_account_id", "user_id"}
    assert {mine["account"], theirs["account"]} <= {r["mail_account_id"] for r in rows}
    async with in_context(app_conn, user_id=world["user"]):
        cur = await app_conn.execute("select id from mail_accounts")
        assert [r["id"] for r in await cur.fetchall()] == [mine["account"]]
        cur = await app_conn.execute("select mail_account_id from mail_sync_cursors")
        assert all(r["mail_account_id"] == mine["account"] for r in await cur.fetchall())


async def test_the_tick_enqueues_each_due_mailbox_once(
    db: Database,
    settings: Settings,
    world: dict[str, Any],
    app_conn: AppConnection,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    (org_a, _), (org_b, _) = world["a"], world["b"]
    seeded = await _seed(app_conn, settings, world["user"], [org_a, org_b])
    # The test database is shared: other tests leave never-synced mailboxes behind, and
    # the tick takes them in id order, so 50 could all be theirs. Take as many as the
    # database allows so this mailbox is always among them.
    monkeypatch.setattr(mail_sync, "TICK_LIMIT", 500)

    class Redis:
        def __init__(self) -> None:
            self.jobs: list[dict[str, Any]] = []

        async def enqueue_job(self, name: str, **kwargs: Any) -> None:
            self.jobs.append({"name": name, **kwargs})

    redis = Redis()
    count = await mail_sync_tick({"db": db, "redis": redis, "settings": settings})
    mine = [job for job in redis.jobs if job["mail_account_id"] == str(seeded["account"])]
    assert count >= 1 and len(mine) == 1
    assert mine[0]["name"] == "mail_sync_mailbox"
    assert mine[0]["_job_id"] == f"mail-sync:{seeded['account']}"
    assert "@" not in str(redis.jobs)


async def test_sync_logs_carry_no_addresses_or_subjects(
    db: Database,
    settings: Settings,
    provider: GraphMailProvider,
    graph: FakeGraph,
    world: dict[str, Any],
    app_conn: AppConnection,
    caplog: pytest.LogCaptureFixture,
) -> None:
    org_a, _ = world["a"]
    seeded = await _seed(app_conn, settings, world["user"], [org_a])
    graph.fail = [httpx.Response(500, json={"error": {"code": "ErrorInternalServerError"}})]
    with caplog.at_level(logging.DEBUG):
        await _run(db, settings, provider, CountingIngestor(), seeded, world["user"])
        await _run(db, settings, provider, CountingIngestor(), seeded, world["user"])
    text = " ".join(f"{r.getMessage()} {r.__dict__}" for r in caplog.records)
    assert "mail sync run" in text
    assert SENDER not in text and SUBJECT not in text and "anna@example.com" not in text


# --- API: Synka nu, the link toggle, isolation -----------------------------------------------


@pytest.fixture
def make_app(settings: Settings) -> Callable[..., Any]:
    @asynccontextmanager
    async def factory() -> AsyncIterator[FastAPI]:
        application = create_app()
        async with application.router.lifespan_context(application):
            yield application

    return factory


def _client(app: FastAPI) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://test",
        headers={**CSRF_HEADER, "Origin": app.state.settings.app_base_url},
    )


async def test_sync_now_is_rate_limited_and_own_mailbox_only(
    make_app: Callable[..., Any],
    settings: Settings,
    world: dict[str, Any],
    app_conn: AppConnection,
) -> None:
    org_a, slug = world["a"]
    await _seed(app_conn, settings, world["user"], [org_a])
    async with make_app() as app, _client(app) as client:
        await sign_in(app_conn, client, world["user"])
        first = await client.post(f"/api/o/{slug}/mail/account/sync")
        second = await client.post(f"/api/o/{slug}/mail/account/sync")
        await sign_in(app_conn, client, world["other"])
        no_mailbox = await client.post(f"/api/o/{slug}/mail/account/sync")
    assert first.status_code == 200, first.text
    assert second.status_code == 429 and second.json()["error"]["code"] == "sync_rate_limited"
    assert no_mailbox.status_code == 409
    cursor = await _cursor(app_conn, world["user"], "inbox")
    assert cursor["sync_requested_at"] is not None


async def test_the_sync_toggle_writes_history_and_other_orgs_links_are_not_found(
    make_app: Callable[..., Any],
    settings: Settings,
    world: dict[str, Any],
    app_conn: AppConnection,
) -> None:
    (org_a, slug_a), (org_b, _) = world["a"], world["b"]
    seeded = await _seed(app_conn, settings, world["user"], [org_a, org_b])
    link_a, link_b = seeded["links"][org_a], seeded["links"][org_b]
    async with make_app() as app, _client(app) as client:
        await sign_in(app_conn, client, world["user"])
        toggled = await client.patch(
            f"/api/o/{slug_a}/mail/links/{link_a}", json={"sync_enabled": False}
        )
        foreign = await client.patch(
            f"/api/o/{slug_a}/mail/links/{link_b}", json={"sync_enabled": False}
        )
        await sign_in(app_conn, client, world["other"])
        not_mine = await client.patch(
            f"/api/o/{slug_a}/mail/links/{link_a}", json={"sync_enabled": True}
        )
    assert toggled.status_code == 200 and toggled.json()["sync_enabled"] is False
    assert foreign.status_code == 404 and not_mine.status_code == 404
    async with in_context(app_conn, org_id=org_a):
        cur = await app_conn.execute(
            "select old_value, new_value from record_events where entity_id = %s"
            " and field = 'sync_enabled'",
            (link_a,),
        )
        assert [(r["old_value"], r["new_value"]) for r in await cur.fetchall()] == [(True, False)]
    async with in_context(app_conn, org_id=org_b):
        cur = await app_conn.execute(
            "select sync_enabled from mail_account_org_links where id = %s", (link_b,)
        )
        assert (await cur.fetchone())["sync_enabled"] is True


async def test_a_mailbox_linked_only_to_org_a_never_reaches_org_b(
    db: Database,
    settings: Settings,
    provider: GraphMailProvider,
    world: dict[str, Any],
    app_conn: AppConnection,
) -> None:
    (org_a, _), (org_b, _) = world["a"], world["b"]
    seeded = await _seed(app_conn, settings, world["user"], [org_a])
    ingestor = CountingIngestor()
    await _run(db, settings, provider, ingestor, seeded, world["user"])
    assert set(ingestor.offered) == {org_a}
    assert org_b not in ingestor.offered
