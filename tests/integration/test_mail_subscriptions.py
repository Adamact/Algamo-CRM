"""Graph change notifications (#84): subscriptions per mailbox, the two webhook routes,
renewal, removal on disconnect and the relaxed polling."""

import hashlib
import json
import uuid
from collections.abc import AsyncIterator, Callable
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import psycopg
import pytest
from psycopg.rows import dict_row

from crm.core import clock
from crm.core.config import Settings, get_settings
from crm.core.db import Database
from crm.mail import disconnect_service, subscriptions
from crm.mail.graph.provider import GraphMailProvider
from crm.mail.scopes import MICROSOFT_MAIL_SCOPES
from crm.worker.jobs.mail_subscriptions import mail_subscribe_mailbox, mail_subscriptions_tick
from crm.worker.jobs.mail_sync import due_mailboxes
from crm.worker.queue import job_arguments

from .conftest import ADMIN_URL, AppConnection, HarnessDatabase, url_for
from .tenancy import in_context
from .test_mail_sync import _seed, db, make_app, world  # noqa: F401 - fixtures

pytestmark = pytest.mark.integration

NOW = datetime(2026, 12, 2, 9, 0, tzinfo=UTC)
MAIL = "/api/webhooks/graph/mail"
LIFECYCLE = "/api/webhooks/graph/lifecycle"


