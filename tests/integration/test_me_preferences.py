"""The user's own interface font (Inställningar → Utseende): stored on the account,
returned by the session, validated against the allowed keys and audited."""

import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any

import httpx
import psycopg
import pytest
from psycopg.rows import dict_row

from crm.auth import users

from .conftest import ADMIN_URL, AppConnection, HarnessDatabase, url_for

pytestmark = pytest.mark.integration

PASSWORD = "korrekt hästbatteri häftklammer"  # noqa: S105 - fictional test password
URL = "/api/me/preferences"


@pytest.fixture(autouse=True)
async def _clean(truncate_all: Callable[[], Awaitable[None]]) -> AsyncIterator[None]:
    await truncate_all()
    yield


async def _user(conn: AppConnection) -> users.User:
    return await users.create_user(
        conn,
        email=f"user-{uuid.uuid4().hex[:8]}@example.com",
        display_name="Anna Berg",
        password=PASSWORD,
        actor="test",
    )


async def _sign_in(client: httpx.AsyncClient, user: users.User) -> None:
    response = await client.post(
        "/api/auth/login", json={"email": user.email, "password": PASSWORD}
    )
    assert response.status_code == 204, response.text


def _platform_audit(database: str, action: str) -> list[dict[str, Any]]:
    with psycopg.connect(url_for(ADMIN_URL, database), row_factory=dict_row) as conn:
        return conn.execute(
            "select actor_user_id, metadata from audit_log"
            " where organization_id is null and action = %s",
            (action,),
        ).fetchall()


async def test_the_session_returns_the_default_font(
    client: httpx.AsyncClient, app_conn: AppConnection
) -> None:
    await _sign_in(client, await _user(app_conn))

    session = (await client.get("/api/auth/session")).json()

    assert session["user"]["ui_font"] == "system"


async def test_a_valid_font_is_saved_on_the_account_and_audited(
    client: httpx.AsyncClient, app_conn: AppConnection, test_database: HarnessDatabase
) -> None:
    anna = await _user(app_conn)
    other = await _user(app_conn)
    await _sign_in(client, anna)

    response = await client.put(URL, json={"ui_font": "serif"})

    assert response.status_code == 200, response.text
    assert response.json() == {"ui_font": "serif", "locale": None}
    assert (await client.get("/api/auth/session")).json()["user"]["ui_font"] == "serif"
    cur = await app_conn.execute(
        "select id, ui_font from users where id in (%s, %s)", (anna.id, other.id)
    )
    assert {row["id"]: row["ui_font"] for row in await cur.fetchall()} == {
        anna.id: "serif",
        other.id: "system",
    }
    [audit] = _platform_audit(test_database.name, "user.preferences_updated")
    assert audit["actor_user_id"] == anna.id
    assert audit["metadata"] == {"changed": {"ui_font": {"from": "system", "to": "serif"}}}

    # Saving the same font again changes nothing and writes no second preference row.
    assert (await client.put(URL, json={"ui_font": "serif"})).status_code == 200
    assert len(_platform_audit(test_database.name, "user.preferences_updated")) == 1
    # The middleware still records each mutating request.
    requests = [
        row
        for row in _platform_audit(test_database.name, "http.request")
        if row["actor_user_id"] == anna.id
    ]
    assert len(requests) >= 2


@pytest.mark.parametrize("value", ["comic-sans", "", "SERIF", "Georgia, serif"])
async def test_an_unknown_font_is_refused(
    client: httpx.AsyncClient, app_conn: AppConnection, value: str
) -> None:
    anna = await _user(app_conn)
    await _sign_in(client, anna)

    response = await client.put(URL, json={"ui_font": value})

    assert response.status_code == 422
    error = response.json()["error"]
    assert error == {
        "code": "invalid_field",
        "field": "ui_font",
        "reason": "invalid",
        "request_id": error["request_id"],
    }
    cur = await app_conn.execute("select ui_font from users where id = %s", (anna.id,))
    assert (await cur.fetchone() or {})["ui_font"] == "system"


async def test_a_missing_field_is_a_validation_error(
    client: httpx.AsyncClient, app_conn: AppConnection
) -> None:
    await _sign_in(client, await _user(app_conn))

    response = await client.put(URL, json={})

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "validation_error"


async def test_signed_out_users_get_401(client: httpx.AsyncClient) -> None:
    response = await client.put(URL, json={"ui_font": "serif"})

    assert response.status_code == 401
    assert response.json()["error"]["code"] == "unauthorized"


async def test_the_database_refuses_unknown_fonts(app_conn: AppConnection) -> None:
    anna = await _user(app_conn)

    with pytest.raises(psycopg.errors.CheckViolation):
        async with app_conn.transaction():
            await app_conn.execute(
                "update users set ui_font = %s where id = %s", ("comic-sans", anna.id)
            )


async def test_the_language_is_the_users_choice_or_the_org_default(
    client: httpx.AsyncClient, app_conn: AppConnection, test_database: HarnessDatabase
) -> None:
    """Profil → Språk (#134): "sv", "en" or null (the organization's default), audited as
    `auth.locale_changed` with the old and new value. Nobody has chosen at first."""
    anna = await _user(app_conn)
    other = await _user(app_conn)
    await _sign_in(client, anna)
    assert (await client.get("/api/auth/session")).json()["user"]["locale"] is None

    response = await client.put(URL, json={"locale": "en"})
    assert response.status_code == 200, response.text
    assert response.json() == {"ui_font": "system", "locale": "en"}
    assert (await client.get("/api/auth/session")).json()["user"]["locale"] == "en"
    # Leaving `locale` out keeps it; the font alone changes.
    assert (await client.put(URL, json={"ui_font": "serif"})).json() == {
        "ui_font": "serif",
        "locale": "en",
    }
    response = await client.put(URL, json={"locale": None})
    assert response.json()["locale"] is None
    assert (await client.put(URL, json={"locale": None})).status_code == 200

    cur = await app_conn.execute("select locale from users where id = %s", (other.id,))
    assert (await cur.fetchone())["locale"] is None  # type: ignore[index]
    audits = _platform_audit(test_database.name, "auth.locale_changed")
    assert len(audits) == 2  # the repeated null wrote none
    assert {a["actor_user_id"] for a in audits} == {anna.id}
    assert {(a["metadata"]["from_locale"], a["metadata"]["to_locale"]) for a in audits} == {
        (None, "en"),
        ("en", None),
    }


@pytest.mark.parametrize("value", ["de", "", "EN", "sv-SE"])
async def test_an_unknown_language_is_refused(
    client: httpx.AsyncClient, app_conn: AppConnection, value: str
) -> None:
    await _sign_in(client, await _user(app_conn))

    response = await client.put(URL, json={"locale": value})

    assert response.status_code == 422
    assert response.json()["error"]["field"] == "locale"
