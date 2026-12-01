from collections.abc import Awaitable, Callable

import httpx
import pytest
from fastapi import FastAPI

from crm import __version__
from crm.core.config import get_settings
from crm.core.db import Database
from crm.main import create_app
from crm.security.csrf import CSRF_HEADER

from .conftest import AppConnection

pytestmark = pytest.mark.integration


async def test_health_ok_with_database(client: httpx.AsyncClient) -> None:
    response = await client.get("/api/health")

    assert response.status_code == 200
    body = response.json()
    assert body.pop("worker") in {"ok", "stale", "unknown"}  # see test_worker.py
    assert body == {"status": "ok", "version": __version__, "db": "ok", "redis": "ok"}


async def test_health_503_when_database_unreachable(monkeypatch: pytest.MonkeyPatch) -> None:
    # Port 1 refuses connections: the API still starts and reports degraded.
    monkeypatch.setenv("DATABASE_URL", "postgresql://crm_app:crm_app@127.0.0.1:1/crm_test")
    get_settings.cache_clear()
    app = create_app()

    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
            headers=CSRF_HEADER, transport=transport, base_url="http://test"
        ) as c:
            response = await c.get("/api/health")

    assert response.status_code == 503
    body = response.json()
    assert body.pop("worker") in {"ok", "stale", "unknown"}
    assert body.pop("redis") in {"ok", "error"}
    assert body == {"status": "degraded", "version": __version__, "db": "error"}


async def test_transaction_helper_commits_and_rolls_back(
    app: FastAPI,
    owner_conn: AppConnection,
    truncate_all: Callable[[], Awaitable[None]],
) -> None:
    await owner_conn.execute("create table if not exists tx_probe (n int)")
    try:
        db: Database = app.state.db
        async with db.transaction() as conn:
            await conn.execute("insert into tx_probe values (1)")
        with pytest.raises(RuntimeError):
            async with db.transaction() as conn:
                await conn.execute("insert into tx_probe values (2)")
                raise RuntimeError("roll back")
        cur = await owner_conn.execute("select n from tx_probe order by n")
        assert [row["n"] for row in await cur.fetchall()] == [1]

        await truncate_all()
        cur = await owner_conn.execute("select count(*) as c from tx_probe")
        assert (await cur.fetchone()) == {"c": 0}
    finally:
        await owner_conn.execute("drop table tx_probe")
