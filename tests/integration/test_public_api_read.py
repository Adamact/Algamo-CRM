"""The public read API (#135): API-key authentication, list/get/history for every
resource with cursor pagination, `updated_since` and `include_deleted`, the rate limit,
`last_used_at`, and the OpenAPI document served at /api/v1/openapi.json."""

import asyncio
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
from fastapi import FastAPI

from crm.public_api.keys import NewKey, generate_key
from crm.security import ratelimit

from .conftest import AppConnection
from .tenancy import in_context, sign_in
from .test_members import Org, make_org

pytestmark = pytest.mark.integration

Factory = Callable[[AppConnection, uuid.UUID, str], Awaitable[uuid.UUID]]


@pytest.fixture
async def org(owner_conn: AppConnection) -> Org:
    return await make_org(owner_conn, "Läsbolaget AB")


async def make_key(owner: AppConnection, org: Org, **columns: Any) -> NewKey:
    new = generate_key()
    values = {"scopes": ["read"], **columns}
    async with in_context(owner, org_id=org.id, user_id=org.admin):
        await owner.execute(
            "insert into api_keys (organization_id, name, key_prefix, key_hash, scopes,"
            " expires_at, revoked_at, deleted_at, created_by_user_id)"
            " values (%s, 'Rapporter', %s, %s, %s, %s, %s, %s, %s)",
            (
                org.id,
                new.prefix,
                new.hash,
                values["scopes"],
                values.get("expires_at"),
                values.get("revoked_at"),
                values.get("deleted_at"),
                org.admin,
            ),
        )
    return new


@asynccontextmanager
async def api(app: FastAPI, key: str | None) -> AsyncIterator[httpx.AsyncClient]:
    headers = {"Authorization": f"Bearer {key}"} if key else {}
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://api.test", headers=headers
    ) as client:
        yield client


# --- records, one factory per resource ----------------------------------------------


async def _insert(owner: AppConnection, query: str, params: tuple) -> uuid.UUID:
    cur = await owner.execute(query, params)
    row = await cur.fetchone()
    assert row is not None
    found: uuid.UUID = row["id"]
    return found


async def _company(owner: AppConnection, org_id: uuid.UUID, name: str) -> uuid.UUID:
    return await _insert(
        owner,
        "insert into companies (organization_id, name, status, city) values (%s, %s, 'lead',"
        " 'Umeå') returning id",
        (org_id, name),
    )


async def _person(owner: AppConnection, org_id: uuid.UUID, name: str) -> uuid.UUID:
    person = await _insert(
        owner,
        "insert into people (organization_id, first_name, last_name, outreach_status)"
        " values (%s, %s, 'Öberg', 'not_contacted') returning id",
        (org_id, name),
    )
    await owner.execute(
        "insert into person_emails (organization_id, person_id, email, is_primary)"
        " values (%s, %s, %s, true)",
        (org_id, person, f"kontakt.{uuid.uuid4().hex[:8]}@example.com"),
    )
    return person


async def _deal(owner: AppConnection, org_id: uuid.UUID, name: str) -> uuid.UUID:
    cur = await owner.execute(
        "select s.id as stage_id, s.pipeline_id from pipeline_stages s"
        " where s.organization_id = %s and s.key = 'api' limit 1",
        (org_id,),
    )
    stage = await cur.fetchone()
    if stage is None:
        pipeline = await _insert(
            owner,
            "insert into pipelines (organization_id, name, kind, currency, position)"
            " values (%s, 'Försäljning', 'sales', 'SEK', 50) returning id",
            (org_id,),
        )
        stage_id = await _insert(
            owner,
            "insert into pipeline_stages (organization_id, pipeline_id, key, name, category,"
            " position, probability) values (%s, %s, 'api', 'Kontakt', 'open', 0, 20)"
            " returning id",
            (org_id, pipeline),
        )
        stage = {"stage_id": stage_id, "pipeline_id": pipeline}
    return await _insert(
        owner,
        "insert into deals (organization_id, name, pipeline_id, stage_id, currency, position,"
        " amount_minor) values (%s, %s, %s, %s, 'SEK', 'a0', 1250000) returning id",
        (org_id, name, stage["pipeline_id"], stage["stage_id"]),
    )


