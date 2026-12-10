"""Security headers on API responses and the session cookie flags (#103)."""

import httpx
import pytest
from fastapi import Response

from crm.auth import sessions
from crm.core.config import get_settings
from crm.main import create_app


async def _get(path: str) -> httpx.Response:
    transport = httpx.ASGITransport(app=create_app())
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        return await client.get(path)


@pytest.mark.parametrize("path", ["/api/health", "/api/auth/options", "/api/auth/session"])
async def test_api_json_responses_are_nosniff_and_not_cached(path: str) -> None:
    response = await _get(path)

    assert response.headers["content-type"].startswith("application/json")
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["cache-control"] == "no-store"


async def test_non_json_api_responses_get_nosniff_and_no_store() -> None:
    transport = httpx.ASGITransport(app=create_app())
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.post(
            "/api/csp-report", content=b"{}", headers={"content-type": "application/csp-report"}
        )
    assert response.status_code == 204
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["cache-control"] == "no-store"


def _cookie_for(monkeypatch: pytest.MonkeyPatch, env: dict[str, str]) -> str:
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    get_settings.cache_clear()
    response = Response()
    sessions.set_session_cookie(response, get_settings(), "token-value")
    return response.headers["set-cookie"]


def test_production_session_cookie_is_host_prefixed_secure_httponly_lax(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cookie = _cookie_for(
        monkeypatch,
        {
            "APP_ENV": "production",
            "APP_BASE_URL": "https://crm.example.test",
            "SESSION_SECRET": "a-production-like-session-secret-of-48-bytes-length",
            "LOG_FORMAT": "json",
            "ENABLE_TEST_LOGIN": "false",
        },
    )
    assert cookie.startswith("__Host-crm_session=")
    attributes = {part.strip().lower() for part in cookie.split(";")[1:]}
    assert {"httponly", "secure", "samesite=lax", "path=/"} <= attributes
    assert not any(a.startswith("domain=") for a in attributes)


def test_development_cookie_is_httponly_lax_without_secure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cookie = _cookie_for(monkeypatch, {"APP_ENV": "test"})
    attributes = {part.strip().lower() for part in cookie.split(";")[1:]}
    assert cookie.startswith("crm_session=")
    assert {"httponly", "samesite=lax", "path=/"} <= attributes
