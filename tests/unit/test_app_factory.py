"""`create_app` builds the /api and /api/v1 routes once per process and shares them (#368)."""

import time

import httpx
import pytest
from fastapi import FastAPI, routing

from crm.core.config import get_settings
from crm.main import create_app


def _paths(app: FastAPI) -> set[str]:
    """Every endpoint's full path (included routers stay nested in `app.routes`)."""
    contexts = routing.iter_route_contexts(app.routes)
    return {route.path for route in contexts if hasattr(route, "dependant")}


async def test_a_second_app_reuses_the_routes_and_is_quick() -> None:
    create_app()
    started = time.perf_counter()
    first, second = create_app(), create_app()
    assert time.perf_counter() - started < 0.5  # building the routes takes about a second
    # Each app still has its own state and its own dependency overrides, and serves.
    assert first.state.db is not second.state.db
    assert first.dependency_overrides is not second.dependency_overrides
    for app in (first, second):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            assert (await client.get("/api/auth/options")).status_code == 200


def test_test_login_still_follows_the_settings_of_each_app(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The cache is keyed by the one setting that changes the routes. (Walking every route
    takes over a second, so this test walks only two apps.)"""
    without = create_app()
    monkeypatch.setenv("ENABLE_TEST_LOGIN", "true")
    get_settings.cache_clear()
    with_login = create_app()
    assert "/api/test/login" in _paths(with_login)
    assert "/api/test/login" not in _paths(without)
