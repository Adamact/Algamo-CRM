"""Auth behaviour that needs no database: CSRF Origin check, cookie attributes, which
routes exist, and the 401 for anonymous requests."""

import httpx
import pytest
from pydantic import SecretStr
from starlette.requests import Request
from starlette.responses import Response

from crm.api import test_login
from crm.auth import sessions
from crm.core.config import load_settings
from crm.main import create_app
from crm.security.csrf import CSRF_HEADER

ORIGIN = "http://localhost:5173"  # APP_BASE_URL in tests/conftest.py


async def _request(method: str, path: str, **kwargs: object) -> httpx.Response:
    transport = httpx.ASGITransport(app=create_app())
    async with httpx.AsyncClient(
        headers=CSRF_HEADER, transport=transport, base_url="http://test"
    ) as c:
        return await c.request(method, path, **kwargs)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    "headers",
    [
        {"Origin": "https://evil.example"},
        {"Origin": "http://localhost:5174"},
        {"Referer": "https://evil.example/login"},
        {},
    ],
)
async def test_post_without_own_origin_is_refused(headers: dict[str, str]) -> None:
    response = await _request("POST", "/api/auth/login", json={}, headers=headers)

    assert response.status_code == 403
    assert response.json()["error"]["code"] == "csrf_failed"
    assert response.headers["x-request-id"]


@pytest.mark.parametrize("headers", [{"Origin": ORIGIN}, {"Referer": f"{ORIGIN}/login"}])
async def test_post_with_own_origin_passes_the_check(headers: dict[str, str]) -> None:
    # Gets past the Origin check to body validation (no database needed for that).
    response = await _request("POST", "/api/auth/login", json={}, headers=headers)

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "validation_error"


async def test_get_needs_no_origin() -> None:
    response = await _request("GET", "/api/auth/options")

    assert response.status_code == 200
    assert response.json() == {
        "app_env": "test",
        "test_login": False,
        "microsoft": False,
        "google": False,
    }


async def test_anonymous_session_is_401() -> None:
    response = await _request("GET", "/api/auth/session")

    assert response.status_code == 401
    assert response.json()["error"]["code"] == "unauthorized"


async def test_validation_errors_do_not_echo_the_password() -> None:
    response = await _request(
        "POST",
        "/api/auth/login",
        json={"email": "", "password": "hunter2-secret-value"},
        headers={"Origin": ORIGIN},
    )

    assert response.status_code == 422
    assert "hunter2" not in response.text


async def test_test_login_route_is_missing_when_disabled() -> None:
    response = await _request(
        "POST", "/api/test/login", json={"email": "a@example.com"}, headers={"Origin": ORIGIN}
    )

    assert response.status_code == 404


@pytest.mark.parametrize("app_env", ["development", "test", "staging"])
async def test_test_login_is_offered_only_when_enabled(
    monkeypatch: pytest.MonkeyPatch, app_env: str
) -> None:
    monkeypatch.setenv("APP_ENV", app_env)
    monkeypatch.setenv("ENABLE_TEST_LOGIN", "true")

    response = await _request("GET", "/api/auth/options")

    assert response.json() == {
        "app_env": app_env,
        "test_login": True,
        "microsoft": False,
        "google": False,
    }


@pytest.mark.parametrize(
    ("secret", "headers"),
    [
        (None, {}),
        (None, {"X-CRM-Staging-Gate": ""}),
        ("g" * 64, {}),
        ("g" * 64, {"X-CRM-Staging-Gate": "wrong"}),
        ("g" * 64, {"X-CRM-Staging-Gate": "g" * 63}),
    ],
)
async def test_staging_test_login_needs_the_gate_nginx_adds_behind_basic_auth(
    monkeypatch: pytest.MonkeyPatch, secret: str | None, headers: dict[str, str]
) -> None:
    """A process on the server calling uvicorn on 127.0.0.1 skips nginx's basic auth: it
    has no gate header, so it cannot sign in as a seeded user (security review 2026-12-12)."""
    monkeypatch.setenv("APP_ENV", "staging")
    monkeypatch.setenv("ENABLE_TEST_LOGIN", "true")
    if secret is not None:
        monkeypatch.setenv("STAGING_GATE_SECRET", secret)

    response = await _request(
        "POST",
        "/api/test/login",
        json={"email": "a@example.com"},
        headers={"Origin": ORIGIN, **headers},
    )

    assert response.status_code == 403
    assert response.json()["error"]["code"] == "forbidden"


@pytest.mark.parametrize(
    ("app_env", "secret", "presented", "passes"),
    [
        ("staging", "g" * 64, "g" * 64, True),
        ("staging", "g" * 64, "h" * 64, False),
        ("staging", None, "", False),
        ("development", None, None, True),
        ("test", None, None, True),
    ],
)
def test_staging_gate(
    app_env: str, secret: str | None, presented: str | None, passes: bool
) -> None:
    settings = load_settings(env_file=None).model_copy(
        update={
            "app_env": app_env,
            "staging_gate_secret": SecretStr(secret) if secret is not None else None,
        }
    )
    raw = [] if presented is None else [(b"x-crm-staging-gate", presented.encode())]
    request = Request({"type": "http", "headers": raw})

    assert test_login.passed_staging_gate(request, settings) is passes


def _cookie_header(**env: str) -> str:
    settings = load_settings(env_file=None)
    if env:
        settings = settings.model_copy(update=env)
    response = Response()
    sessions.set_session_cookie(response, settings, "tok")
    return response.headers["set-cookie"]


def test_development_cookie_is_httponly_lax_without_secure() -> None:
    header = _cookie_header()

    assert header.startswith("crm_session=tok;")
    assert "HttpOnly" in header
    assert "SameSite=lax" in header
    assert "Path=/" in header
    assert "Secure" not in header


@pytest.mark.parametrize("app_env", ["staging", "production"])
def test_deployed_cookie_is_host_prefixed_and_secure(app_env: str) -> None:
    header = _cookie_header(app_env=app_env)

    assert header.startswith("__Host-crm_session=tok;")
    assert "Secure" in header
    assert "HttpOnly" in header
    assert "SameSite=lax" in header
    assert "Path=/" in header
    assert "Domain" not in header


def test_token_hash_is_sha256_and_not_the_token() -> None:
    digest = sessions.hash_token("abc")

    assert len(digest) == 32
    assert b"abc" not in digest
