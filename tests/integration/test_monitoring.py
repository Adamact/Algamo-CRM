"""Monitoring (#105): health with Redis, the 422 body without submitted values, cross-org
denials as security events, and per-job heartbeats."""

import logging
import uuid
from collections.abc import AsyncIterator
from datetime import timedelta

import httpx
import pytest
from fastapi import FastAPI

from crm.core import clock
from crm.core.config import get_settings
from crm.core.db import Database
from crm.ops.status import job_lines
from crm.worker.heartbeat import job_heartbeat
from crm.worker.queue import JobQueue

from .conftest import AppConnection, HarnessDatabase
from .tenancy import add_member, create_org, create_user, sign_in

pytestmark = pytest.mark.integration


async def test_health_is_ok_with_db_and_redis(client: httpx.AsyncClient) -> None:
    response = await client.get("/api/health")
    assert response.status_code == 200
    body = response.json()
    assert (body["status"], body["db"], body["redis"]) == ("ok", "ok", "ok")
    assert response.headers["cache-control"] == "no-store"
    assert set(body) == {"status", "version", "db", "redis", "worker"}


async def test_health_is_degraded_without_redis(app: FastAPI, client: httpx.AsyncClient) -> None:
    working = app.state.queue
    app.state.queue = JobQueue("redis://127.0.0.1:1/0")
    await app.state.queue.open()
    try:
        response = await client.get("/api/health")
    finally:
        await app.state.queue.close()
        app.state.queue = working
    assert response.status_code == 200
    assert (response.json()["status"], response.json()["redis"]) == ("degraded", "error")


async def test_health_is_503_without_the_database(app: FastAPI, client: httpx.AsyncClient) -> None:
    class DownDatabase:
        async def ping(self) -> bool:
            return False

    working = app.state.db
    app.state.db = DownDatabase()
    try:
        response = await client.get("/api/health")
    finally:
        app.state.db = working
    assert response.status_code == 503 and response.json()["db"] == "error"


async def test_a_422_has_locations_and_types_but_no_submitted_values(
    client: httpx.AsyncClient,
) -> None:
    submitted = "fiktivt-hemligt-varde@example.com"
    response = await client.post(
        "/api/auth/login", json={"email": submitted, "password": {"zzqq": "zzqq"}}
    )
    assert response.status_code == 422
    errors = response.json()["error"]["errors"]
    assert errors and all(set(e) == {"loc", "type"} for e in errors)
    assert ["body", "password"] in [e["loc"] for e in errors]
    assert submitted not in response.text and "zzqq" not in response.text


async def test_another_organizations_record_is_a_logged_404(
    client: httpx.AsyncClient,
    app_conn: AppConnection,
    owner_conn: AppConnection,
    caplog: pytest.LogCaptureFixture,
) -> None:
    slug_a = f"a-{uuid.uuid4().hex[:8]}"
    org_a = await create_org(owner_conn, "Övervakning A AB", slug_a)
    org_b = await create_org(owner_conn, "Övervakning B AB")
    user = await create_user(owner_conn)
    await add_member(owner_conn, org_a, user, role="admin")
    await sign_in(app_conn, client, user)

    caplog.set_level(logging.WARNING, logger="crm.security")
    # Organization B (an organization record) through A's timeline: 404.
    response = await client.get(f"/api/o/{slug_a}/timeline/organization/{org_b}")
    assert response.status_code == 404

    [record] = [r for r in caplog.records if r.getMessage() == "security.cross_org_denied"]
    assert record.route == "/api/o/{org_slug}/timeline/{entity_type}/{entity_id}"
    assert record.requested_ids == {"entity_id": str(org_b)}
    assert record.org_slug == slug_a


@pytest.fixture
async def db(test_database: HarnessDatabase) -> AsyncIterator[Database]:
    database = Database(test_database.app_url, max_size=2)
    await database.open()
    try:
        yield database
    finally:
        await database.close()


async def _row(owner_conn: AppConnection, name: str) -> dict:
    cur = await owner_conn.execute("select * from job_heartbeats where job_name = %s", (name,))
    row = await cur.fetchone()
    assert row is not None
    return row


async def test_a_heartbeat_job_records_success_failure_and_pings(
    db: Database, owner_conn: AppConnection, monkeypatch: pytest.MonkeyPatch
) -> None:
    name = f"test_{uuid.uuid4().hex[:8]}"
    pinged: list[str] = []
    http = httpx.AsyncClient(
        transport=httpx.MockTransport(lambda r: pinged.append(str(r.url)) or httpx.Response(200))
    )
    monkeypatch.setenv("HEARTBEAT_URLS", f'{{"{name}": "https://hc.example.test/ping/abc"}}')
    get_settings.cache_clear()
    ctx = {"db": db, "settings": get_settings(), "heartbeat_http": http}
    fail = {"now": False}

    @job_heartbeat(name, expected_interval_minutes=15)
    async def work(ctx: dict) -> str:
        if fail["now"]:
            raise TimeoutError("fiktiv timeout for anna@example.com")
        return "done"

    start = clock.now()
    with clock.freeze(start):
        assert await work(ctx) == "done"
    row = await _row(owner_conn, name)
    assert row["last_succeeded_at"] == start and row["expected_interval_minutes"] == 15
    assert pinged == ["https://hc.example.test/ping/abc"]

    fail["now"] = True
    with clock.freeze(start + timedelta(minutes=15)), pytest.raises(TimeoutError):
        await work(ctx)
    row = await _row(owner_conn, name)
    assert row["last_error_code"] == "TimeoutError"  # the class name, never the message
    assert len(pinged) == 1  # no ping for a failed run

    lines, warnings = job_lines([row], start + timedelta(minutes=16))
    assert lines[0].endswith("Fel")
    fail["now"] = False
    with clock.freeze(start + timedelta(minutes=20)):
        await work(ctx)
    late = await _row(owner_conn, name)
    assert late["last_error_code"] is None
    lines, warnings = job_lines([late], start + timedelta(minutes=20 + 31))
    assert lines[0].endswith("Försenad") and warnings
    await http.aclose()
