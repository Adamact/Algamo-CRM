"""The public write API (#136): create, change, soft delete and restore for every resource
with a "Läsa och skriva" key; the scope check; the actor "API: {nyckelnamn}" in history,
the timeline and the audit log; `ETag` / `If-Match`; `Idempotency-Key` and its purge;
unknown fields; offboarding; and the domain rules the app applies (deal stages, tasks)."""

import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any

import httpx
import pytest
from fastapi import FastAPI

from crm.core.db import Database
from crm.kunder.templates import seed_kunder_defaults
from crm.public_api import idempotency
from crm.public_api.keys import NewKey, generate_key
from crm.tenant.tx import system_tx

from .conftest import AppConnection, HarnessDatabase
from .tenancy import in_context, sign_in
from .test_members import Org, make_org
from .test_public_api_read import api

pytestmark = pytest.mark.integration

RESOURCES = ("companies", "people", "deals", "notes", "tasks", "quotes")
ENTITY = {
    "companies": "company",
    "people": "person",
    "deals": "deal",
    "notes": "note",
    "tasks": "task",
    "quotes": "quote",
}
CHANGES: dict[str, tuple[dict[str, Any], str, Any]] = {
    # resource: (PATCH body, a field of the response, its new value)
    "companies": ({"city": "Luleå"}, "city", "Luleå"),
    "people": ({"job_title": "Ekonomichef"}, "job_title", "Ekonomichef"),
    "deals": ({"description": "Förnyas i mars"}, "description", "Förnyas i mars"),
    "notes": ({"title": "Uppföljning"}, "title", "Uppföljning"),
    "tasks": ({"title": "Ring Åsa igen"}, "title", "Ring Åsa igen"),
    "quotes": ({"notes": "Rabatt första året"}, "notes", "Rabatt första året"),
}


@dataclass(frozen=True)
class World:
    org: Org
    db: Database
    write: NewKey
    read: NewKey
    key_id: uuid.UUID


async def seeded_org(owner: AppConnection, db: Database, name: str) -> Org:
    org = await make_org(owner, name)
    async with system_tx(db, org.id) as conn:
        await seed_kunder_defaults(conn, org.id, "sales_b2b")
    return org


async def make_key(
    owner: AppConnection, org: Org, name: str, scopes: list[str]
) -> tuple[NewKey, uuid.UUID]:
    new = generate_key()
    async with in_context(owner, org_id=org.id, user_id=org.admin):
        cur = await owner.execute(
            "insert into api_keys (organization_id, name, key_prefix, key_hash, scopes,"
            " created_by_user_id) values (%s, %s, %s, %s, %s, %s) returning id",
            (org.id, name, new.prefix, new.hash, scopes, org.admin),
        )
        row = await cur.fetchone()
    assert row is not None
    return new, row["id"]


@pytest.fixture
async def world(owner_conn: AppConnection, test_database: HarnessDatabase) -> AsyncIterator[World]:
    db = Database(test_database.app_url, max_size=2)
    await db.open()
    try:
        org = await seeded_org(owner_conn, db, "Skrivbolaget AB")
        write, key_id = await make_key(owner_conn, org, "Attestro-synk", ["read", "write"])
        read, _ = await make_key(owner_conn, org, "Rapporter", ["read"])
        yield World(org, db, write, read, key_id)
    finally:
        await db.close()


async def body_for(client: httpx.AsyncClient, resource: str) -> dict[str, Any]:
    """A valid create body; notes and tasks are about a company made through the API, a
    quote is on a deal with a company."""
    tag = uuid.uuid4().hex[:6]
    if resource == "companies":
        return {"name": f"Ängsbacka {tag} AB", "city": "Umeå"}
    if resource == "people":
        return {
            "first_name": "Åsa",
            "last_name": "Öberg",
            "emails": [{"email": f"asa.{tag}@example.com", "is_primary": True}],
        }
    if resource == "deals":
        return {"name": f"Attestro Kontroll {tag}", "amount_minor": 1_990_000}
    company = await client.post("/api/v1/companies", json={"name": f"Länkat {tag} AB"})
    assert company.status_code == 201, company.text
    if resource == "quotes":
        deal = await client.post(
            "/api/v1/deals",
            json={"name": f"Attestro {tag}", "company_id": company.json()["data"]["id"]},
        )
        assert deal.status_code == 201, deal.text
        return {"deal_id": deal.json()["data"]["id"], "amount_minor": 1_990_000}
    link = {"entity_type": "company", "record_id": company.json()["data"]["id"]}
    if resource == "notes":
        return {"text": "Ring tillbaka efter jul\nFråga om offerten", "links": [link]}
    return {"title": "Ring Åsa", "due_date": "2026-12-23", "links": [link]}


