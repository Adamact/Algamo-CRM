"""The arq worker against a real Redis (docker compose locally, the `redis` service in CI).

Every test uses its own queue and keys under `crm:test:<random>:`, so parallel runs and a
developer's worker never see each other's jobs.
"""

import asyncio
import signal
import sys
import uuid
from collections.abc import AsyncIterator, Iterator
from datetime import timedelta
from typing import Any

import httpx
import pytest
from arq.worker import Worker
from fastapi import FastAPI
from psycopg import errors, sql
from redis.asyncio import Redis

from crm import cli
from crm.core import clock
from crm.core.config import Settings, get_settings
from crm.core.db import Database, UnsafeDatabaseRole
from crm.security.csrf import CSRF_HEADER
from crm.worker import jobs as registry
from crm.worker.job import BACKOFF_BASE_CTX_KEY, JobContext, job
from crm.worker.jobs.cleanup_auth import cleanup_auth, purge_expired
from crm.worker.jobs.heartbeat import HEARTBEAT_KEY_CTX_KEY, heartbeat
from crm.worker.keys import ARQ_KEY_PREFIX, KEY_PREFIX, QUEUE_NAME
from crm.worker.main import build_worker
from crm.worker.queue import JobQueue

from .conftest import AppConnection, HarnessDatabase
from .test_roles import unsafe_role_url  # noqa: F401  (fixture)

pytestmark = pytest.mark.integration

# Shared between a test and the jobs it runs: test prefix -> call count.
CALLS: dict[str, int] = {}


@job(name="test_flaky", max_tries=5)
async def flaky(ctx: JobContext, *, token: str, failures: int) -> int:
    CALLS[token] = CALLS.get(token, 0) + 1
    if CALLS[token] <= failures:
        raise RuntimeError("transient")
    return CALLS[token]


@job(name="test_repeatable", repeatable=True)
async def repeatable_job(ctx: JobContext, *, token: str) -> int:
    CALLS[token] = CALLS.get(token, 0) + 1
    return CALLS[token]


@pytest.fixture(autouse=True)
def _windows_sigusr1(monkeypatch: pytest.MonkeyPatch) -> None:
    # arq's Worker.close() stops a worker without signal handlers with SIGUSR1, which
    # Windows does not have. Any signal works for that internal call.
    if sys.platform == "win32":
        monkeypatch.setattr(signal, "SIGUSR1", signal.SIGTERM, raising=False)


@pytest.fixture
def settings(test_database: HarnessDatabase, monkeypatch: pytest.MonkeyPatch) -> Settings:
    monkeypatch.setenv("DATABASE_URL", test_database.app_url)
    get_settings.cache_clear()
    return get_settings()


@pytest.fixture
async def redis(settings: Settings) -> AsyncIterator[Redis]:
    client: Redis = Redis.from_url(settings.redis_url.get_secret_value())
    try:
        yield client
    finally:
        await client.aclose()


@pytest.fixture
async def prefix(redis: Redis) -> AsyncIterator[str]:
    """`crm:test:<random>`: this test's namespace; everything under it is deleted after."""
    value = f"{KEY_PREFIX}test:{uuid.uuid4().hex[:12]}"
    yield value
    # Its own keys, and arq's per-job keys for job ids that start with the prefix.
    keys = [k async for k in redis.scan_iter(match=f"*{value}*")]
    if keys:
        await redis.delete(*keys)
    CALLS.pop(value, None)