async def _note(owner: AppConnection, org_id: uuid.UUID, name: str) -> uuid.UUID:
    company = await _company(owner, org_id, f"Noterat {name}")
    note = await _insert(
        owner,
        "insert into notes (organization_id, title, body, body_text)"
        " values (%s, %s, '{\"type\": \"doc\"}', 'Ring tillbaka') returning id",
        (org_id, name),
    )
    await owner.execute(
        "insert into note_links (organization_id, note_id, company_id) values (%s, %s, %s)",
        (org_id, note, company),
    )
    return note


async def _task(owner: AppConnection, org_id: uuid.UUID, name: str) -> uuid.UUID:
    return await _insert(
        owner,
        "insert into tasks (organization_id, title) values (%s, %s) returning id",
        (org_id, name),
    )


FACTORIES: dict[str, Factory] = {
    "companies": _company,
    "people": _person,
    "deals": _deal,
    "notes": _note,
    "tasks": _task,
}


async def create(owner: AppConnection, org: Org, resource: str, name: str) -> uuid.UUID:
    async with in_context(owner, org_id=org.id, user_id=org.member):
        return await FACTORIES[resource](owner, org.id, name)


async def touch(owner: AppConnection, org: Org, resource: str, record: uuid.UUID) -> None:
    """Change the record so its updated_at moves (a new transaction: a new now())."""
    async with in_context(owner, org_id=org.id, user_id=org.member):
        await owner.execute(
            f"update {resource} set updated_at = now() where id = %s",  # noqa: S608
            (record,),
        )


async def soft_delete(owner: AppConnection, org: Org, resource: str, record: uuid.UUID) -> None:
    async with in_context(owner, org_id=org.id, user_id=org.member):
        await owner.execute(
            f"update {resource} set deleted_at = now(), deleted_by_user_id = %s"  # noqa: S608
            " where id = %s",
            (org.member, record),
        )


# --- authentication -----------------------------------------------------------------


async def test_a_request_without_a_key_is_refused(app: FastAPI) -> None:
    async with api(app, None) as client:
        response = await client.get("/api/v1/companies")

    assert response.status_code == 401
    assert response.json()["error"]["code"] == "api_key_required"
    assert response.json()["error"]["request_id"]
    assert response.headers["www-authenticate"].startswith("Bearer")


async def test_a_session_cookie_is_not_a_key(
    app: FastAPI, app_conn: AppConnection, org: Org
) -> None:
    async with api(app, None) as client:
        await sign_in(app_conn, client, org.admin)
        response = await client.get("/api/v1/companies")

    assert response.status_code == 401


async def test_wrong_and_malformed_keys_are_refused(
    app: FastAPI, owner_conn: AppConnection, org: Org
) -> None:
    real = await make_key(owner_conn, org)
    same_prefix = generate_key(prefix=real.prefix).key
    for key in ("nonsense", real.key[:-1], same_prefix, generate_key().key):
        async with api(app, key) as client:
            response = await client.get("/api/v1/companies")
        assert response.status_code == 401, key
        assert response.json()["error"]["code"] == "invalid_api_key"


@pytest.mark.parametrize(
    ("columns", "code"),
    [
        ({"revoked_at": datetime.now(UTC) - timedelta(minutes=1)}, "api_key_revoked"),
        ({"deleted_at": datetime.now(UTC) - timedelta(minutes=1)}, "api_key_revoked"),
        ({"expires_at": datetime.now(UTC) - timedelta(seconds=1)}, "api_key_expired"),
    ],
)
async def test_revoked_deleted_and_expired_keys_get_401(
    app: FastAPI, owner_conn: AppConnection, org: Org, columns: dict, code: str
) -> None:
    key = await make_key(owner_conn, org, **columns)

    async with api(app, key.key) as client:
        response = await client.get("/api/v1/companies")

    assert (response.status_code, response.json()["error"]["code"]) == (401, code)


async def test_revoking_in_the_settings_stops_the_key_at_once(
    app: FastAPI, client: httpx.AsyncClient, app_conn: AppConnection, org: Org
) -> None:
    await sign_in(app_conn, client, org.admin)
    created = (
        await client.post(f"/api/o/{org.slug}/settings/api-keys", json={"name": "Hemsidan"})
    ).json()
    async with api(app, created["key"]) as key_client:
        assert (await key_client.get("/api/v1/companies")).status_code == 200
        await client.post(f"/api/o/{org.slug}/settings/api-keys/{created['api_key']['id']}/revoke")
        response = await key_client.get("/api/v1/companies")

    assert (response.status_code, response.json()["error"]["code"]) == (401, "api_key_revoked")