async def created(client: httpx.AsyncClient, resource: str) -> dict[str, Any]:
    body = await body_for(client, resource)
    response = await client.post(f"/api/v1/{resource}", json=body)
    if response.status_code == 409 and response.json()["error"]["code"] == "duplicate_candidates":
        # Another "Åsa Öberg": create anyway, as a client would after showing the list.
        seen = [c["id"] for c in response.json()["error"]["candidates"]]
        response = await client.post(
            f"/api/v1/{resource}", json={**body, "acknowledged_duplicate_ids": seen}
        )
    assert response.status_code == 201, response.text
    data: dict[str, Any] = response.json()["data"]
    return data


async def events(owner: AppConnection, org: Org, entity: str, record: str) -> list[dict]:
    async with in_context(owner, org_id=org.id):
        cur = await owner.execute(
            "select action, field, actor_type, actor_user_id, source, source_ref, source_detail"
            " from record_events where organization_id = %s and entity_type = %s"
            " and entity_id = %s order by occurred_at, id",
            (org.id, entity, record),
        )
        return list(await cur.fetchall())


async def audit_rows(owner: AppConnection, org: Org) -> list[dict]:
    async with in_context(owner, org_id=org.id):
        cur = await owner.execute(
            "select actor_type, actor_user_id, action, target_type, target_id, http_method,"
            " route, status_code, outcome, metadata from audit_log"
            " where organization_id = %s and route like '/api/v1/%%' order by occurred_at, id",
            (org.id,),
        )
        return list(await cur.fetchall())


# --- scope -----------------------------------------------------------------------------


@pytest.mark.parametrize("resource", RESOURCES)
async def test_a_read_only_key_gets_403_on_every_write(
    app: FastAPI, owner_conn: AppConnection, world: World, resource: str
) -> None:
    async with api(app, world.write.key) as writer:
        record = await created(writer, resource)
        body = await body_for(writer, resource)
    path = f"/api/v1/{resource}/{record['id']}"

    async with api(app, world.read.key) as client:
        responses = [
            await client.post(f"/api/v1/{resource}", json=body),
            await client.patch(path, json=CHANGES[resource][0]),
            await client.delete(path),
            await client.post(f"{path}/restore"),
        ]
        after = (await client.get(path)).json()["data"]

    assert [r.status_code for r in responses] == [403, 403, 403, 403]
    assert {r.json()["error"]["code"] for r in responses} == {"insufficient_scope"}
    assert after == record
    # The refusals are audited in the organization, as the key.
    refused = [r for r in await audit_rows(owner_conn, world.org) if r["status_code"] == 403]
    assert len(refused) == 4
    assert {r["actor_type"] for r in refused} == {"integration"}
    assert {r["outcome"] for r in refused} == {"denied"}
    assert {r["metadata"]["api_key"]["name"] for r in refused} == {"Rapporter"}


# --- create, change, soft delete, restore ------------------------------------------------


