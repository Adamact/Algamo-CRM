"""Inställningar → API (#135): creating, listing, renaming and revoking API keys.

The key is shown once and stored only as a hash; only owners and admins reach the
settings (403 for everyone else); creation, renames and revocation are in the audit log
with actor and time, and in field history; keys outlive their creators.
"""

import uuid
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

import httpx
import pytest

from crm.public_api.keys import hash_key

from .conftest import AppConnection
from .tenancy import in_context
from .test_members import Org, as_user, make_org

pytestmark = pytest.mark.integration


@pytest.fixture
async def org(owner_conn: AppConnection) -> Org:
    return await make_org(owner_conn, "Nyckelbolaget AB")


def url(org: Org, suffix: str = "") -> str:
    return f"/api/o/{org.slug}/settings/api-keys{suffix}"


async def create(
    client: httpx.AsyncClient, org: Org, name: str = "Hemsidan", **extra: object
) -> httpx.Response:
    return await client.post(url(org), json={"name": name, **extra})


async def dump(owner: AppConnection, org: Org, table: str) -> str:
    async with in_context(owner, org_id=org.id):
        cur = await owner.execute(
            f"select coalesce(string_agg(row_to_json(t)::text, ' '), '') as j from {table} t"  # noqa: S608
            " where organization_id = %s",
            (org.id,),
        )
        row = await cur.fetchone()
    assert row is not None
    return str(row["j"])


async def test_the_key_is_shown_once_and_stored_only_as_a_hash(
    client: httpx.AsyncClient, owner_conn: AppConnection, app_conn: AppConnection, org: Org
) -> None:
    await as_user(app_conn, client, org.admin)

    response = await create(client, org, "  Hemsidan   sponsorer ")

    assert response.status_code == 201
    assert response.headers["cache-control"] == "no-store"
    body = response.json()
    key = body["key"]
    assert key.startswith(f"algcrm_{body['api_key']['prefix']}_")
    assert body["api_key"]["name"] == "Hemsidan sponsorer"
    assert body["api_key"]["scopes"] == ["read"]
    assert body["api_key"]["state"] == "active"
    assert body["api_key"]["created_by"]["active"] is True
    # Never again: the list has the prefix, not the key.
    listed = (await client.get(url(org))).json()
    assert key not in str(listed)
    assert listed["api_keys"][0]["prefix"] == body["api_key"]["prefix"]
    # Stored as the SHA-256 only; the key is in no table, no history and no audit row.
    async with in_context(owner_conn, org_id=org.id):
        cur = await owner_conn.execute(
            "select key_hash from api_keys where organization_id = %s", (org.id,)
        )
        stored = await cur.fetchone()
    assert stored is not None and bytes(stored["key_hash"]) == hash_key(key)
    for table in ("api_keys", "record_events", "audit_log"):
        assert key.split("_")[2] not in await dump(owner_conn, org, table), table
    async with in_context(owner_conn, org_id=org.id):
        cur = await owner_conn.execute(
            "select count(*) as n from record_events where entity_type = 'api_key'"
            " and (field in ('key_hash', 'last_used_at') or new_value ? 'key_hash')"
        )
        leaked = await cur.fetchone()
    assert leaked is not None and leaked["n"] == 0


async def test_read_and_write_access_and_a_validity_date(
    client: httpx.AsyncClient, app_conn: AppConnection, org: Org
) -> None:
    await as_user(app_conn, client, org.owner)
    until = date.today() + timedelta(days=30)

    body = (await create(client, org, access="read_write", valid_until=until.isoformat())).json()

    assert body["api_key"]["scopes"] == ["read", "write"]
    # Valid through the chosen day in the organization's time zone (Europe/Stockholm).
    expires = datetime.fromisoformat(body["api_key"]["expires_at"])
    assert expires == datetime.combine(
        until + timedelta(days=1), time(), tzinfo=ZoneInfo("Europe/Stockholm")
    )


@pytest.mark.parametrize(
    ("payload", "status", "code"),
    [
        ({"name": "   "}, 422, "invalid_field"),
        ({"name": "x" * 101}, 422, "validation_error"),
        ({"name": "Ok", "access": "admin"}, 422, "validation_error"),
        ({"name": "Ok", "valid_until": "2001-01-01"}, 422, "invalid_field"),
    ],
)
async def test_invalid_input_is_refused(
    client: httpx.AsyncClient,
    app_conn: AppConnection,
    org: Org,
    payload: dict,
    status: int,
    code: str,
) -> None:
    await as_user(app_conn, client, org.admin)

    response = await client.post(url(org), json=payload)

    assert (response.status_code, response.json()["error"]["code"]) == (status, code)


