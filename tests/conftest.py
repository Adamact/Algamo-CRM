import asyncio
import os
import sys
import time
from collections import Counter
from collections.abc import AsyncIterator, Iterator

import httpx
import pytest

import ci_shards
from crm.core.config import Settings, get_settings
from crm.main import create_app
from crm.security.csrf import CSRF_HEADER

# Dummy, non-secret values so the app can start in tests. Real values live only in a
# local .env or on the server (see docs/secrets.md).
TEST_ENV = {
    "APP_ENV": "test",
    "APP_BASE_URL": "http://localhost:5173",
    "DATABASE_URL": "postgresql://crm_app:test@127.0.0.1:5437/crm_test",
    "MIGRATION_DATABASE_URL": "postgresql://crm_owner:test@127.0.0.1:5437/crm_test",
    "REDIS_URL": "redis://127.0.0.1:6380/15",
    "SESSION_SECRET": "test-session-secret-that-is-at-least-32-bytes-long",
    "ENABLE_TEST_LOGIN": "false",
    # Required in staging and production (#116); tests that switch APP_ENV keep it.
    # A repeated letter on purpose: not a secret, and nothing a secret scanner matches.
    "GDPR_SUPPRESSION_KEY": "k" * 40,
    "LOG_FORMAT": "json",
    "LOG_LEVEL": "INFO",
}

# Tests never read a developer's local .env.
Settings.model_config["env_file"] = None
for _key, _value in TEST_ENV.items():
    os.environ[_key] = _value
os.environ.pop("TOKEN_ENCRYPTION_KEYS", None)

# Tests run in Swedish local time so date logic is exercised across DST (see docs/testing.md).
os.environ["TZ"] = "Europe/Stockholm"
if hasattr(time, "tzset"):
    time.tzset()

# psycopg's async mode cannot use Windows' default ProactorEventLoop; pytest-asyncio
# creates its loops from the current policy.
if sys.platform == "win32":
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    """In a CI shard (#364), keep only this shard's integration test modules; see
    `ci_shards`. Unit tests are never sharded, and without the variables nothing changes."""
    shard = ci_shards.shard_from_env(os.environ)
    if shard is None:
        return
    index, total = shard

    def module(item: pytest.Item) -> str:
        return item.nodeid.split("::", 1)[0]

    integration = [item for item in items if item.get_closest_marker("integration")]
    plan = ci_shards.assign(Counter(module(item) for item in integration), total)
    dropped = [item for item in integration if plan[module(item)] != index]
    if dropped:
        config.hook.pytest_deselected(items=dropped)
        gone = set(map(id, dropped))
        items[:] = [item for item in items if id(item) not in gone]


@pytest.fixture(autouse=True)
def _fresh_settings(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Each test starts from TEST_ENV with an empty settings cache."""
    for key, value in TEST_ENV.items():
        monkeypatch.setenv(key, value)
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.fixture
async def client() -> AsyncIterator[httpx.AsyncClient]:
    """App without a database (the lifespan does not run). Integration tests override this
    with a client wired to the per-worker test database."""
    transport = httpx.ASGITransport(app=create_app())
    async with httpx.AsyncClient(
        headers=CSRF_HEADER, transport=transport, base_url="http://test"
    ) as c:
        yield c
