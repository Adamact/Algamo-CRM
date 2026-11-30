"""Password login, sessions, revocation, expiry and throttling against a real database."""

import json
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from datetime import UTC, datetime, timedelta

import httpx
import psycopg
import pytest
from argon2 import PasswordHasher
from fastapi import FastAPI

from crm.auth import sessions, users
from crm.core import clock

from .conftest import AppConnection

pytestmark = pytest.mark.integration

PASSWORD = "korrekt hästbatteri häftklammer"  # noqa: S105 - fictional test password
NEW_PASSWORD = "ett helt nytt lösenord"  # noqa: S105 - fictional test password
COOKIE = "crm_session"  # APP_ENV=test


@pytest.fixture(autouse=True)
async def _clean(truncate_all: Callable[[], Awaitable[None]]) -> AsyncIterator[None]:
    # Throttling counts failures per IP across tests; every test starts from empty tables.
    await truncate_all()
    yield


def _email() -> str:
    return f"user-{uuid.uuid4().hex[:8]}@example.com"


async def _create(conn: AppConnection, email: str, password: str | None = PASSWORD) -> users.User:
    return await users.create_user(
        conn, email=email, display_name="Anna Berg", password=password, actor="test"
    )


async def _login(client: httpx.AsyncClient, email: str, password: str = PASSWORD) -> httpx.Response:
    return await client.post("/api/auth/login", json={"email": email, "password": password})


async def test_login_sets_session_cookie_and_session_returns_the_user(
    client: httpx.AsyncClient, app_conn: AppConnection
) -> None:
    email = _email()
    user = await _create(app_conn, email)

    response = await _login(client, email.upper())

    assert response.status_code == 204
    set_cookie = response.headers["set-cookie"]
    assert set_cookie.startswith(f"{COOKIE}=")
    assert "HttpOnly" in set_cookie
    assert "SameSite=lax" in set_cookie
    session = await client.get("/api/auth/session")
    assert session.status_code == 200
    assert session.json() == {
        "user": {
            "id": str(user.id),
            "email": email,
            "display_name": "Anna Berg",
            "locale": "sv",
        },
        "app_env": "test",
        "is_platform_admin": False,
    }


async def test_only_the_token_hash_is_stored(
    client: httpx.AsyncClient, app_conn: AppConnection
) -> None:
    email = _email()
    await _create(app_conn, email)
    await _login(client, email)
    token = client.cookies[COOKIE]

    cur = await app_conn.execute("select token_hash, auth_method, user_agent from user_sessions")
    [row] = await cur.fetchall()

    assert bytes(row["token_hash"]) == sessions.hash_token(token)
    assert row["auth_method"] == "password"
    dump = await app_conn.execute("select row_to_json(s)::text as j from user_sessions s")
    assert token not in (await dump.fetchone() or {"j": ""})["j"]


@pytest.mark.parametrize("case", ["wrong_password", "unknown_email", "microsoft_only"])
async def test_failed_logins_are_indistinguishable(
    client: httpx.AsyncClient, app_conn: AppConnection, case: str
) -> None:
    email = _email()
    if case != "unknown_email":
        await _create(app_conn, email, password=None if case == "microsoft_only" else PASSWORD)
    password = "fel lösenord helt klart" if case == "wrong_password" else PASSWORD

    response = await _login(client, email, password)

    assert response.status_code == 401
    assert response.json()["error"]["code"] == "invalid_credentials"
    assert "set-cookie" not in response.headers


async def test_inactive_user_cannot_log_in(
    client: httpx.AsyncClient, app_conn: AppConnection
) -> None:
    email = _email()
    await _create(app_conn, email)
    await users.deactivate_user(app_conn, email=email, actor="test")

    response = await _login(client, email)

    assert response.status_code == 401
    assert response.json()["error"]["code"] == "invalid_credentials"


async def test_eleventh_failure_for_one_email_is_throttled(
    client: httpx.AsyncClient, app_conn: AppConnection
) -> None:
    email = _email()
    await _create(app_conn, email)

    for _ in range(10):
        assert (await _login(client, email, "fel lösenord helt klart")).status_code == 401

    # Throttled even with the right password, until the window passes.
    throttled = await _login(client, email)
    assert throttled.status_code == 429
    assert throttled.json()["error"]["code"] == "rate_limited"

    with clock.freeze(datetime.now(UTC) + timedelta(minutes=16)):
        assert (await _login(client, email)).status_code == 204


async def test_thirty_failures_from_one_ip_throttle_every_email(
    client: httpx.AsyncClient, app_conn: AppConnection
) -> None:
    email = _email()
    await _create(app_conn, email)

    for _ in range(30):
        await _login(client, _email(), "fel lösenord helt klart")

    assert (await _login(client, email)).status_code == 429


async def test_failures_store_no_plaintext_email(
    client: httpx.AsyncClient, app_conn: AppConnection
) -> None:
    email = _email()
    await _login(client, email, "fel lösenord helt klart")

    cur = await app_conn.execute("select row_to_json(f)::text as j from auth_login_failures f")
    [row] = await cur.fetchall()
    assert email not in row["j"]
    assert "127.0.0.1" not in row["j"]


async def test_every_login_issues_a_new_token_and_logout_revokes_it(
    client: httpx.AsyncClient, app_conn: AppConnection
) -> None:
    email = _email()
    await _create(app_conn, email)
    await _login(client, email)
    first = client.cookies[COOKIE]
    await _login(client, email)
    second = client.cookies[COOKIE]
    assert first != second

    logout = await client.post("/api/auth/logout")
    assert logout.status_code == 204
    assert (
        f'{COOKIE}=""' in logout.headers["set-cookie"]
        or "Max-Age=0" in (logout.headers["set-cookie"])
    )

    # Replaying the old cookie after logout is refused.
    client.cookies.set(COOKIE, second)
    assert (await client.get("/api/auth/session")).status_code == 401
    # The first session was never logged out, so it still works.
    client.cookies.set(COOKIE, first)
    assert (await client.get("/api/auth/session")).status_code == 200