@pytest.mark.parametrize("resource", RESOURCES)
async def test_create_update_delete_and_restore(
    app: FastAPI, owner_conn: AppConnection, world: World, resource: str
) -> None:
    patch, field, value = CHANGES[resource]
    async with api(app, world.write.key) as client:
        response = await client.post(f"/api/v1/{resource}", json=await body_for(client, resource))
        assert response.status_code == 201, response.text
        record = response.json()["data"]
        path = f"/api/v1/{resource}/{record['id']}"
        assert response.headers["location"] == path
        read = await client.get(path)
        assert read.json()["data"] == record
        assert read.headers["etag"] == response.headers["etag"]

        changed = await client.patch(path, json=patch)
        assert changed.status_code == 200, changed.text
        assert changed.json()["data"][field] == value
        assert changed.headers["etag"] != response.headers["etag"]

        deleted = await client.delete(path)
        assert deleted.status_code == 204, deleted.text
        assert (await client.get(path)).status_code == 404
        in_trash = (await client.get(path, params={"include_deleted": "true"})).json()["data"]
        assert in_trash["deleted_at"] is not None
        assert (await client.patch(path, json=patch)).status_code == 404
        assert (await client.delete(path)).status_code == 404

        restored = await client.post(f"{path}/restore")
        assert restored.status_code == 200, restored.text
        assert restored.json()["data"]["deleted_at"] is None
        assert restored.json()["data"][field] == value
        # Restoring again (a retry) changes nothing.
        again = await client.post(f"{path}/restore")
        assert again.status_code == 200
        assert again.json()["data"]["updated_at"] == restored.json()["data"]["updated_at"]

    # Soft delete never removed the row: one created, one updated, deleted, restored.
    actions = [
        e["action"] for e in await events(owner_conn, world.org, ENTITY[resource], record["id"])
    ]
    assert actions[0] == "created"
    assert actions.count("deleted") == 1
    assert actions.count("restored") == 1
    assert "updated" in actions


async def test_a_note_takes_plain_text_or_a_document(app: FastAPI, world: World) -> None:
    async with api(app, world.write.key) as client:
        note = await created(client, "notes")
        both = await client.patch(
            f"/api/v1/notes/{note['id']}", json={"text": "x", "body": {"type": "doc"}}
        )
        doc = await client.patch(
            f"/api/v1/notes/{note['id']}",
            json={"body": {"type": "doc", "content": [{"type": "paragraph", "content": [
                {"type": "text", "text": "Offert skickad"}]}]}},
        )  # fmt: skip

    assert note["text"] == "Ring tillbaka efter jul\nFråga om offerten"
    assert both.status_code == 422
    assert doc.status_code == 200
    assert doc.json()["data"]["text"] == "Offert skickad"


async def test_an_empty_patch_changes_nothing(app: FastAPI, world: World) -> None:
    async with api(app, world.write.key) as client:
        company = await created(client, "companies")
        response = await client.patch(f"/api/v1/companies/{company['id']}", json={})

    assert response.status_code == 200
    assert response.json()["data"] == company


async def test_null_clears_a_field_and_required_fields_stay_required(
    app: FastAPI, world: World
) -> None:
    async with api(app, world.write.key) as client:
        company = await created(client, "companies")
        path = f"/api/v1/companies/{company['id']}"
        cleared = await client.patch(path, json={"city": None})
        nameless = await client.patch(path, json={"name": None})
        missing = await client.post("/api/v1/companies", json={"city": "Kiruna"})

    assert cleared.status_code == 200
    assert cleared.json()["data"]["city"] is None
    assert nameless.status_code == 422
    assert missing.status_code == 422


async def test_unknown_fields_and_organization_id_are_refused(
    app: FastAPI, owner_conn: AppConnection, world: World
) -> None:
    other = await make_org(owner_conn, "Annat AB")
    async with api(app, world.write.key) as client:
        company = await created(client, "companies")
        responses = [
            await client.post(
                "/api/v1/companies", json={"name": "Flyttat AB", "organization_id": str(other.id)}
            ),
            await client.patch(
                f"/api/v1/companies/{company['id']}", json={"organization_id": str(other.id)}
            ),
            await client.post("/api/v1/companies", json={"name": "X", "stad": "Umeå"}),
        ]

    assert [r.status_code for r in responses] == [422, 422, 422]
    assert {r.json()["error"]["code"] for r in responses} == {"validation_error"}


# --- actor: history, timeline, audit ---------------------------------------------------


