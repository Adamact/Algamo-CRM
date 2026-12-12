"""Admin-made password reset links (#25)."""

import uuid
from datetime import UTC, datetime, timedelta

import httpx
import psycopg
import pytest
from fastapi import FastAPI

from crm import cli
from crm.auth import passwords, users
from crm.auth.password_reset import create_reset_link
from crm.core import clock

from .conftest import ADMIN_URL, AppConnection, HarnessDatabase, url_for
from .tenancy import sign_in

pytestmark = pytest.mark.integration

NEW_PASSWORD = "ett helt nytt lösenord"  # noqa: S105 - fictional


@pytest.fixture(autouse=True)
def _own_rate_limit_bucket(app: FastAPI) -> None:
    app.state.rate_limit_namespace = f"crm:test:{uuid.uuid4().hex}"


async def make_user(app_conn: AppConnection) -> users.User:
    return await users.create_user(
        app_conn,
        email=f"glomsk.{uuid.uuid4().hex[:8]}@example.com",
        display_name="Glömsk",
        password="det gamla lösenordet",  # noqa: S106 - fictional
        actor="test",
    )


async def test_a_link_works_once_and_signs_out_everywhere(
    client: httpx.AsyncClient, app_conn: AppConnection, test_database: HarnessDatabase
) -> None:
    user = await make_user(app_conn)
    await sign_in(app_conn, client, user.id)
    old_session = dict(client.cookies)
    token = await create_reset_link(app_conn, user.id)
    client.cookies.clear()

    first = await client.post(f"/api/auth/password-reset/{token}", json={"password": NEW_PASSWORD})
    second = await client.post(f"/api/auth/password-reset/{token}", json={"password": NEW_PASSWORD})

    assert first.status_code == 204
    assert second.json()["error"]["code"] == "reset_link_invalid"
    cur = await app_conn.execute("select password_hash from users where id = %s", (user.id,))
    row = await cur.fetchone()
    assert row is not None and passwords.verify_password(row["password_hash"], NEW_PASSWORD).ok
    client.cookies.update(old_session)
    assert (await client.get("/api/auth/session")).status_code == 401
    cur = await app_conn.execute(
        "select row_to_json(t)::text as j from password_reset_tokens t where user_id = %s",
        (user.id,),
    )
    assert token not in (await cur.fetchone() or {"j": ""})["j"]
    with psycopg.connect(url_for(ADMIN_URL, test_database.name), autocommit=True) as admin:
        actions = [
            r[0]
            for r in admin.execute(
                "select action from audit_log where organization_id is null"
                " and metadata->>'user_id' = %s order by occurred_at",
                (str(user.id),),
            ).fetchall()
        ]
    assert actions == ["auth.password_reset_link_created", "auth.password_reset_completed"]


async def test_a_reset_voids_the_users_other_open_links(
    client: httpx.AsyncClient, app_conn: AppConnection
) -> None:
    user = await make_user(app_conn)
    earlier = await create_reset_link(app_conn, user.id)
    later = await create_reset_link(app_conn, user.id)

    used = await client.post(f"/api/auth/password-reset/{later}", json={"password": NEW_PASSWORD})
    replay = await client.post(
        f"/api/auth/password-reset/{earlier}", json={"password": "en annan angripares fras"}
    )

    assert used.status_code == 204
    assert replay.json()["error"]["code"] == "reset_link_invalid"


async def test_a_link_expires_after_sixty_minutes(
    client: httpx.AsyncClient, app_conn: AppConnection
) -> None:
    user = await make_user(app_conn)
    with clock.freeze(datetime.now(UTC) - timedelta(minutes=61)):
        token = await create_reset_link(app_conn, user.id)

    response = await client.post(
        f"/api/auth/password-reset/{token}", json={"password": NEW_PASSWORD}
    )

    assert response.json()["error"]["code"] == "reset_link_invalid"


async def test_the_new_password_must_follow_the_policy(
    client: httpx.AsyncClient, app_conn: AppConnection
) -> None:
    user = await make_user(app_conn)
    token = await create_reset_link(app_conn, user.id)

    short = await client.post(f"/api/auth/password-reset/{token}", json={"password": "kort"})

    assert short.json()["error"]["code"] == "password_too_short"
    # The link is still usable after a rejected password.
    ok = await client.post(f"/api/auth/password-reset/{token}", json={"password": NEW_PASSWORD})
    assert ok.status_code == 204


def test_the_cli_prints_a_link_and_sends_nothing(
    test_database: HarnessDatabase,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    from crm.core.config import get_settings

    address = f"cli.{uuid.uuid4().hex[:8]}@example.com"
    with psycopg.connect(test_database.app_url, autocommit=True) as conn:
        conn.execute(
            "insert into users (email, display_name) values (%s, 'Cli Person')", (address,)
        )
    monkeypatch.setenv("DATABASE_URL", test_database.app_url)
    get_settings.cache_clear()

    assert cli.main(["user-reset-link", "--email", address]) == 0

    # The link is the last stdout line (structured log lines may come first).
    out = capsys.readouterr().out.strip().splitlines()[-1]
    assert out.startswith("http://localhost:5173/reset-password/")
    assert cli.main(["user-reset-link", "--email", "ingen@example.com"]) == 1


async def test_the_eleventh_reset_attempt_is_refused(client: httpx.AsyncClient) -> None:
    for _ in range(10):
        await client.post("/api/auth/password-reset/fel", json={"password": NEW_PASSWORD})

    response = await client.post("/api/auth/password-reset/fel", json={"password": NEW_PASSWORD})

    assert response.status_code == 429