@pytest.mark.parametrize("role", ["member", "reader"])
async def test_members_and_readers_cannot_open_the_key_settings(
    client: httpx.AsyncClient, app_conn: AppConnection, org: Org, role: str
) -> None:
    await as_user(app_conn, client, org.admin)
    key_id = (await create(client, org)).json()["api_key"]["id"]
    await as_user(app_conn, client, getattr(org, role))

    for response in (
        await client.get(url(org)),
        await create(client, org),
        await client.patch(url(org, f"/{key_id}"), json={"name": "Nytt"}),
        await client.post(url(org, f"/{key_id}/revoke")),
    ):
        assert response.status_code == 403
        assert response.json()["error"]["code"] == "forbidden"


async def test_rename_and_revoke_are_audited_with_actor_and_time(
    client: httpx.AsyncClient, owner_conn: AppConnection, app_conn: AppConnection, org: Org
) -> None:
    await as_user(app_conn, client, org.admin)
    created = (await create(client, org)).json()["api_key"]
    key_id = created["id"]

    renamed = await client.patch(url(org, f"/{key_id}"), json={"name": "Rapporter"})
    revoked = await client.post(url(org, f"/{key_id}/revoke"))
    again = await client.post(url(org, f"/{key_id}/revoke"))

    assert renamed.json()["api_key"]["name"] == "Rapporter"
    assert revoked.json()["api_key"]["state"] == "revoked"
    assert again.status_code == 200
    async with in_context(owner_conn, org_id=org.id):
        cur = await owner_conn.execute(
            "select action, actor_user_id, actor_type, occurred_at, target_type, target_id,"
            " metadata from audit_log where organization_id = %s and action like 'api_key.%%'"
            " order by occurred_at, id",
            (org.id,),
        )
        rows = await cur.fetchall()
        cur = await owner_conn.execute(
            "select action, field, actor_user_id from record_events"
            " where organization_id = %s and entity_type = 'api_key' order by occurred_at, id",
            (org.id,),
        )
        history = await cur.fetchall()
    assert [r["action"] for r in rows] == ["api_key.created", "api_key.renamed", "api_key.revoked"]
    for row in rows:
        assert row["actor_user_id"] == org.admin
        assert row["actor_type"] == "user"
        assert row["occurred_at"] is not None
        assert (row["target_type"], str(row["target_id"])) == ("api_key", key_id)
        assert row["metadata"]["key_prefix"] == created["prefix"]
    assert rows[0]["metadata"]["scopes"] == ["read"]
    changes = {(h["action"], h["field"]) for h in history}
    assert {("created", None), ("updated", "name"), ("updated", "revoked_at")} <= changes
    assert all(h["actor_user_id"] == org.admin for h in history)


async def test_a_key_outlives_its_creator_and_admins_are_asked_to_review_it(
    client: httpx.AsyncClient, owner_conn: AppConnection, app_conn: AppConnection, org: Org
) -> None:
    await as_user(app_conn, client, org.admin)
    await create(client, org)
    assert (await client.get(url(org))).json()["review_departed"] is False
    async with in_context(owner_conn, org_id=org.id):
        await owner_conn.execute(
            "update memberships set status = 'deactivated' where organization_id = %s"
            " and user_id = %s",
            (org.id, org.admin),
        )
    await as_user(app_conn, client, org.owner)

    listed = (await client.get(url(org))).json()

    assert listed["review_departed"] is True
    [key] = listed["api_keys"]
    assert key["state"] == "active"
    assert key["created_by"]["id"] == str(org.admin)
    assert key["created_by"]["active"] is False


async def test_a_key_of_a_creator_demoted_from_admin_is_up_for_review(
    client: httpx.AsyncClient, owner_conn: AppConnection, app_conn: AppConnection, org: Org
) -> None:
    await as_user(app_conn, client, org.admin)
    await create(client, org)
    async with in_context(owner_conn, org_id=org.id):
        await owner_conn.execute(
            "update memberships set role = 'member' where organization_id = %s and user_id = %s",
            (org.id, org.admin),
        )
    await as_user(app_conn, client, org.owner)

    listed = (await client.get(url(org))).json()

    assert listed["review_departed"] is True
    [key] = listed["api_keys"]
    assert key["created_by"]["active"] is True
    assert key["created_by"]["can_manage_keys"] is False


async def test_unknown_and_foreign_keys_are_not_found(
    client: httpx.AsyncClient, owner_conn: AppConnection, app_conn: AppConnection, org: Org
) -> None:
    other = await make_org(owner_conn, "Grannbolaget AB")
    await as_user(app_conn, client, other.admin)
    foreign = (await create(client, other)).json()["api_key"]["id"]
    await as_user(app_conn, client, org.admin)

    for key_id in (foreign, str(uuid.uuid4())):
        assert (await client.post(url(org, f"/{key_id}/revoke"))).status_code == 404
        response = await client.patch(url(org, f"/{key_id}"), json={"name": "Min nu"})
        assert response.status_code == 404
    assert (await client.get(url(org))).json()["api_keys"] == []
    async with in_context(owner_conn, org_id=other.id):
        cur = await owner_conn.execute(
            "select name, revoked_at from api_keys where organization_id = %s", (other.id,)
        )
        row = await cur.fetchone()
    assert row is not None and (row["name"], row["revoked_at"]) == ("Hemsidan", None)