async def test_writes_are_attributed_to_the_key_in_history_timeline_and_audit(
    app: FastAPI, client: httpx.AsyncClient, app_conn: AppConnection, owner_conn: AppConnection,
    world: World,
) -> None:  # fmt: skip
    async with api(app, world.write.key) as api_client:
        company = await created(api_client, "companies")
        path = f"/api/v1/companies/{company['id']}"
        await api_client.patch(path, json={"city": "Luleå"})
        history = (await api_client.get(f"{path}/history")).json()["data"]

    rows = await events(owner_conn, world.org, "company", company["id"])
    assert {r["actor_type"] for r in rows} == {"integration"}
    assert {r["actor_user_id"] for r in rows} == {None}
    assert {r["source"] for r in rows} == {"api"}
    assert {r["source_ref"] for r in rows} == {str(world.key_id)}
    assert {r["source_detail"]["api_key_name"] for r in rows} == {"Attestro-synk"}
    assert {r["source_detail"]["api_key_prefix"] for r in rows} == {world.write.prefix}
    city = [r for r in rows if r["field"] == "city"]
    assert len(city) == 1

    assert {e["actor"]["name"] for e in history} == {"API: Attestro-synk"}
    assert {e["actor"]["type"] for e in history} == {"integration"}
    assert {e["actor"]["user"] for e in history} == {None}

    # The record timeline in the app has what it needs to say "API: Attestro-synk".
    await sign_in(app_conn, client, world.org.member)
    timeline = (
        await client.get(f"/api/o/{world.org.slug}/timeline/company/{company['id']}")
    ).json()["items"]
    history_items = [i for i in timeline if i["kind"] == "history"]
    assert history_items
    for item in history_items:
        assert item["actor"]["type"] == "integration"
        assert item["source"] == "api"
        assert item["payload"]["source_detail"]["api_key_name"] == "Attestro-synk"

    # One audit row per write, in the transaction, with the key and the record.
    writes = [r for r in await audit_rows(owner_conn, world.org) if r["http_method"] != "GET"]
    assert [(r["http_method"], r["status_code"]) for r in writes] == [("POST", 201), ("PATCH", 200)]
    for row in writes:
        assert row["actor_type"] == "integration"
        assert row["actor_user_id"] is None
        assert row["action"] == "http.request"
        assert (row["target_type"], str(row["target_id"])) == ("company", company["id"])
        assert row["metadata"]["api_key"] == {
            "id": str(world.key_id),
            "prefix": world.write.prefix,
            "name": "Attestro-synk",
            "created_by_user_id": str(world.org.admin),
        }
        assert world.write.key not in str(row["metadata"])


async def test_records_made_through_the_api_have_no_person_as_creator_or_owner(
    app: FastAPI, owner_conn: AppConnection, world: World
) -> None:
    async with api(app, world.write.key) as client:
        company = await created(client, "companies")
        task = await created(client, "tasks")

    async with in_context(owner_conn, org_id=world.org.id):
        cur = await owner_conn.execute(
            "select created_by_user_id, updated_by_user_id, owner_user_id from companies"
            " where id = %s",
            (company["id"],),
        )
        row = await cur.fetchone()
    assert row == {"created_by_user_id": None, "updated_by_user_id": None, "owner_user_id": None}
    assert company["owner"] is None
    assert task["assignee"] is None


async def test_an_owner_and_an_assignee_can_be_set_and_are_notified(
    app: FastAPI, owner_conn: AppConnection, world: World
) -> None:
    async with api(app, world.write.key) as client:
        body = await body_for(client, "tasks")
        task = await client.post(
            "/api/v1/tasks", json={**body, "assignee_user_id": str(world.org.member)}
        )
        company = await client.post(
            "/api/v1/companies",
            json={"name": "Ägt AB", "owner_user_id": str(world.org.member)},
        )
        reader = await client.post(
            "/api/v1/companies", json={"name": "Läst AB", "owner_user_id": str(world.org.reader)}
        )

    assert task.status_code == 201, task.text
    assert task.json()["data"]["assignee"]["id"] == str(world.org.member)
    assert company.json()["data"]["owner"]["id"] == str(world.org.member)
    assert reader.status_code == 422  # a read-only member cannot own records
    async with in_context(owner_conn, org_id=world.org.id):
        cur = await owner_conn.execute(
            "select type, actor_user_id from notifications where organization_id = %s"
            " and recipient_user_id = %s",
            (world.org.id, world.org.member),
        )
        notified = await cur.fetchall()
    assert [(n["type"], n["actor_user_id"]) for n in notified] == [("task_assigned", None)]


async def test_a_deal_moved_through_the_api_follows_the_stage_rules(
    app: FastAPI, owner_conn: AppConnection, world: World
) -> None:
    async with in_context(owner_conn, org_id=world.org.id):
        cur = await owner_conn.execute(
            "select id, category from pipeline_stages where organization_id = %s"
            " and category = 'won' and deleted_at is null limit 1",
            (world.org.id,),
        )
        won = await cur.fetchone()
    assert won is not None
    async with api(app, world.write.key) as client:
        deal = await created(client, "deals")
        moved = await client.patch(f"/api/v1/deals/{deal['id']}", json={"stage_id": str(won["id"])})

    assert moved.status_code == 200, moved.text
    assert moved.json()["data"]["stage"]["id"] == str(won["id"])
    assert moved.json()["data"]["closed_at"] is not None
    assert deal["closed_at"] is None