async def test_an_archived_organizations_keys_stop_working(
    app: FastAPI, owner_conn: AppConnection, org: Org
) -> None:
    key = await make_key(owner_conn, org)
    async with in_context(owner_conn, org_id=org.id):
        await owner_conn.execute(
            "update organizations set archived_at = now() where id = %s", (org.id,)
        )

    async with api(app, key.key) as client:
        response = await client.get("/api/v1/companies")

    assert response.status_code == 401


async def test_last_used_at_is_written_at_most_once_a_minute_and_not_in_history(
    app: FastAPI, owner_conn: AppConnection, org: Org
) -> None:
    key = await make_key(owner_conn, org)

    async def state() -> dict:
        async with in_context(owner_conn, org_id=org.id):
            cur = await owner_conn.execute(
                "select last_used_at, updated_at,"
                " (select count(*) from record_events e where e.entity_id = k.id) as events"
                " from api_keys k where key_prefix = %s",
                (key.prefix,),
            )
            row = await cur.fetchone()
        assert row is not None
        return dict(row)

    before = await state()
    async with api(app, key.key) as client:
        await client.get("/api/v1/companies")
        first = await state()
        await asyncio.sleep(0.05)
        await client.get("/api/v1/companies")
        second = await state()

    assert before["last_used_at"] is None and first["last_used_at"] is not None
    assert second["last_used_at"] == first["last_used_at"]
    assert first["updated_at"] == before["updated_at"]
    assert first["events"] == before["events"] == 1  # only "created"


# --- reads per resource -------------------------------------------------------------


@pytest.mark.parametrize("resource", sorted(FACTORIES))
async def test_list_get_and_history_with_cursor_pages(
    app: FastAPI, owner_conn: AppConnection, org: Org, resource: str
) -> None:
    key = await make_key(owner_conn, org)
    ids = [await create(owner_conn, org, resource, f"Post {n}") for n in range(3)]

    async with api(app, key.key) as client:
        first = (await client.get(f"/api/v1/{resource}", params={"limit": 2})).json()
        second = (
            await client.get(
                f"/api/v1/{resource}", params={"limit": 2, "cursor": first["next_cursor"]}
            )
        ).json()
        one = await client.get(f"/api/v1/{resource}/{ids[0]}")
        history = await client.get(f"/api/v1/{resource}/{ids[0]}/history")

    assert len(first["data"]) == 2 and first["next_cursor"]
    assert second["next_cursor"] is None
    listed = [row["id"] for row in first["data"] + second["data"]]
    assert set(map(str, ids)) <= set(listed)
    assert len(listed) == len(set(listed))
    assert one.status_code == 200
    record = one.json()["data"]
    assert record["id"] == str(ids[0])
    assert record["deleted_at"] is None
    assert {"created_at", "updated_at"} <= set(record)
    assert history.status_code == 200
    entries = history.json()["data"]
    assert entries[0]["action"] == "created"
    assert entries[0]["actor"]["type"] == "user"
    assert entries[0]["actor"]["user"]["id"] == str(org.member)


@pytest.mark.parametrize("resource", sorted(FACTORIES))
async def test_updated_since_returns_only_later_changes(
    app: FastAPI, owner_conn: AppConnection, org: Org, resource: str
) -> None:
    key = await make_key(owner_conn, org)
    old = await create(owner_conn, org, resource, "Gammal")
    await asyncio.sleep(0.01)
    since = datetime.now(UTC)
    await asyncio.sleep(0.01)
    new = await create(owner_conn, org, resource, "Ny")

    async with api(app, key.key) as client:
        changed = (
            await client.get(f"/api/v1/{resource}", params={"updated_since": since.isoformat()})
        ).json()["data"]
        await touch(owner_conn, org, resource, old)
        after_touch = (
            await client.get(f"/api/v1/{resource}", params={"updated_since": since.isoformat()})
        ).json()["data"]

    assert [r["id"] for r in changed] == [str(new)]
    # A changed record comes again, after the others (oldest change first).
    assert [r["id"] for r in after_touch] == [str(new), str(old)]