class FakeSubscriptions:
    """Microsoft Graph's /subscriptions: records the calls and hands out ids."""

    def __init__(self) -> None:
        self.created: list[dict[str, Any]] = []
        self.ids: list[str] = []
        self.renewed: list[tuple[str, str]] = []
        self.deleted: list[str] = []
        self.fail_create: set[str] = set()
        self.gone: set[str] = set()

    async def handle(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if "/oauth2/" in path:  # a token refresh, days later
            return httpx.Response(
                200,
                json={
                    "access_token": "fiktiv-access",
                    "refresh_token": "fiktiv-refresh",
                    "expires_in": 3600,
                    "scope": " ".join(MICROSOFT_MAIL_SCOPES),
                },
            )
        assert request.headers["Authorization"] == "Bearer fiktiv-access"
        if request.method == "POST" and path.endswith("/subscriptions"):
            body = json.loads(request.content)
            if any(folder in body["resource"] for folder in self.fail_create):
                return httpx.Response(403, json={"error": {"code": "ExtensionError"}})
            self.created.append(body)
            # Unique across tests: the id is unique in the (shared) test database.
            self.ids.append(f"sub-{uuid.uuid4().hex}")
            return httpx.Response(201, json={"id": self.ids[-1]})
        subscription_id = path.rsplit("/", 1)[1]
        if subscription_id in self.gone:
            return httpx.Response(404, json={"error": {"code": "ResourceNotFound"}})
        if request.method == "PATCH":
            self.renewed.append(
                (subscription_id, json.loads(request.content)["expirationDateTime"])
            )
            return httpx.Response(200, json={"id": subscription_id})
        if request.method == "DELETE":
            self.deleted.append(subscription_id)
            return httpx.Response(204)
        return httpx.Response(404, json={"error": {"code": "ResourceNotFound"}})


class FakeQueue:
    def __init__(self) -> None:
        self.jobs: list[tuple[str, dict[str, Any]]] = []

    async def enqueue(
        self, name: str, *, org_id: Any, _job_id: str | None = None, **kwargs: Any
    ) -> None:
        # The real queue's signature and argument checks: a missing org_id is a TypeError
        # in production too (security review 2026-12-06, low #7).
        job_arguments(name, org_id, kwargs)
        self.jobs.append((name, {**kwargs, "_job_id": _job_id}))


@pytest.fixture
def settings(test_database: HarnessDatabase, monkeypatch: pytest.MonkeyPatch) -> Settings:
    from cryptography.fernet import Fernet

    monkeypatch.setenv("DATABASE_URL", test_database.app_url)
    monkeypatch.setenv("TOKEN_ENCRYPTION_KEYS", Fernet.generate_key().decode())
    monkeypatch.setenv("MICROSOFT_CLIENT_ID", "00000000-1111-2222-3333-444444444444")
    monkeypatch.setenv("MICROSOFT_CLIENT_SECRET", "fiktiv-klienthemlighet")
    # Graph only delivers to a public https address.
    monkeypatch.setenv("APP_BASE_URL", "https://crm.example.test")
    get_settings.cache_clear()
    return get_settings()


@pytest.fixture
def graph() -> FakeSubscriptions:
    return FakeSubscriptions()


@pytest.fixture
def provider(settings: Settings, graph: FakeSubscriptions) -> GraphMailProvider:
    async def no_wait(_seconds: float) -> None:
        return None

    return GraphMailProvider(settings, transport=httpx.MockTransport(graph.handle), sleep=no_wait)


async def rows(conn: AppConnection, user: uuid.UUID) -> list[dict[str, Any]]:
    async with in_context(conn, user_id=user):
        cur = await conn.execute(
            "select * from mail_subscriptions where user_id = %s order by folder_id, created_at",
            (user,),
        )
        return list(await cur.fetchall())


async def subscribe(
    db: Database,  # noqa: F811
    settings: Settings,
    provider: GraphMailProvider,
    seeded: dict[str, Any],
    user: uuid.UUID,
) -> subscriptions.Outcome:
    return await subscriptions.ensure_for_mailbox(db, settings, provider, seeded["account"], user)


async def plant(
    conn: AppConnection, seeded: dict[str, Any], user: uuid.UUID, folder: str, secret: str
) -> str:
    """A subscription row as `ensure_for_mailbox` would write it, with a known secret."""
    subscription_id = f"sub-{uuid.uuid4().hex[:12]}"
    async with in_context(conn, user_id=user):
        await conn.execute(
            "insert into mail_subscriptions (mail_account_id, user_id, folder_id,"
            " provider_subscription_id, client_state_hash, expires_at)"
            " values (%s, %s, %s, %s, %s, now() + interval '5 days')",
            (
                seeded["account"],
                user,
                folder,
                subscription_id,
                subscriptions.hash_client_state(secret),
            ),
        )
        await conn.execute(
            "insert into mail_sync_cursors (mail_account_id, user_id, folder_id)"
            " values (%s, %s, %s) on conflict do nothing",
            (seeded["account"], user, folder),
        )
    return subscription_id


async def requested(conn: AppConnection, user: uuid.UUID) -> dict[str, bool]:
    async with in_context(conn, user_id=user):
        cur = await conn.execute(
            "select folder_id, sync_requested_at is not null as requested"
            " from mail_sync_cursors where user_id = %s",
            (user,),
        )
        return {row["folder_id"]: row["requested"] for row in await cur.fetchall()}


# --- creating, renewing, removing ---------------------------------------------------------


async def test_a_mailbox_gets_one_subscription_per_folder_without_resource_data(
    owner_conn: AppConnection,
    db: Database,  # noqa: F811
    settings: Settings,
    provider: GraphMailProvider,
    graph: FakeSubscriptions,
    world: dict[str, Any],  # noqa: F811
) -> None:
    seeded = await _seed(owner_conn, settings, world["user"], [world["a"][0]])
    with clock.freeze(NOW):
        outcome = await subscribe(db, settings, provider, seeded, world["user"])
        again = await subscribe(db, settings, provider, seeded, world["user"])

    assert (outcome.created, outcome.renewed, outcome.failed) == (2, 0, 0)
    assert (again.created, again.renewed) == (0, 0)
    assert [c["resource"] for c in graph.created] == [
        "me/mailFolders('inbox')/messages",
        "me/mailFolders('sentitems')/messages",
    ]
    first = graph.created[0]
    assert first["changeType"] == "created,updated"
    assert first["notificationUrl"] == "https://crm.example.test/api/webhooks/graph/mail"
    assert first["lifecycleNotificationUrl"] == (
        "https://crm.example.test/api/webhooks/graph/lifecycle"
    )
    assert first["expirationDateTime"].startswith("2026-12-09T07:40")  # 10,000 minutes
    assert "includeResourceData" not in first and "encryptionCertificate" not in first
    assert len(first["clientState"]) == 64

    stored = await rows(owner_conn, world["user"])
    assert [(r["folder_id"], r["status"]) for r in stored] == [
        ("inbox", "active"),
        ("sentitems", "active"),
    ]
    # Only the hash of each secret is stored, and each subscription has its own.
    assert [r["client_state_hash"] for r in stored] == [
        hashlib.sha256(c["clientState"].encode()).hexdigest() for c in graph.created
    ]
    assert len({c["clientState"] for c in graph.created}) == 2


async def test_renewal_extends_what_expires_soon_and_replaces_what_is_gone(
    owner_conn: AppConnection,
    db: Database,  # noqa: F811
    settings: Settings,
    provider: GraphMailProvider,
    graph: FakeSubscriptions,
    world: dict[str, Any],  # noqa: F811
) -> None:
    seeded = await _seed(owner_conn, settings, world["user"], [world["a"][0]])
    with clock.freeze(NOW):
        await subscribe(db, settings, provider, seeded, world["user"])

    # Five days later both expire within 48 hours. Microsoft has dropped the second one.
    later = NOW + timedelta(days=5, hours=12)
    first, second = graph.ids
    graph.gone.add(second)
    with clock.freeze(later):
        assert (seeded["account"], world["user"]) in await subscriptions.work_list(db, 500)
        outcome = await subscribe(db, settings, provider, seeded, world["user"])

    assert (outcome.created, outcome.renewed, outcome.failed) == (1, 1, 0)
    assert [sub for sub, _ in graph.renewed] == [first]
    stored = {(r["folder_id"], r["status"]): r for r in await rows(owner_conn, world["user"])}
    assert stored[("inbox", "active")]["expires_at"] == later + subscriptions.LIFETIME
    assert stored[("sentitems", "removed")]["provider_subscription_id"] == second
    assert stored[("sentitems", "active")]["provider_subscription_id"] == graph.ids[2]
    with clock.freeze(later):
        assert (seeded["account"], world["user"]) not in await subscriptions.work_list(db, 500)


async def test_a_failed_folder_is_retried_and_other_users_rows_stay_invisible(
    owner_conn: AppConnection,
    app_conn: AppConnection,
    db: Database,  # noqa: F811
    settings: Settings,
    provider: GraphMailProvider,
    graph: FakeSubscriptions,
    world: dict[str, Any],  # noqa: F811
) -> None:
    seeded = await _seed(owner_conn, settings, world["user"], [world["a"][0]])
    graph.fail_create.add("sentitems")
    with clock.freeze(NOW):
        outcome = await subscribe(db, settings, provider, seeded, world["user"])
        assert (outcome.created, outcome.failed) == (1, 1)
        assert (seeded["account"], world["user"]) in await subscriptions.work_list(db, 500)
        graph.fail_create.clear()
        result = await mail_subscribe_mailbox(
            {"db": db, "settings": settings, "job_id": "t", "job_try": 1},
            mail_account_id=str(seeded["account"]),
            user_id=str(world["user"]),
        )
    # The job uses the registered provider (real Graph), which the test did not fake:
    # nothing is created by it, and nothing breaks.
    assert set(result) == {"created", "renewed", "failed"}

    # Row-level security: the app role sees a user's subscriptions only as that user.
    async with in_context(app_conn, user_id=world["other"]):
        cur = await app_conn.execute("select count(*) as n from mail_subscriptions")
        assert await cur.fetchone() == {"n": 0}
    async with in_context(app_conn, user_id=world["user"]):
        cur = await app_conn.execute("select count(*) as n from mail_subscriptions")
        assert await cur.fetchone() == {"n": 1}
    # The lookup returns the two columns the webhook needs, and nothing else.
    async with in_context(app_conn, user_id=world["other"]):
        cur = await app_conn.execute(
            "select * from crm_mail_subscription_lookup(%s)", (graph.ids[0],)
        )
        row = await cur.fetchone()
    assert row is not None and set(row) == {"mail_account_id", "client_state_hash"}


async def test_the_tick_enqueues_one_job_per_mailbox_and_nothing_without_https(
    owner_conn: AppConnection,
    db: Database,  # noqa: F811
    settings: Settings,
    world: dict[str, Any],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seeded = await _seed(owner_conn, settings, world["user"], [world["a"][0], world["b"][0]])

    class Redis:
        def __init__(self) -> None:
            self.jobs: list[tuple[str, dict[str, Any]]] = []

        async def enqueue_job(self, name: str, **kwargs: Any) -> None:
            self.jobs.append((name, kwargs))

    redis = Redis()
    ctx = {"db": db, "settings": settings, "redis": redis, "job_id": "t", "job_try": 1}
    assert await mail_subscriptions_tick(ctx) >= 1
    mine = [job for job in redis.jobs if job[1]["mail_account_id"] == str(seeded["account"])]
    assert [(name, kwargs["_job_id"]) for name, kwargs in mine] == [
        ("mail_subscribe_mailbox", f"mail-subscribe:{seeded['account']}")
    ]

    monkeypatch.setenv("APP_BASE_URL", "http://localhost:5173")
    get_settings.cache_clear()
    local = Redis()
    assert await mail_subscriptions_tick({**ctx, "settings": get_settings(), "redis": local}) == 0
    assert local.jobs == []


async def test_disconnect_deletes_the_subscriptions_first(
    owner_conn: AppConnection,
    db: Database,  # noqa: F811
    settings: Settings,
    provider: GraphMailProvider,
    graph: FakeSubscriptions,
    world: dict[str, Any],  # noqa: F811
) -> None:
    seeded = await _seed(owner_conn, settings, world["user"], [world["a"][0]])
    with clock.freeze(NOW):
        await subscribe(db, settings, provider, seeded, world["user"])

    removed = await disconnect_service.remove_subscriptions(db, settings, provider, world["user"])
    await disconnect_service.disconnect(db, world["user"], world["a"][0])

    assert removed == 2
    assert sorted(graph.deleted) == sorted(graph.ids)
    assert {r["status"] for r in await rows(owner_conn, world["user"])} == {"removed"}


async def test_healthy_subscriptions_relax_polling_until_a_sync_is_requested(
    owner_conn: AppConnection,
    db: Database,  # noqa: F811
    settings: Settings,
    world: dict[str, Any],  # noqa: F811
) -> None:
    seeded = await _seed(owner_conn, settings, world["user"], [world["a"][0]])
    mine = (seeded["account"], world["user"])
    async with in_context(owner_conn, user_id=world["user"]):
        await owner_conn.execute(
            "update mail_accounts set last_synced_at = now() - interval '6 minutes' where id = %s",
            (seeded["account"],),
        )
    assert mine in await due_mailboxes(db, 500)

    inbox = await plant(owner_conn, seeded, world["user"], "inbox", "hemlig-inkorg")
    assert mine in await due_mailboxes(db, 500)  # one folder is not enough
    await plant(owner_conn, seeded, world["user"], "sentitems", "hemlig-skickat")
    assert mine not in await due_mailboxes(db, 500)

    # A notification asks for a sync: due at once.
    async with in_context(owner_conn, user_id=world["user"]):
        cur = await owner_conn.execute("select * from crm_mail_subscription_notified(%s)", (inbox,))
        assert await cur.fetchone() == {"mail_account_id": mine[0], "user_id": mine[1]}
    assert mine in await due_mailboxes(db, 500)

    # Without a request, the safety-net poll comes after 15 minutes.
    async with in_context(owner_conn, user_id=world["user"]):
        await owner_conn.execute(
            "update mail_sync_cursors set sync_requested_at = null where user_id = %s",
            (world["user"],),
        )
        await owner_conn.execute(
            "update mail_accounts set last_synced_at = now() - interval '16 minutes' where id = %s",
            (seeded["account"],),
        )
    assert mine in await due_mailboxes(db, 500)


# --- the webhook --------------------------------------------------------------------------


@pytest.fixture
async def api(
    make_app: Callable[..., Any],  # noqa: F811
) -> AsyncIterator[tuple[httpx.AsyncClient, FakeQueue]]:
    async with make_app() as app:
        queue = FakeQueue()
        app.state.queue = queue
        # No session, no CSRF header, no Origin: this is Microsoft calling.
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            yield client, queue


def notification(subscription_id: str, client_state: str, **extra: Any) -> dict[str, Any]:
    return {
        "subscriptionId": subscription_id,
        "clientState": client_state,
        "changeType": "created",
        "resource": "Users/x/Messages/y",
        "resourceData": {"id": "ignoreras"},
        **extra,
    }


async def test_the_validation_handshake_echoes_the_token_as_plain_text(
    api: tuple[httpx.AsyncClient, FakeQueue],
) -> None:
    client, queue = api
    for path in (MAIL, LIFECYCLE):
        response = await client.post(
            path, params={"validationToken": "Validation: <b>token</b> 1+2"}
        )
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/plain")
        assert response.text == "Validation: <b>token</b> 1+2"
    assert queue.jobs == []


async def test_a_verified_notification_requests_one_sync_and_a_forged_one_nothing(
    api: tuple[httpx.AsyncClient, FakeQueue],
    owner_conn: AppConnection,
    settings: Settings,
    test_database: HarnessDatabase,
    world: dict[str, Any],  # noqa: F811
) -> None:
    client, queue = api
    seeded = await _seed(owner_conn, settings, world["user"], [world["a"][0]])
    inbox = await plant(owner_conn, seeded, world["user"], "inbox", "hemlig-inkorg")
    sent = await plant(owner_conn, seeded, world["user"], "sentitems", "hemlig-skickat")

    forged = await client.post(
        MAIL,
        json={
            "value": [
                notification(inbox, "fel-hemlighet"),
                notification(inbox, ""),
                notification("sub-finns-inte", "hemlig-inkorg"),
                notification(sent, "hemlig-inkorg"),  # another subscription's secret
                {"subscriptionId": 17},
                "skräp",
            ]
        },
    )
    assert forged.status_code == 202 and forged.content == b""
    assert queue.jobs == []
    assert await requested(owner_conn, world["user"]) == {"inbox": False, "sentitems": False}

    # Two notifications for the same mailbox in one delivery: one job.
    genuine = await client.post(
        MAIL,
        json={
            "value": [
                notification(inbox, "hemlig-inkorg"),
                notification(inbox, "hemlig-inkorg", changeType="updated"),
            ]
        },
    )
    assert genuine.status_code == 202
    assert queue.jobs == [
        (
            "mail_sync_mailbox",
            {
                "mail_account_id": str(seeded["account"]),
                "user_id": str(world["user"]),
                "_job_id": f"mail-sync:{seeded['account']}",
            },
        )
    ]
    # Only the notified folder is flagged; nothing was read from the payload beyond that.
    assert await requested(owner_conn, world["user"]) == {"inbox": True, "sentitems": False}
    [row] = [r for r in await rows(owner_conn, world["user"]) if r["folder_id"] == "inbox"]
    assert row["last_notification_at"] is not None

    # The audit log names the system actor and holds nothing from the payload.
    # Platform rows (no organization) are hidden from crm_owner too: read as the superuser.
    with psycopg.connect(url_for(ADMIN_URL, test_database.name), row_factory=dict_row) as admin:
        audit = admin.execute(
            "select actor_type, actor_user_id, route, status_code, metadata from audit_log"
            " where route = %s and organization_id is null order by occurred_at desc limit 1",
            (MAIL,),
        ).fetchone()
    assert audit == {
        "actor_type": "system",
        "actor_user_id": None,
        "route": MAIL,
        "status_code": 202,
        "metadata": {"path_ids": {}, "actor": "system:graph-webhook"},
    }


async def test_bad_bodies_are_answered_fast_and_big_ones_refused(
    api: tuple[httpx.AsyncClient, FakeQueue],
) -> None:
    client, queue = api
    for content in (b"", b"inte json", b"[1, 2]", b'{"value": "x"}'):
        response = await client.post(
            MAIL, content=content, headers={"Content-Type": "application/json"}
        )
        assert response.status_code == 202
    big = await client.post(
        MAIL,
        content=b'{"value": [' + b" " * (70 * 1024) + b"]}",
        headers={"Content-Type": "application/json"},
    )
    assert big.status_code == 413
    assert queue.jobs == []
    # Only POST exists; a browser's GET is not a route.
    assert (await client.get(MAIL)).status_code in (404, 405)


async def test_lifecycle_missed_syncs_and_removed_recreates(
    api: tuple[httpx.AsyncClient, FakeQueue],
    owner_conn: AppConnection,
    settings: Settings,
    world: dict[str, Any],  # noqa: F811
) -> None:
    client, queue = api
    seeded = await _seed(owner_conn, settings, world["user"], [world["a"][0]])
    inbox = await plant(owner_conn, seeded, world["user"], "inbox", "hemlig-inkorg")
    sent = await plant(owner_conn, seeded, world["user"], "sentitems", "hemlig-skickat")
    account = str(seeded["account"])

    missed = await client.post(
        LIFECYCLE,
        json={"value": [notification(inbox, "hemlig-inkorg", lifecycleEvent="missed")]},
    )
    assert missed.status_code == 202
    assert [name for name, _ in queue.jobs] == ["mail_sync_mailbox"]
    assert (await requested(owner_conn, world["user"]))["inbox"] is True

    queue.jobs.clear()
    forged = await client.post(
        LIFECYCLE,
        json={"value": [notification(sent, "fel", lifecycleEvent="subscriptionRemoved")]},
    )
    assert forged.status_code == 202 and queue.jobs == []
    assert {r["status"] for r in await rows(owner_conn, world["user"])} == {"active"}

    removed = await client.post(
        LIFECYCLE,
        json={
            "value": [notification(sent, "hemlig-skickat", lifecycleEvent="subscriptionRemoved")]
        },
    )
    assert removed.status_code == 202
    assert [(name, kwargs["_job_id"]) for name, kwargs in queue.jobs] == [
        ("mail_subscribe_mailbox", f"mail-subscribe:{account}"),
        ("mail_sync_mailbox", f"mail-sync:{account}"),
    ]
    by_folder = {r["folder_id"]: r["status"] for r in await rows(owner_conn, world["user"])}
    assert by_folder == {"inbox": "active", "sentitems": "removed"}

    queue.jobs.clear()
    reauthorize = await client.post(
        LIFECYCLE,
        json={
            "value": [
                notification(inbox, "hemlig-inkorg", lifecycleEvent="reauthorizationRequired")
            ]
        },
    )
    assert reauthorize.status_code == 202
    assert "mail_subscribe_mailbox" in [name for name, _ in queue.jobs]


async def test_the_webhook_is_rate_limited_per_address(
    make_app: Callable[..., Any],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from crm.security import ratelimit

    monkeypatch.setitem(ratelimit.DEFAULTS, "graph_webhook", ratelimit.Limit(3, 60, "ip"))
    octet = uuid.uuid4().int % 250 + 1
    async with make_app() as app:
        app.state.queue = FakeQueue()
        # An address of its own (TEST-NET-3), so other tests' requests do not count.
        transport = httpx.ASGITransport(app=app, client=(f"203.0.113.{octet}", 4711))
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            statuses = [(await client.post(MAIL, json={"value": []})).status_code for _ in range(5)]
    assert statuses == [202, 202, 202, 429, 429]