# --- If-Match ---------------------------------------------------------------------------


async def test_if_match_with_a_stale_version_gets_412_and_changes_nothing(
    app: FastAPI, owner_conn: AppConnection, world: World
) -> None:
    async with api(app, world.write.key) as client:
        response = await client.post("/api/v1/companies", json={"name": "Versionerat AB"})
        first = response.headers["etag"]
        path = f"/api/v1/companies/{response.json()['data']['id']}"
        ok = await client.patch(path, json={"city": "Umeå"}, headers={"If-Match": first})
        stale = await client.patch(path, json={"city": "Luleå"}, headers={"If-Match": first})
        stale_delete = await client.delete(path, headers={"If-Match": first})
        current = await client.get(path)
        star = await client.patch(path, json={"phone": "070-1740605"}, headers={"If-Match": "*"})

    assert ok.status_code == 200
    assert (stale.status_code, stale.json()["error"]["code"]) == (412, "precondition_failed")
    assert stale.headers["etag"] == ok.headers["etag"]
    assert stale_delete.status_code == 412
    assert current.json()["data"]["city"] == "Umeå"
    assert current.json()["data"]["deleted_at"] is None
    assert star.status_code == 200


async def test_without_if_match_both_writes_go_through_and_are_in_history(
    app: FastAPI, owner_conn: AppConnection, world: World
) -> None:
    async with api(app, world.write.key) as client:
        company = await created(client, "companies")
        path = f"/api/v1/companies/{company['id']}"
        await client.patch(path, json={"city": "Luleå"})
        await client.patch(path, json={"city": "Kiruna"})

    rows = await events(owner_conn, world.org, "company", company["id"])
    city = [r for r in rows if r["field"] == "city"]
    assert len(city) == 2


# --- Idempotency-Key --------------------------------------------------------------------


async def count(owner: AppConnection, org: Org, table: str) -> int:
    async with in_context(owner, org_id=org.id):
        cur = await owner.execute(
            f"select count(*) as n from {table} where organization_id = %s",  # noqa: S608
            (org.id,),
        )
        row = await cur.fetchone()
    assert row is not None
    return int(row["n"])


async def test_a_repeated_idempotency_key_creates_nothing_new(
    app: FastAPI, owner_conn: AppConnection, world: World
) -> None:
    body = {"name": "En gång AB"}
    headers = {"Idempotency-Key": "synk-2026-12-11-001"}
    async with api(app, world.write.key) as client:
        first = await client.post("/api/v1/companies", json=body, headers=headers)
        before = await count(owner_conn, world.org, "companies")
        again = await client.post("/api/v1/companies", json=body, headers=headers)
        other = await client.post("/api/v1/companies", json={"name": "Annat AB"}, headers=headers)

    assert first.status_code == 201
    assert "idempotent-replayed" not in first.headers
    assert again.status_code == 201
    assert again.json() == first.json()
    assert again.headers["idempotent-replayed"] == "true"
    assert again.headers["etag"] == first.headers["etag"]
    assert await count(owner_conn, world.org, "companies") == before
    assert (other.status_code, other.json()["error"]["code"]) == (422, "idempotency_key_reused")
    assert await count(owner_conn, world.org, "companies") == before


async def test_a_failed_write_keeps_no_key_so_a_retry_runs(
    app: FastAPI, owner_conn: AppConnection, world: World
) -> None:
    headers = {"Idempotency-Key": "retry-me"}
    async with api(app, world.write.key) as client:
        failed = await client.post(
            "/api/v1/deals", json={"name": "Fel", "stage_id": str(uuid.uuid4())}, headers=headers
        )
        retried = await client.post("/api/v1/deals", json={"name": "Rätt"}, headers=headers)

    assert failed.status_code == 422
    assert retried.status_code == 201, retried.text