@pytest.mark.parametrize("resource", sorted(FACTORIES))
async def test_include_deleted_returns_papperskorg_records_with_deleted_at(
    app: FastAPI, owner_conn: AppConnection, org: Org, resource: str
) -> None:
    key = await make_key(owner_conn, org)
    live = await create(owner_conn, org, resource, "Kvar")
    gone = await create(owner_conn, org, resource, "Borta")
    await soft_delete(owner_conn, org, resource, gone)

    async with api(app, key.key) as client:
        default = (await client.get(f"/api/v1/{resource}")).json()["data"]
        everything = (
            await client.get(f"/api/v1/{resource}", params={"include_deleted": "true"})
        ).json()["data"]
        hidden = await client.get(f"/api/v1/{resource}/{gone}")
        shown = await client.get(f"/api/v1/{resource}/{gone}", params={"include_deleted": "true"})
        history = await client.get(
            f"/api/v1/{resource}/{gone}/history", params={"include_deleted": "true"}
        )

    assert str(gone) not in {r["id"] for r in default}
    assert str(live) in {r["id"] for r in default}
    deleted = {r["id"]: r["deleted_at"] for r in everything}
    assert deleted[str(live)] is None and deleted[str(gone)] is not None
    assert hidden.status_code == 404
    assert shown.json()["data"]["deleted_at"] is not None
    assert history.status_code == 200


async def test_records_carry_their_related_data(
    app: FastAPI, owner_conn: AppConnection, org: Org
) -> None:
    key = await make_key(owner_conn, org)
    person = await create(owner_conn, org, "people", "Åsa")
    deal = await create(owner_conn, org, "deals", "Sponsoravtal")
    note = await create(owner_conn, org, "notes", "Möte")
    async with in_context(owner_conn, org_id=org.id, user_id=org.member):
        await owner_conn.execute(
            "update people set owner_user_id = %s where id = %s", (org.member, person)
        )
        await owner_conn.execute(
            "update notes set created_by_user_id = %s where id = %s", (org.member, note)
        )

    async with api(app, key.key) as client:
        p = (await client.get(f"/api/v1/people/{person}")).json()["data"]
        d = (await client.get(f"/api/v1/deals/{deal}")).json()["data"]
        n = (await client.get(f"/api/v1/notes/{note}")).json()["data"]

    assert p["display_name"] == "Åsa Öberg"
    assert p["emails"][0]["is_primary"] is True
    assert p["emails"][0]["email"].endswith("@example.com")
    assert p["owner"] == {"id": str(org.member), "name": "Test Person"}
    assert "legal_basis_note" not in p and "objection_note" not in p
    assert d["amount_minor"] == 1250000
    assert d["stage"]["name"] == "Kontakt" and d["pipeline"]["name"] == "Försäljning"
    assert n["text"] == "Ring tillbaka"
    assert n["links"][0]["entity_type"] == "company"
    assert n["author"]["id"] == str(org.member)


async def test_history_lists_field_changes_with_the_actor(
    app: FastAPI, client: httpx.AsyncClient, app_conn: AppConnection, owner_conn: AppConnection,
    org: Org,
) -> None:  # fmt: skip
    key = await make_key(owner_conn, org)
    company = await create(owner_conn, org, "companies", "Före AB")
    await sign_in(app_conn, client, org.member)
    response = await client.patch(
        f"/api/o/{org.slug}/companies/{company}",
        json={"changes": [{"field": "name", "expected": "Före AB", "value": "Efter AB"}]},
    )
    assert response.status_code == 200

    async with api(app, key.key) as key_client:
        first = (
            await key_client.get(f"/api/v1/companies/{company}/history", params={"limit": 1})
        ).json()
        rest = (
            await key_client.get(
                f"/api/v1/companies/{company}/history", params={"cursor": first["next_cursor"]}
            )
        ).json()

    entries = first["data"] + rest["data"]
    renamed = next(e for e in entries if e["field"] == "name")
    assert (renamed["old_value"], renamed["new_value"]) == ("Före AB", "Efter AB")
    assert renamed["actor"] == {
        "type": "user",
        "user": {"id": str(org.member), "name": "Test Person"},
        # An API key's "API: <name>" (#136); a person's changes have none.
        "name": None,
    }
    assert renamed["source"] == "ui"
    assert rest["next_cursor"] is None


