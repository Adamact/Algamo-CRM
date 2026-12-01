"""Hardened login throttle (#107): progressive account lockout, unknown addresses treated
alike, a generous per-IP-prefix limit, and audit rows without PII."""

import time
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from datetime import UTC, datetime, timedelta

import httpx
import psycopg
import pytest

from crm.auth import throttle, users
from crm.core import clock

from .conftest import AppConnection

pytestmark = pytest.mark.integration

PASSWORD = "korrekt hästbatteri häftklammer"  # noqa: S105 - fictional test password
WRONG = "fel lösenord helt klart"


@pytest.fixture(autouse=True)
async def _clean(truncate_all: Callable[[], Awaitable[None]]) -> AsyncIterator[None]:
    await truncate_all()
    yield


def _email() -> str:
    return f"user-{uuid.uuid4().hex[:8]}@example.com"


async def _create(conn: AppConnection, email: str) -> users.User:
    return await users.create_user(
        conn, email=email, display_name="Anna Berg", password=PASSWORD, actor="test"
    )


async def _login(client: httpx.AsyncClient, email: str, password: str = PASSWORD) -> httpx.Response:
    return await client.post("/api/auth/login", json={"email": email, "password": password})


def _platform_audit(
    admin_conn: psycopg.Connection,  # type: ignore[type-arg]
    database: str,
    action: str,
) -> list[dict]:  # type: ignore[type-arg]
    """Platform rows are invisible to crm_app and crm_owner (RLS): read them as superuser."""
    from psycopg.rows import dict_row

    from .conftest import ADMIN_URL, url_for

    with psycopg.connect(url_for(ADMIN_URL, database), row_factory=dict_row) as conn:
        return conn.execute(
            "select metadata, ip_truncated::text as ip, actor_type, outcome from audit_log"
            " where organization_id is null and action = %s order by occurred_at",
            (action,),
        ).fetchall()


async def test_five_failures_lock_the_account_with_doubling_lockouts(
    client: httpx.AsyncClient, app_conn: AppConnection
) -> None:
    email = _email()
    await _create(app_conn, email)
    start = datetime.now(UTC)

    with clock.freeze(start):
        for _ in range(4):
            assert (await _login(client, email, WRONG)).status_code == 401
        fifth = await _login(client, email, WRONG)
        assert fifth.status_code == 429
        assert fifth.json()["error"]["code"] == "login_locked"
        assert fifth.json()["error"]["retry_after_minutes"] == 15
        # Locked even with the right password.
        assert (await _login(client, email)).status_code == 429

    # The lock ends after 15 minutes; five more failures lock for 30.
    with clock.freeze(start + timedelta(minutes=16)):
        for _ in range(4):
            assert (await _login(client, email, WRONG)).status_code == 401
        second = await _login(client, email, WRONG)
        assert second.json()["error"]["retry_after_minutes"] == 30

    with clock.freeze(start + timedelta(minutes=40)):
        assert (await _login(client, email)).status_code == 429
    with clock.freeze(start + timedelta(minutes=47)):
        # A success clears the failures and the lockout history.
        assert (await _login(client, email)).status_code == 204
        cur = await app_conn.execute("select count(*) as n from auth_login_locks")
        assert (await cur.fetchone())["n"] == 0


def test_lock_durations_double_up_to_four_hours() -> None:
    assert [throttle.lock_duration(n) for n in range(1, 7)] == [
        timedelta(minutes=15),
        timedelta(minutes=30),
        timedelta(hours=1),
        timedelta(hours=2),
        timedelta(hours=4),
        timedelta(hours=4),
    ]


async def test_unknown_addresses_get_the_same_answers_and_timing_class(
    client: httpx.AsyncClient, app_conn: AppConnection
) -> None:
    known = _email()
    await _create(app_conn, known)
    unknown = _email()

    async def responses(email: str) -> list[tuple[int, str, float]]:
        out = []
        for _ in range(6):
            began = time.perf_counter()
            response = await _login(client, email, WRONG)
            out.append(
                (
                    response.status_code,
                    response.json()["error"]["code"],
                    time.perf_counter() - began,
                )
            )
        return out

    known_answers = await responses(known)
    unknown_answers = await responses(unknown)
    assert [(s, c) for s, c, _ in known_answers] == [(s, c) for s, c, _ in unknown_answers]
    assert [c for _, c, _ in known_answers] == ["invalid_credentials"] * 4 + ["login_locked"] * 2
    # Wrong-password answers for unknown addresses also run argon2 (a dummy hash): the
    # same timing class, far above the locked answers that skip it.
    slow_known = min(t for _, c, t in known_answers if c == "invalid_credentials")
    slow_unknown = min(t for _, c, t in unknown_answers if c == "invalid_credentials")
    assert slow_unknown > slow_known / 4


async def test_fifty_accounts_behind_one_nat_are_not_blocked_by_the_ip_limit(
    client: httpx.AsyncClient, app_conn: AppConnection
) -> None:
    for _ in range(50):
        assert (await _login(client, _email(), WRONG)).status_code == 401

    # The 51st attempt from the same prefix is refused, whoever it is.
    email = _email()
    await _create(app_conn, email)
    blocked = await _login(client, email)
    assert blocked.status_code == 429
    assert blocked.json()["error"]["code"] == "login_locked"


async def test_throttle_rows_and_audit_hold_no_plain_email_or_ip(
    client: httpx.AsyncClient,
    app_conn: AppConnection,
    admin_conn: psycopg.Connection,  # type: ignore[type-arg]
    test_database: object,
) -> None:
    email = _email()
    for _ in range(5):
        await _login(client, email, WRONG)

    for table in ("auth_login_failures", "auth_login_locks"):
        cur = await app_conn.execute(f"select row_to_json(t)::text as j from {table} t")  # noqa: S608
        rows = await cur.fetchall()
        assert rows, table
        for row in rows:
            assert email not in row["j"] and "127.0.0.1" not in row["j"], table

    [audit] = _platform_audit(admin_conn, test_database.name, "auth.login_throttled")  # type: ignore[attr-defined]
    assert audit["metadata"]["kind"] == "account"
    assert audit["metadata"]["minutes"] == 15
    assert email not in str(audit["metadata"])
    assert audit["metadata"]["email_hmac"] and audit["ip"] in (None, "127.0.0.0/32", "127.0.0.0")