async def test_idempotency_keys_belong_to_one_api_key(
    app: FastAPI, owner_conn: AppConnection, world: World
) -> None:
    second, _ = await make_key(owner_conn, world.org, "Hemsidan", ["read", "write"])
    headers = {"Idempotency-Key": "delad-nyckel"}
    async with api(app, world.write.key) as a, api(app, second.key) as b:
        one = await a.post("/api/v1/deals", json={"name": "Sponsring 2027"}, headers=headers)
        two = await b.post("/api/v1/deals", json={"name": "Sponsring 2027"}, headers=headers)

    assert (one.status_code, two.status_code) == (201, 201)
    assert one.json()["data"]["id"] != two.json()["data"]["id"]


async def test_invalid_idempotency_keys_get_422(app: FastAPI, world: World) -> None:
    async with api(app, world.write.key) as client:
        spaced = await client.post(
            "/api/v1/companies",
            json={"name": "X AB"},
            headers={"Idempotency-Key": "med mellanslag"},
        )
        long = await client.post(
            "/api/v1/companies", json={"name": "X AB"}, headers={"Idempotency-Key": "k" * 256}
        )

    assert (spaced.status_code, spaced.json()["error"]["code"]) == (422, "invalid_idempotency_key")
    # Too long is the same documented error, not FastAPI's generic validation_error.
    assert (long.status_code, long.json()["error"]["code"]) == (422, "invalid_idempotency_key")


async def test_keys_expire_after_24_hours_and_are_purged(
    app: FastAPI, owner_conn: AppConnection, world: World
) -> None:
    headers = {"Idempotency-Key": "gammal"}
    async with api(app, world.write.key) as client:
        # Deals: two companies with one name would be a likely duplicate (409).
        first = await client.post("/api/v1/deals", json={"name": "Igår"}, headers=headers)
        async with in_context(owner_conn, org_id=world.org.id):
            await owner_conn.execute(
                "update api_idempotency_keys set created_at = now() - interval '25 hours'"
                " where organization_id = %s",
                (world.org.id,),
            )
        later = await client.post("/api/v1/deals", json={"name": "Igår"}, headers=headers)
        await client.post(
            "/api/v1/companies", json={"name": "Färsk AB"}, headers={"Idempotency-Key": "farsk"}
        )
        async with in_context(owner_conn, org_id=world.org.id):
            await owner_conn.execute(
                "update api_idempotency_keys set created_at = now() - interval '25 hours'"
                " where organization_id = %s and idempotency_key = 'gammal'",
                (world.org.id,),
            )

    # An expired key is a new request: a second deal.
    assert later.status_code == 201, later.text
    assert later.json()["data"]["id"] != first.json()["data"]["id"]
    assert "idempotent-replayed" not in later.headers

    result = await idempotency.purge_all(world.db)

    assert result["purged"] >= 1
    async with in_context(owner_conn, org_id=world.org.id):
        cur = await owner_conn.execute(
            "select idempotency_key from api_idempotency_keys where organization_id = %s",
            (world.org.id,),
        )
        left = [r["idempotency_key"] for r in await cur.fetchall()]
    assert left == ["farsk"]


async def test_the_housekeeping_job_is_registered() -> None:
    from crm.worker.jobs import JOB_MODULES, api_housekeeping

    assert api_housekeeping in JOB_MODULES
    [schedule] = api_housekeeping.cron_jobs
    assert (schedule.hour, schedule.minute) == (4, 25)


# --- offboarding ----------------------------------------------------------------------


async def test_an_offboarding_organization_is_read_only(
    app: FastAPI, owner_conn: AppConnection, world: World
) -> None:
    async with api(app, world.write.key) as client:
        company = await created(client, "companies")
        async with in_context(owner_conn, org_id=world.org.id):
            await owner_conn.execute(
                "update organizations set status = 'offboarding', offboarding_started_at = now(),"
                " offboarding_scheduled_at = now() + interval '30 days' where id = %s",
                (world.org.id,),
            )
        refused = await client.patch(f"/api/v1/companies/{company['id']}", json={"city": "X"})
        readable = await client.get(f"/api/v1/companies/{company['id']}")

    assert (refused.status_code, refused.json()["error"]["code"]) == (409, "org_offboarding")
    assert readable.status_code == 200


# --- quotes -----------------------------------------------------------------------------


