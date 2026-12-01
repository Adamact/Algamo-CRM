"""The rate limiter against the real Redis (#109): exact counting under concurrency, per
user and per org independence, key hygiene, failing open, and the export audit."""

import asyncio
import json
import logging
import uuid
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from typing import Any

import httpx
import psycopg
import pytest
from fastapi import Depends, FastAPI
from psycopg.rows import dict_row
from redis.asyncio import Redis

from crm.core.config import get_settings
from crm.main import create_app
from crm.security.csrf import CSRF_HEADER
from crm.security.ratelimit import Limit, RateLimiter, rate_limit

from .conftest import ADMIN_URL, AppConnection, HarnessDatabase, url_for
from .tenancy import add_member, create_org, create_user, sign_in

pytestmark = pytest.mark.integration


def _redis_url() -> str:
    return get_settings().redis_url.get_secret_value()


@pytest.fixture
def namespace() -> str:
    return f"test-{uuid.uuid4().hex[:10]}"


@pytest.fixture
async def redis(namespace: str) -> AsyncIterator[Redis]:
    client = Redis.from_url(_redis_url())
    try:
        yield client
    finally:
        keys = [k async for k in client.scan_iter(match=f"crm:rl:{namespace}:*")]
        if keys:
            await client.delete(*keys)
        await client.aclose()


AppFactory = Callable[..., Any]


@pytest.fixture
def make_app(
    test_database: HarnessDatabase, monkeypatch: pytest.MonkeyPatch, namespace: str
) -> AppFactory:
    @asynccontextmanager
    async def factory(rate_limits: dict[str, Any] | None = None) -> AsyncIterator[FastAPI]:
        monkeypatch.setenv("DATABASE_URL", test_database.app_url)
        monkeypatch.setenv("RATE_LIMITS", json.dumps(rate_limits or {}))
        get_settings.cache_clear()
        application = create_app()
        application.state.rate_limit_namespace = namespace

        async def exported() -> dict[str, bool]:
            return {"ok": True}

        application.add_api_route(
            "/test-export", exported, dependencies=[Depends(rate_limit("export"))]
        )
        async with application.router.lifespan_context(application):
            yield application

    return factory


def _client(app: FastAPI) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://test",
        headers={**CSRF_HEADER, "Origin": app.state.settings.app_base_url},
    )


async def test_fifty_parallel_requests_allow_exactly_the_limit(
    namespace: str, redis: Redis
) -> None:
    limiter = RateLimiter(_redis_url(), namespace=namespace)
    try:
        limit = Limit(10, 60, "user")
        decisions = await asyncio.gather(
            *(limiter.hit("export", "user", "u-1", limit) for _ in range(50))
        )
    finally:
        await limiter.aclose()
    assert sum(d.allowed for d in decisions if d) == 10
    assert all(d and 0 < d.retry_after <= 60 for d in decisions)


async def test_users_are_limited_separately_and_get_retry_after(
    make_app: AppFactory,
    owner_conn: AppConnection,
    app_conn: AppConnection,
    redis: Redis,
    namespace: str,
) -> None:
    async with make_app({"api_default": {"limit": 5}}) as app:
        first, second = _client(app), _client(app)
        try:
            await sign_in(app_conn, first, await create_user(owner_conn))
            await sign_in(app_conn, second, await create_user(owner_conn))
            answers = [(await first.get("/api/auth/session")).status_code for _ in range(6)]
            assert answers == [200] * 5 + [429]
            refused = await first.get("/api/auth/session")
            assert refused.json()["error"]["code"] == "rate_limited"
            assert int(refused.headers["retry-after"]) >= 1
            assert refused.json()["error"]["retry_after"] >= 1
            assert (await second.get("/api/auth/session")).status_code == 200
        finally:
            await first.aclose()
            await second.aclose()

    keys = [k.decode() async for k in redis.scan_iter(match=f"crm:rl:{namespace}:*")]
    assert keys and all(k.startswith("crm:rl:") for k in keys)
    assert not any("127.0.0.1" in k or "@" in k for k in keys)


async def test_org_buckets_count_every_member_together(
    make_app: AppFactory, owner_conn: AppConnection, app_conn: AppConnection, redis: Redis
) -> None:
    a_slug, b_slug = f"a-{uuid.uuid4().hex[:8]}", f"b-{uuid.uuid4().hex[:8]}"
    org_a, org_b = (
        await create_org(owner_conn, "Exempel A AB", a_slug),
        await create_org(owner_conn, "Exempel B AB", b_slug),
    )
    admins = {name: await create_user(owner_conn) for name in ("a1", "a2", "b1")}
    await add_member(owner_conn, org_a, admins["a1"], role="admin")
    await add_member(owner_conn, org_a, admins["a2"], role="admin")
    await add_member(owner_conn, org_b, admins["b1"], role="admin")

    async with make_app({"invite_create": {"limit": 2}}) as app:
        clients = {name: _client(app) for name in admins}
        try:
            for name, user in admins.items():
                await sign_in(app_conn, clients[name], user)

            async def invite(name: str, slug: str) -> int:
                response = await clients[name].post(
                    f"/api/o/{slug}/invitations",
                    json={"email": f"ny-{uuid.uuid4().hex[:6]}@example.com", "role": "member"},
                )
                return response.status_code

            assert await invite("a1", a_slug) == 200
            assert await invite("a2", a_slug) == 200
            # The organization's third invitation this hour, whoever sends it.
            assert await invite("a1", a_slug) == 429
            assert await invite("a2", a_slug) == 429
            assert await invite("b1", b_slug) == 200
        finally:
            for client in clients.values():
                await client.aclose()


async def test_redis_down_fails_open_and_logs(
    make_app: AppFactory,
    owner_conn: AppConnection,
    app_conn: AppConnection,
    caplog: pytest.LogCaptureFixture,
) -> None:
    async with make_app({"api_default": {"limit": 1}}) as app:
        app.state.rate_limiter = RateLimiter("redis://127.0.0.1:1/0")
        client = _client(app)
        try:
            await sign_in(app_conn, client, await create_user(owner_conn))
            caplog.set_level(logging.WARNING, logger="crm.ratelimit")
            for _ in range(3):
                assert (await client.get("/api/auth/session")).status_code == 200
        finally:
            await client.aclose()
    assert "ratelimit_unavailable" in caplog.text


async def test_repeated_export_refusals_write_one_audit_row(
    make_app: AppFactory,
    owner_conn: AppConnection,
    app_conn: AppConnection,
    redis: Redis,
    test_database: HarnessDatabase,
    caplog: pytest.LogCaptureFixture,
) -> None:
    async with make_app({"export": {"limit": 1}}) as app:
        client = _client(app)
        user = await create_user(owner_conn)
        try:
            await sign_in(app_conn, client, user)
            caplog.set_level(logging.WARNING, logger="crm.ratelimit")
            answers = [(await client.get("/test-export")).status_code for _ in range(5)]
        finally:
            await client.aclose()
    assert answers == [200, 429, 429, 429, 429]
    assert caplog.text.count("rate_limited") >= 4

    with psycopg.connect(url_for(ADMIN_URL, test_database.name), row_factory=dict_row) as conn:
        rows = conn.execute(
            "select metadata, outcome from audit_log where organization_id is null"
            " and action = 'security.export_rate_limited'"
        ).fetchall()
    assert rows == [
        {"metadata": {"user_id": str(user), "bucket": "export", "hits": 3}, "outcome": "denied"}
    ]
