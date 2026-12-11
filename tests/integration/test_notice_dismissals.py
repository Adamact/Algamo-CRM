"""Dismissed platform notices are per user (#114)."""

import httpx
import psycopg
import pytest

from integration.conftest import AppConnection
from integration.tenancy import in_context
from integration.test_members import as_user, make_org

pytestmark = pytest.mark.integration

KEY = "subprocessors:1.0"


async def test_a_dismissal_is_per_user_and_idempotent(
    client: httpx.AsyncClient, app_conn: AppConnection, owner_conn: AppConnection
) -> None:
    org = await make_org(owner_conn, "Notiser AB")

    await as_user(app_conn, client, org.admin)
    assert (await client.get("/api/me/notices")).json() == {"dismissed": []}
    for _ in range(2):
        response = await client.post(f"/api/me/notices/{KEY}/dismiss")
        assert response.status_code == 204, response.text
    assert (await client.get("/api/me/notices")).json() == {"dismissed": [KEY]}

    # Another user of the same organization still sees the notice.
    await as_user(app_conn, client, org.owner)
    assert (await client.get("/api/me/notices")).json() == {"dismissed": []}


@pytest.mark.parametrize("key", ["Subprocessors", "-x", "a b", "x" * 101])
async def test_a_bad_key_is_refused(
    client: httpx.AsyncClient, app_conn: AppConnection, owner_conn: AppConnection, key: str
) -> None:
    org = await make_org(owner_conn, "Nyckel AB")
    await as_user(app_conn, client, org.member)
    response = await client.post(f"/api/me/notices/{key}/dismiss")
    assert response.status_code == 422, response.text


async def test_the_app_role_sees_only_the_current_users_rows(
    client: httpx.AsyncClient, app_conn: AppConnection, owner_conn: AppConnection
) -> None:
    org = await make_org(owner_conn, "RLS AB")
    for user in (org.admin, org.owner):
        await as_user(app_conn, client, user)
        assert (await client.post(f"/api/me/notices/{KEY}/dismiss")).status_code == 204

    async with in_context(app_conn, user_id=org.admin):
        cur = await app_conn.execute("select user_id from user_notice_dismissals")
        assert [row["user_id"] for row in await cur.fetchall()] == [org.admin]
    # A dismissal is permanent: no updates or deletes for the app role.
    for statement in (
        "update user_notice_dismissals set dismissed_at = now()",
        "delete from user_notice_dismissals",
    ):
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            async with in_context(app_conn, user_id=org.admin):
                await app_conn.execute(statement)