async def deal_of(client: httpx.AsyncClient, quote: dict[str, Any]) -> dict[str, Any]:
    response = await client.get(f"/api/v1/deals/{quote['deal']['id']}")
    assert response.status_code == 200, response.text
    data: dict[str, Any] = response.json()["data"]
    return data


async def test_a_quote_sent_through_the_api_moves_its_deal_like_the_app(
    app: FastAPI, owner_conn: AppConnection, world: World
) -> None:
    """Created as `sent`, or changed to `sent`: the deal moves forward to "Offert skickad"
    through `sync_deal_stage_from_quote`, recorded with the source `quote`."""
    async with api(app, world.write.key) as client:
        at_once = await client.post(
            "/api/v1/quotes", json={**await body_for(client, "quotes"), "status": "sent"}
        )
        assert at_once.status_code == 201, at_once.text
        draft = await created(client, "quotes")
        before = await deal_of(client, draft)
        sent = await client.patch(f"/api/v1/quotes/{draft['id']}", json={"status": "sent"})
        assert sent.status_code == 200, sent.text
        deals = [await deal_of(client, q) for q in (at_once.json()["data"], draft)]

    assert draft["status"] == "draft"
    assert before["stage"]["key"] != "quote_sent"
    for quote in (at_once.json()["data"], sent.json()["data"]):
        assert quote["status"] == "sent"
        assert quote["sent_at"] is not None
    assert [d["stage"]["key"] for d in deals] == ["quote_sent", "quote_sent"]
    moves = [
        e
        for e in await events(owner_conn, world.org, "deal", draft["deal"]["id"])
        if e["field"] == "stage_id"
    ]
    assert [(m["source"], m["actor_type"], m["actor_user_id"]) for m in moves] == [
        ("quote", "integration", None)
    ]
    async with in_context(owner_conn, org_id=world.org.id):
        cur = await owner_conn.execute(
            "select actor_type, metadata from audit_log where organization_id = %s"
            " and action = 'quote.status_changed' and target_id = %s",
            (world.org.id, draft["id"]),
        )
        [status_row] = await cur.fetchall()
    assert status_row["actor_type"] == "integration"
    assert status_row["metadata"]["deal_moved"] is True


async def test_quote_status_changes_follow_the_apps_workflow(app: FastAPI, world: World) -> None:
    async with api(app, world.write.key) as client:
        quote = await created(client, "quotes")
        path = f"/api/v1/quotes/{quote['id']}"
        too_early = await client.patch(path, json={"status": "accepted"})
        not_settable = [
            await client.patch(path, json={"status": "expired"}),
            await client.patch(path, json={"status": "draft"}),
            await client.patch(path, json={"quote_number": "OFF-2026-9999"}),
            await client.patch(path, json={"sent_at": "2026-12-01T10:00:00Z"}),
            await client.patch(path, json={"decision_reason": "För dyrt"}),
        ]
        sent = await client.patch(path, json={"status": "sent"})
        again = await client.patch(path, json={"status": "sent"})
        no_reason = await client.patch(path, json={"status": "rejected"})
        rejected = await client.patch(
            path, json={"status": "rejected", "decision_reason": "För dyrt"}
        )
        after = await client.patch(path, json={"status": "accepted"})

    assert (too_early.status_code, too_early.json()["error"]["code"]) == (
        409,
        "illegal_transition",
    )
    assert [r.status_code for r in not_settable] == [422] * 5
    assert sent.json()["data"]["status"] == "sent"
    # The same status again is a retry: nothing changes.
    assert again.status_code == 200
    assert again.json()["data"]["updated_at"] == sent.json()["data"]["updated_at"]
    assert no_reason.status_code == 422
    assert rejected.status_code == 200, rejected.text
    assert rejected.json()["data"]["status"] == "rejected"
    assert rejected.json()["data"]["decision_reason"] == "För dyrt"
    assert after.status_code == 409


async def test_a_quote_needs_a_live_deal_with_a_company(app: FastAPI, world: World) -> None:
    async with api(app, world.write.key) as client:
        deal = await created(client, "deals")  # no company
        without_company = await client.post("/api/v1/quotes", json={"deal_id": deal["id"]})
        unknown = await client.post("/api/v1/quotes", json={"deal_id": str(uuid.uuid4())})

    assert (without_company.status_code, without_company.json()["error"]["code"]) == (
        422,
        "deal_without_company",
    )
    assert unknown.status_code == 422