@pytest.fixture
def registered(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setitem(registry.REGISTRY, "test_flaky", flaky.crm_job)
    yield


def _worker(settings: Settings, prefix: str, functions: list[Any], **ctx: Any) -> Worker:
    return build_worker(
        settings,
        queue_name=f"{prefix}:queue",
        functions=functions,
        cron_jobs=[],
        ctx={BACKOFF_BASE_CTX_KEY: 0.05, HEARTBEAT_KEY_CTX_KEY: f"{prefix}:heartbeat", **ctx},
        burst=True,
        poll_delay=0.02,
        handle_signals=False,
    )


async def _run(worker: Worker) -> None:
    try:
        await worker.async_run()
    finally:
        await worker.close()


async def _keys(redis: Redis) -> set[str]:
    return {k.decode() async for k in redis.scan_iter(count=1000)}


async def test_failing_job_is_retried_with_backoff_and_finishes_once(
    settings: Settings, redis: Redis, prefix: str, registered: None
) -> None:
    queue = JobQueue(settings.redis_url.get_secret_value(), queue_name=f"{prefix}:queue")
    await queue.open()
    try:
        job_id = await queue.enqueue(
            "test_flaky", org_id=None, token=prefix, failures=2, _job_id=f"{prefix}:flaky"
        )
    finally:
        await queue.close()
    worker = _worker(settings, prefix, [flaky])

    await _run(worker)

    assert CALLS[prefix] == 3
    assert (worker.jobs_complete, worker.jobs_retried, worker.jobs_failed) == (1, 2, 0)
    assert await redis.exists(f"{ARQ_KEY_PREFIX}result:{job_id}")


async def test_same_job_id_runs_once(settings: Settings, prefix: str, registered: None) -> None:
    queue = JobQueue(settings.redis_url.get_secret_value(), queue_name=f"{prefix}:queue")
    await queue.open()
    try:
        first = await queue.enqueue(
            "test_flaky", org_id=None, token=prefix, failures=0, _job_id=f"{prefix}:dedup"
        )
        second = await queue.enqueue(
            "test_flaky", org_id=None, token=prefix, failures=0, _job_id=f"{prefix}:dedup"
        )
        await _run(_worker(settings, prefix, [flaky]))
        # Still deduplicated while the result is kept.
        third = await queue.enqueue(
            "test_flaky", org_id=None, token=prefix, failures=0, _job_id=f"{prefix}:dedup"
        )
    finally:
        await queue.close()

    assert first == f"{prefix}:dedup"
    assert second is None
    assert third is None
    assert CALLS[prefix] == 1


async def test_repeatable_job_frees_its_id_when_it_finishes(
    settings: Settings, redis: Redis, prefix: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A mailbox sync is enqueued under `mail-sync:<mailbox>` every few minutes: the id must
    be free again as soon as a run ends, not when a stored result expires (#348)."""
    monkeypatch.setitem(registry.REGISTRY, "test_repeatable", repeatable_job.crm_job)
    job_id = f"{prefix}:repeat"
    queue = JobQueue(settings.redis_url.get_secret_value(), queue_name=f"{prefix}:queue")
    await queue.open()
    try:
        first = await queue.enqueue("test_repeatable", org_id=None, token=prefix, _job_id=job_id)
        # Still one at a time: a second enqueue while the first waits is ignored.
        while_queued = await queue.enqueue(
            "test_repeatable", org_id=None, token=prefix, _job_id=job_id
        )
        await _run(_worker(settings, prefix, [repeatable_job]))
        assert not await redis.exists(f"{ARQ_KEY_PREFIX}result:{job_id}")
        again = await queue.enqueue("test_repeatable", org_id=None, token=prefix, _job_id=job_id)
        await _run(_worker(settings, prefix, [repeatable_job]))
    finally:
        await queue.close()

    assert (first, while_queued, again) == (job_id, None, job_id)
    assert CALLS[prefix] == 2


async def test_health_reports_worker_ok_then_stale_with_http_200(
    settings: Settings, app: FastAPI, prefix: str
) -> None:
    queue: JobQueue = app.state.queue
    queue.heartbeat_key = f"{prefix}:heartbeat"
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(
        headers=CSRF_HEADER, transport=transport, base_url="http://test"
    ) as client:
        before = await client.get("/api/health")

        test_queue = JobQueue(settings.redis_url.get_secret_value(), queue_name=f"{prefix}:queue")
        await test_queue.open()
        try:
            await test_queue.enqueue("heartbeat", org_id=None, _job_id=f"{prefix}:hb")
        finally:
            await test_queue.close()
        await _run(_worker(settings, prefix, [heartbeat]))

        running = await client.get("/api/health")
        # Three minutes after the last heartbeat the worker counts as stopped.
        with clock.freeze(clock.now() + timedelta(minutes=3, seconds=1)):
            stopped = await client.get("/api/health")

    assert (before.status_code, before.json()["worker"]) == (200, "unknown")
    assert (running.status_code, running.json()["worker"]) == (200, "ok")
    assert (stopped.status_code, stopped.json()["worker"]) == (200, "stale")


async def test_all_redis_keys_start_with_crm(
    settings: Settings,
    app: FastAPI,
    redis: Redis,
    prefix: str,
    registered: None,
    capsys: pytest.CaptureFixture[str],
) -> None:
    before = await _keys(redis)
    # The API side: health reads the heartbeat, the shared queue enqueues.
    queue: JobQueue = app.state.queue
    await queue.worker_status()
    # The worker side: queue, job, retry, in-progress, result and health-check keys.
    test_queue = JobQueue(settings.redis_url.get_secret_value(), queue_name=f"{prefix}:queue")
    await test_queue.open()
    try:
        await test_queue.enqueue(
            "test_flaky", org_id=None, token=prefix, failures=1, _job_id=f"{prefix}:keys"
        )
    finally:
        await test_queue.close()
    await _run(_worker(settings, prefix, [flaky]))
    # `crm enqueue` against the real queue name.
    try:
        assert (
            await asyncio.to_thread(cli.main, ["enqueue", "heartbeat", "--job-id", f"{prefix}:cli"])
            == 0
        )
        assert "enqueued heartbeat" in capsys.readouterr().out
        created = await _keys(redis) - before
    finally:
        await redis.zrem(QUEUE_NAME, f"{prefix}:cli")

    assert f"{ARQ_KEY_PREFIX}result:{prefix}:keys" in created
    assert f"{ARQ_KEY_PREFIX}job:{prefix}:cli" in created
    assert {k for k in created if not k.startswith(KEY_PREFIX)} == set()


async def test_cli_enqueue_heartbeat_dedups_by_job_id(
    redis: Redis, prefix: str, capsys: pytest.CaptureFixture[str]
) -> None:
    job_id = f"{prefix}:cli-dedup"
    try:
        assert await asyncio.to_thread(cli.main, ["enqueue", "heartbeat", "--job-id", job_id]) == 0
        assert await asyncio.to_thread(cli.main, ["enqueue", "heartbeat", "--job-id", job_id]) == 0
        out = capsys.readouterr().out
        assert f"enqueued heartbeat as {job_id}" in out
        assert "already queued" in out
        assert await redis.zscore(QUEUE_NAME, job_id) is not None
    finally:
        await redis.zrem(QUEUE_NAME, job_id)


async def test_cli_enqueue_exits_1_when_redis_is_down(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("REDIS_URL", "redis://127.0.0.1:1/0")
    get_settings.cache_clear()

    assert await asyncio.to_thread(cli.main, ["enqueue", "heartbeat"]) == 1
    assert "Redis unavailable" in capsys.readouterr().err


async def test_worker_refuses_to_start_with_unsafe_role(
    unsafe_role_url: str,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    prefix: str,
) -> None:
    monkeypatch.setenv("DATABASE_URL", unsafe_role_url)
    get_settings.cache_clear()
    worker = _worker(get_settings(), prefix, [heartbeat])

    with pytest.raises(UnsafeDatabaseRole):
        await _run(worker)


async def test_worker_starts_with_app_role_and_writes_heartbeat(
    settings: Settings, redis: Redis, prefix: str
) -> None:
    worker = build_worker(
        settings,
        queue_name=f"{prefix}:queue",
        ctx={HEARTBEAT_KEY_CTX_KEY: f"{prefix}:heartbeat"},
        burst=True,
        poll_delay=0.02,
        handle_signals=False,
    )

    # The real registry, including the heartbeat cron job with run_at_startup.
    await _run(worker)

    beat = await redis.get(f"{prefix}:heartbeat")
    assert beat is not None
    assert abs(float(beat) - clock.now().timestamp()) < 60
    assert 0 < await redis.ttl(f"{prefix}:heartbeat") <= 600


# --- cleanup_auth -------------------------------------------------------------------


TABLE_RULE_COLUMNS = {
    "oauth_states": "expires_at",
    "auth_login_failures": "created_at",
    "auth_login_locks": "updated_at",
}


@pytest.fixture
async def auth_schema(owner_conn: AppConnection) -> AsyncIterator[str]:
    """A scratch schema with the table-rule tables (#7 creates the real `oauth_states`)."""
    schema = f"cleanup_{uuid.uuid4().hex[:8]}"
    ident = sql.Identifier(schema)
    await owner_conn.execute(sql.SQL("create schema {}").format(ident))
    try:
        for table, column in TABLE_RULE_COLUMNS.items():
            await owner_conn.execute(
                sql.SQL("create table {} (label text not null, {} timestamptz not null)").format(
                    sql.Identifier(schema, table), sql.Identifier(column)
                )
            )
        await owner_conn.execute(sql.SQL("grant usage on schema {} to crm_app").format(ident))
        await owner_conn.execute(
            sql.SQL("grant select, delete on all tables in schema {} to crm_app").format(ident)
        )
        yield schema
    finally:
        await owner_conn.execute(sql.SQL("drop schema {} cascade").format(ident))


@pytest.fixture
async def app_db(settings: Settings) -> AsyncIterator[Database]:
    db = Database(settings.database_url.get_secret_value())
    await db.open()
    try:
        yield db
    finally:
        await db.close()


@pytest.fixture
async def sessions(owner_conn: AppConnection) -> AsyncIterator[dict[str, uuid.UUID]]:
    """A fictional user with sessions that expired 31 and 29 days ago, and an active one."""
    now = clock.now()
    cur = await owner_conn.execute(
        "insert into users (email, display_name) values (%s, 'Testa Rensning') returning id",
        (f"cleanup-{uuid.uuid4().hex[:8]}@example.test",),
    )
    user = await cur.fetchone()
    assert user is not None
    ids: dict[str, uuid.UUID] = {}
    for label, expires in {
        "expired-31d": now - timedelta(days=31),
        "expired-29d": now - timedelta(days=29),
        "expired-1d": now - timedelta(days=1),
        "active": now + timedelta(days=1),
    }.items():
        cur = await owner_conn.execute(
            "insert into user_sessions (user_id, token_hash, auth_method, expires_at)"
            " values (%s, %s, 'password', %s) returning id",
            (user["id"], uuid.uuid4().bytes, expires),
        )
        row = await cur.fetchone()
        assert row is not None
        ids[label] = row["id"]
    yield ids
    await owner_conn.execute("delete from user_sessions where user_id = %s", (user["id"],))
    await owner_conn.execute("delete from users where id = %s", (user["id"],))


async def _labels(conn: AppConnection, schema: str, table: str) -> list[str]:
    cur = await conn.execute(
        sql.SQL("select label from {} order by label").format(sql.Identifier(schema, table))
    )
    return [row["label"] for row in await cur.fetchall()]


async def _remaining(conn: AppConnection, ids: dict[str, uuid.UUID]) -> list[str]:
    cur = await conn.execute(
        "select id from user_sessions where id = any(%s)", (list(ids.values()),)
    )
    left = {row["id"] for row in await cur.fetchall()}
    return sorted(label for label, id_ in ids.items() if id_ in left)


async def test_cleanup_auth_deletes_only_expired_rows(
    app_db: Database, owner_conn: AppConnection, auth_schema: str
) -> None:
    now = clock.now()
    rows = {
        "oauth_states": [
            ("expired", now - timedelta(seconds=1)),
            ("valid", now + timedelta(minutes=5)),
        ],
        "auth_login_failures": [
            ("old", now - timedelta(hours=24, seconds=1)),
            ("recent", now - timedelta(hours=23)),
        ],
        "auth_login_locks": [
            ("ended", now - timedelta(hours=25)),
            ("recent", now - timedelta(hours=1)),
        ],
    }
    for table, values in rows.items():
        for label, at in values:
            await owner_conn.execute(
                sql.SQL("insert into {} values (%s, %s)").format(
                    sql.Identifier(auth_schema, table)
                ),
                (label, at),
            )

    with clock.freeze(now):
        first = await purge_expired(app_db, clock.now(), schema=auth_schema)
        second = await purge_expired(app_db, clock.now(), schema=auth_schema)

    assert (first["oauth_states"], first["auth_login_failures"]) == (1, 1)
    assert (second["oauth_states"], second["auth_login_failures"]) == (0, 0)
    assert await _labels(owner_conn, auth_schema, "oauth_states") == ["valid"]
    assert await _labels(owner_conn, auth_schema, "auth_login_failures") == ["recent"]
    assert (first["auth_login_locks"], second["auth_login_locks"]) == (1, 0)
    assert await _labels(owner_conn, auth_schema, "auth_login_locks") == ["recent"]


async def test_cleanup_auth_deletes_sessions_expired_over_30_days(
    app_db: Database, owner_conn: AppConnection, sessions: dict[str, uuid.UUID]
) -> None:
    first = await purge_expired(app_db, clock.now())
    second = await purge_expired(app_db, clock.now())

    assert first["user_sessions"] >= 1
    assert second["user_sessions"] == 0
    assert await _remaining(owner_conn, sessions) == ["active", "expired-1d", "expired-29d"]


async def test_purge_function_cannot_sign_anyone_out(
    app_conn: AppConnection, owner_conn: AppConnection, sessions: dict[str, uuid.UUID]
) -> None:
    # Whatever cut-off the app passes, sessions that expired within 30 days (or are still
    # active) stay; and the app role still cannot delete sessions directly (#8).
    await app_conn.execute("select purge_expired_sessions(now() + interval '10 years')")

    assert await _remaining(owner_conn, sessions) == ["active", "expired-1d", "expired-29d"]
    with pytest.raises(errors.InsufficientPrivilege):
        await app_conn.execute("delete from user_sessions")


async def test_cleanup_auth_job_skips_missing_tables(settings: Settings, prefix: str) -> None:
    # `oauth_states` does not exist until #7 lands: the job runs and skips it.
    queue = JobQueue(settings.redis_url.get_secret_value(), queue_name=f"{prefix}:queue")
    await queue.open()
    try:
        await queue.enqueue("cleanup_auth", org_id=None, _job_id=f"{prefix}:cleanup")
    finally:
        await queue.close()
    worker = _worker(settings, prefix, [cleanup_auth], auth_schema="no_such_schema")

    await _run(worker)

    assert (worker.jobs_complete, worker.jobs_failed) == (1, 0)