async def test_revoke_user_sessions_ends_every_session(
    client: httpx.AsyncClient, app_conn: AppConnection
) -> None:
    email = _email()
    user = await _create(app_conn, email)
    await _login(client, email)

    assert await sessions.revoke_user_sessions(app_conn, user.id) == 1

    assert (await client.get("/api/auth/session")).status_code == 401


async def test_deactivation_ends_access_on_the_next_request(
    client: httpx.AsyncClient, app_conn: AppConnection
) -> None:
    email = _email()
    await _create(app_conn, email)
    await _login(client, email)
    assert (await client.get("/api/auth/session")).status_code == 200

    await users.deactivate_user(app_conn, email=email, actor="test")

    assert (await client.get("/api/auth/session")).status_code == 401


async def test_password_change_signs_out_existing_sessions(
    client: httpx.AsyncClient, app_conn: AppConnection
) -> None:
    email = _email()
    await _create(app_conn, email)
    await _login(client, email)

    await users.set_password(app_conn, email=email, password=NEW_PASSWORD, actor="t")

    assert (await client.get("/api/auth/session")).status_code == 401
    assert (await _login(client, email)).status_code == 401
    assert (await _login(client, email, NEW_PASSWORD)).status_code == 204


async def test_session_expires_after_30_days_even_when_active(
    client: httpx.AsyncClient, app_conn: AppConnection
) -> None:
    email = _email()
    await _create(app_conn, email)
    start = datetime(2026, 3, 1, 9, 0, tzinfo=UTC)
    with clock.freeze(start):
        await _login(client, email)

    # Active every 6 days, so never idle for 7.
    for day in range(6, 30, 6):
        with clock.freeze(start + timedelta(days=day)):
            assert (await client.get("/api/auth/session")).status_code == 200

    with clock.freeze(start + timedelta(days=30, seconds=1)):
        assert (await client.get("/api/auth/session")).status_code == 401


async def test_session_expires_after_7_idle_days(
    client: httpx.AsyncClient, app_conn: AppConnection
) -> None:
    email = _email()
    await _create(app_conn, email)
    start = datetime(2026, 3, 1, 9, 0, tzinfo=UTC)
    with clock.freeze(start):
        await _login(client, email)

    with clock.freeze(start + timedelta(days=6, hours=23)):
        assert (await client.get("/api/auth/session")).status_code == 200
    with clock.freeze(start + timedelta(days=13, hours=23, minutes=1)):
        assert (await client.get("/api/auth/session")).status_code == 401


async def test_last_seen_is_written_at_most_every_five_minutes(
    client: httpx.AsyncClient, app_conn: AppConnection
) -> None:
    email = _email()
    await _create(app_conn, email)
    start = datetime(2026, 3, 1, 9, 0, tzinfo=UTC)
    with clock.freeze(start):
        await _login(client, email)

    async def last_seen() -> datetime:
        cur = await app_conn.execute("select last_seen_at from user_sessions")
        row = await cur.fetchone()
        assert row is not None
        value: datetime = row["last_seen_at"]
        return value

    with clock.freeze(start + timedelta(minutes=4)):
        await client.get("/api/auth/session")
    assert await last_seen() == start
    with clock.freeze(start + timedelta(minutes=6)):
        await client.get("/api/auth/session")
    assert await last_seen() == start + timedelta(minutes=6)


async def test_old_argon2_parameters_are_upgraded_on_login(
    client: httpx.AsyncClient, app_conn: AppConnection, owner_conn: AppConnection
) -> None:
    email = _email()
    user = await _create(app_conn, email)
    weak = PasswordHasher(time_cost=1, memory_cost=8, parallelism=1).hash(PASSWORD)
    await owner_conn.execute("update users set password_hash = %s where id = %s", (weak, user.id))

    assert (await _login(client, email)).status_code == 204

    cur = await app_conn.execute("select password_hash from users where id = %s", (user.id,))
    row = await cur.fetchone()
    assert row is not None
    assert row["password_hash"] != weak
    assert (await _login(client, email)).status_code == 204


async def test_runtime_role_cannot_delete_users_or_sessions(
    app_conn: AppConnection,
) -> None:
    await _create(app_conn, _email())

    for table in ("users", "user_sessions"):
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            await app_conn.execute(f"delete from {table}")  # noqa: S608 - fixed table names


async def test_duplicate_email_is_rejected_case_insensitively(app_conn: AppConnection) -> None:
    email = _email()
    await _create(app_conn, email)

    with pytest.raises(users.UserExistsError):
        await _create(app_conn, f"  {email.upper()} ")


async def test_auth_events_are_logged_without_email(
    app: FastAPI,
    client: httpx.AsyncClient,
    app_conn: AppConnection,
    capsys: pytest.CaptureFixture[str],
) -> None:
    email = _email()
    user = await _create(app_conn, email)
    await _login(client, email, "fel lösenord helt klart")
    await _login(client, email)
    await client.post("/api/auth/logout")

    out = capsys.readouterr().out
    lines = [json.loads(line) for line in out.splitlines() if line.startswith("{")]
    events = [line for line in lines if line.get("logger") == "crm.auth"]

    assert [e["event"] for e in events] == [
        "auth.user_created",
        "auth.sign_in_denied",
        "auth.sign_in",
        "auth.sign_out",
    ]
    assert all(e["subject_user_id"] == str(user.id) for e in events)
    assert events[1]["reason"] == "wrong_password"
    assert email not in out
    assert email.split("@")[0] not in out
