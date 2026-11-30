"""`crm ops-check-isolation` against the real local Redis and Postgres (#106). There is no
ACL user here, so the Redis checks must report FAIL, and above all must not flush."""

import uuid

import pytest
from redis.asyncio import Redis

from crm.core.config import get_settings
from crm.ops.isolation import run_checks

from .conftest import HarnessDatabase

pytestmark = pytest.mark.integration


async def test_the_flushall_check_never_flushes(
    test_database: HarnessDatabase, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("DATABASE_URL", test_database.app_url)
    get_settings.cache_clear()
    settings = get_settings()
    redis = Redis.from_url(settings.redis_url.get_secret_value())
    key = f"crm:test:{uuid.uuid4().hex}"
    await redis.set(key, "still here", ex=60)
    try:
        checks = {c.name: c for c in await run_checks(settings)}

        assert await redis.get(key) == b"still here"
        assert checks["redis FLUSHALL is denied"].ok is False  # no ACL user locally
        assert checks["db role has no BYPASSRLS"].ok is True
        assert checks["db role is not a superuser"].ok is True
    finally:
        await redis.delete(key)
        await redis.aclose()