@pytest.mark.parametrize(
    ("params", "code"),
    [
        ({"limit": 101}, "validation_error"),
        ({"limit": 0}, "validation_error"),
        ({"cursor": "not-a-cursor"}, "invalid_cursor"),
        ({"updated_since": "yesterday"}, "validation_error"),
    ],
)
async def test_invalid_parameters_get_422(
    app: FastAPI, owner_conn: AppConnection, org: Org, params: dict, code: str
) -> None:
    key = await make_key(owner_conn, org)

    async with api(app, key.key) as client:
        response = await client.get("/api/v1/companies", params=params)

    assert (response.status_code, response.json()["error"]["code"]) == (422, code)


async def test_unknown_ids_get_404(app: FastAPI, owner_conn: AppConnection, org: Org) -> None:
    key = await make_key(owner_conn, org)

    async with api(app, key.key) as client:
        response = await client.get(f"/api/v1/companies/{uuid.uuid4()}")

    assert (response.status_code, response.json()["error"]["code"]) == (404, "not_found")


async def test_methods_without_a_route_get_405(
    app: FastAPI, owner_conn: AppConnection, org: Org
) -> None:
    """Writes are #136 (test_public_api_write.py); anything else does not exist."""
    key = await make_key(owner_conn, org, scopes=["read", "write"])
    company = await create(owner_conn, org, "companies", "Orörd AB")

    async with api(app, key.key) as client:
        responses = [
            await client.put(f"/api/v1/companies/{company}", json={"name": "X"}),
            await client.delete("/api/v1/companies"),
            await client.patch(f"/api/v1/companies/{company}/history", json={}),
        ]

    # No CSRF 403: the API has no cookies; the method simply does not exist.
    assert [r.status_code for r in responses] == [405, 405, 405]
    assert {r.json()["error"]["code"] for r in responses} == {"method_not_allowed"}


# --- rate limit ---------------------------------------------------------------------


async def test_the_rate_limit_returns_429_with_retry_after(
    app: FastAPI, owner_conn: AppConnection, org: Org, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(ratelimit.DEFAULTS, "public_api", ratelimit.Limit(2, 60, "api_key"))
    key = await make_key(owner_conn, org)
    other = await make_key(owner_conn, org)

    async with api(app, key.key) as client:
        statuses = [(await client.get("/api/v1/companies")).status_code for _ in range(2)]
        refused = await client.get("/api/v1/companies")
    async with api(app, other.key) as client:
        own_bucket = await client.get("/api/v1/companies")

    assert statuses == [200, 200]
    assert refused.status_code == 429
    assert refused.json()["error"]["code"] == "rate_limited"
    assert 1 <= int(refused.headers["retry-after"]) <= 60
    assert own_bucket.status_code == 200  # counted per key


async def test_the_daily_limit_counts_too(
    app: FastAPI, owner_conn: AppConnection, org: Org, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(
        ratelimit.DEFAULTS, "public_api_daily", ratelimit.Limit(1, 86_400, "api_key")
    )
    key = await make_key(owner_conn, org)

    async with api(app, key.key) as client:
        assert (await client.get("/api/v1/companies")).status_code == 200
        refused = await client.get("/api/v1/companies")

    assert refused.status_code == 429
    assert int(refused.headers["retry-after"]) >= 1


async def test_made_up_keys_are_limited_per_ip_before_the_lookup(
    app: FastAPI, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(ratelimit.DEFAULTS, "public_api_ip", ratelimit.Limit(2, 60, "ip"))
    made_up = "algcrm_AAAAAAAA_" + "A" * 43

    async with api(app, made_up) as client:
        statuses = [(await client.get("/api/v1/companies")).status_code for _ in range(3)]

    assert statuses == [401, 401, 429]


# --- the OpenAPI document -----------------------------------------------------------


async def test_the_openapi_document_is_served_without_a_key(app: FastAPI) -> None:
    async with api(app, None) as client:
        response = await client.get("/api/v1/openapi.json")

    assert response.status_code == 200
    document = response.json()
    assert document["servers"] == [{"url": "/api/v1"}]
    assert "/companies/{record_id}/history" in document["paths"]
    async with api(app, None) as client:
        assert (await client.get("/api/v1/docs")).status_code == 404
