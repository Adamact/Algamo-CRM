"""The newsletter sync to the organization's ESP (#141), against a real Postgres with the
fake ESP (crm.esp.fake): who reaches the ESP and who leaves it, the API key's handling,
the settings API and isolation between organizations. Fictional data only (R2)."""

import asyncio
import json
import logging
import uuid
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from cryptography.fernet import Fernet
from fastapi import FastAPI

from crm.core.config import get_settings
from crm.core.db import Database
from crm.esp.base import EspAuthError
from crm.esp.fake import FakeEspClient
from crm.gdpr import erasure
from crm.newsletter import consent, esp_sync
from crm.newsletter.esp_sync import sync_org
from crm.security.keyring import keyring_from_settings
from crm.security.reencrypt import reencrypt_all
from integration.conftest import HarnessDatabase
from integration.tenancy import in_context

from .conftest import Side, World, address
from .test_eligibility import existing_customer, subscribe

pytestmark = pytest.mark.integration

DUMMY = "fiktiv-brevo-nyckel-a1b2"


class Esp:
    """One fake ESP account per organization; records the keys it was opened with."""

    def __init__(self) -> None:
        self.accounts: dict[str, FakeEspClient] = {}
        self.keys: list[str] = []

    def factory(self, provider: str, api_key: str) -> FakeEspClient:
        self.keys.append(api_key)
        return self.accounts.setdefault(api_key, FakeEspClient())

    def of(self, key: str = DUMMY) -> FakeEspClient:
        return self.accounts.setdefault(key, FakeEspClient())


class FakeQueue:
    def __init__(self) -> None:
        self.jobs: list[dict[str, Any]] = []

    async def enqueue(self, job_name: str, **kwargs: Any) -> str:
        self.jobs.append({"job": job_name, **kwargs})
        return str(kwargs.get("_job_id", job_name))


@pytest.fixture(autouse=True)
def _keys(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TOKEN_ENCRYPTION_KEYS", Fernet.generate_key().decode())
    get_settings.cache_clear()


@pytest.fixture
def esp(app: FastAPI) -> Esp:
    fake = Esp()
    app.state.esp_factory = fake.factory
    app.state.queue = FakeQueue()
    return fake


@pytest.fixture
async def db(test_database: HarnessDatabase) -> AsyncIterator[Database]:
    """A pool big enough for two syncs at once (each holds its lock and a transaction)."""
    database = Database(test_database.app_url, max_size=6)
    await database.open()
    try:
        yield database
    finally:
        await database.close()


async def connect(
    world: World, client: httpx.AsyncClient, side: Side, key: str = DUMMY, **body: Any
) -> dict[str, Any]:
    await world.sign_in(client, side.admin)
    response = await client.put(
        f"/api/o/{side.slug}/settings/newsletter/esp",
        json={"api_key": key, "audience_list_name": "Nyhetsbrev", **body},
    )
    assert response.status_code == 200, response.text
    return response.json()


async def people_view(world: World, side: Side, visibility: str = "organization") -> uuid.UUID:
    """A people view without filters: every contact."""
    async with in_context(world.owner, org_id=side.id, user_id=side.admin):
        cur = await world.owner.execute(
            "insert into saved_views (organization_id, object_type, name, visibility,"
            " owner_user_id, config) values (%s, 'person', %s, %s, %s,"
            ' \'{"version": 1, "filters": []}\') returning id',
            (side.id, f"Alla {uuid.uuid4().hex[:6]}", visibility, side.admin),
        )
        row = await cur.fetchone()
    assert row is not None
    return row["id"]  # type: ignore[no-any-return]


async def run_sync(world: World, db: Database, side: Side, esp: Esp) -> dict[str, Any]:
    keyring = keyring_from_settings(get_settings())
    return await sync_org(db, world.settings, keyring, side.id, esp.factory)


async def links(world: World, side: Side) -> list[dict[str, Any]]:
    return await world.rows(
        side,
        "select person_id, email, list_ids from esp_contact_links where organization_id = %s",
        (side.id,),
    )


async def connection(world: World, side: Side) -> dict[str, Any]:
    (row,) = await world.rows(
        side, "select * from esp_connections where organization_id = %s", (side.id,)
    )
    return row


# --- who reaches the ESP ------------------------------------------------------------------


async def test_a_cold_prospect_never_reaches_the_esp_even_in_a_segment(
    world: World, client: httpx.AsyncClient, esp: Esp, db: Database
) -> None:
    a = world.a
    await connect(world, client, a)
    subscriber_email = address("prenumerant")
    subscriber = await world.person(a, subscriber_email, first_name="Prenumerant")
    await subscribe(world, a, subscriber, subscriber_email)
    cold = await world.person(
        a, address("kall"), first_name="Kall", legal_basis="legitimate_interest"
    )
    response = await client.post(
        f"/api/o/{a.slug}/settings/newsletter/segments",
        json={"name": "Alla kontakter", "saved_view_id": str(await people_view(world, a))},
    )
    assert response.status_code == 201, response.text

    result = await run_sync(world, db, a, esp)

    fake = esp.of()
    audience_list = fake.lists["Nyhetsbrev"]
    segment_list = fake.lists["Alla kontakter"]
    assert set(fake.members[audience_list]) == {subscriber_email}
    assert set(fake.members[segment_list]) == {subscriber_email}
    assert result["upserted"] == 1 and result["added_to_segments"] == 1
    assert all(str(cold) not in json.dumps(args, default=str) for _, args in fake.calls)
    assert {link["person_id"] for link in await links(world, a)} == {subscriber}


async def test_the_payload_holds_only_the_listed_fields(
    world: World, client: httpx.AsyncClient, esp: Esp, db: Database
) -> None:
    a = world.a
    await connect(world, client, a)
    email = address("kund")
    person = await world.person(a, email, first_name="Karin", company=a.customer)
    await existing_customer(world, a, person)

    await run_sync(world, db, a, esp)

    ((_, args),) = [c for c in esp.of().calls if c[0] == "upsert_contacts"]
    (contact,) = args[1]
    assert contact.email == email
    assert dict(contact.attributes) == {
        "first_name": "Karin",
        "last_name": "Testsson",
        "company": "Kundbolaget AB",
        "crm_basis": "customer",
        "crm_id": str(person),
    }


async def test_a_withdrawal_takes_the_address_off_every_list_within_a_minute(
    world: World, client: httpx.AsyncClient, esp: Esp, db: Database
) -> None:
    a = world.a
    await connect(world, client, a)
    email = address("avregistrerad")
    person = await world.person(a, email)
    await subscribe(world, a, person, email)
    await client.post(
        f"/api/o/{a.slug}/settings/newsletter/segments",
        json={"name": "Segment", "saved_view_id": str(await people_view(world, a))},
    )
    await run_sync(world, db, a, esp)
    fake = esp.of()
    assert all(email in members for members in fake.members.values())
    assert a.id not in await esp_sync.due_orgs(db)

    await world.run(
        a,
        lambda conn: consent.withdraw(
            conn,
            a.id,
            consent.email_hash(world.settings, a.id, email),
            source="crm_manual",
            actor_user_id=a.member,
        ),
        a.member,
    )
    # The withdrawal requested a sync in its own transaction: the minute's cron runs it.
    assert (await connection(world, a))["sync_requested_at"] is not None
    assert a.id in await esp_sync.due_orgs(db)

    result = await run_sync(world, db, a, esp)

    assert result["removed"] == 2
    assert all(email not in members for members in fake.members.values())
    assert await links(world, a) == []
    assert (await connection(world, a))["sync_requested_at"] is None


async def test_an_address_suppressed_during_the_run_is_never_sent(
    world: World,
    client: httpx.AsyncClient,
    esp: Esp,
    db: Database,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    a = world.a
    await connect(world, client, a)
    email = address("kapplopning")
    person = await world.person(a, email)
    await subscribe(world, a, person, email)
    read_audience = esp_sync._audience

    async def audience_then_suppressed(conn: Any, org_id: uuid.UUID) -> Any:
        members = await read_audience(conn, org_id)
        # The race: the address is suppressed after the audience was read.
        await world.run(
            a,
            lambda c: consent.suppress(
                c,
                world.settings,
                a.id,
                email,
                reason="admin_block",
                source="crm_manual",
                actor_user_id=a.admin,
            ),
            a.admin,
        )
        return members

    monkeypatch.setattr(esp_sync, "_audience", audience_then_suppressed)
    result = await run_sync(world, db, a, esp)

    assert result["skipped_suppressed"] == 1 and "upserted" not in result
    assert not [c for c in esp.of().calls if c[0] == "upsert_contacts"]
    assert await links(world, a) == []


async def test_an_erased_contact_is_deleted_in_the_esp_and_nothing_is_kept(
    world: World, client: httpx.AsyncClient, esp: Esp, db: Database, journal_dir: Path
) -> None:
    a = world.a
    await connect(world, client, a)
    email = address("raderad")
    person = await world.person(a, email)
    await subscribe(world, a, person, email)
    await run_sync(world, db, a, esp)
    assert email in esp.of().contacts

    async with in_context(world.app, org_id=a.id, user_id=a.admin) as conn:
        await erasure.erase(
            conn,
            world.settings,
            a.id,
            person,
            reason="subject_request",
            note=None,
            actor_user_id=a.admin,
            journal_dir=journal_dir,
        )
    # The delete nulled the link's person; the address waits for the ESP deletion only.
    assert [(link["person_id"], link["email"]) for link in await links(world, a)] == [(None, email)]
    assert a.id in await esp_sync.due_orgs(db)

    result = await run_sync(world, db, a, esp)

    assert result["deleted"] == 1
    assert ("delete_contact", (email,)) in esp.of().calls
    assert email not in esp.of().contacts
    assert await links(world, a) == []


async def test_a_deleted_segment_takes_its_members_off_its_list(
    world: World, client: httpx.AsyncClient, esp: Esp, db: Database
) -> None:
    a = world.a
    await connect(world, client, a)
    email = address("segment")
    person = await world.person(a, email)
    await subscribe(world, a, person, email)
    created = await client.post(
        f"/api/o/{a.slug}/settings/newsletter/segments",
        json={"name": "Partner", "saved_view_id": str(await people_view(world, a))},
    )
    segment_id = created.json()["segment"]["id"]
    await run_sync(world, db, a, esp)
    segment_list = esp.of().lists["Partner"]
    assert email in esp.of().members[segment_list]

    deleted = await client.delete(f"/api/o/{a.slug}/settings/newsletter/segments/{segment_id}")
    assert deleted.status_code == 204
    await run_sync(world, db, a, esp)

    assert email not in esp.of().members[segment_list]
    assert email in esp.of().members[esp.of().lists["Nyhetsbrev"]]


async def test_two_syncs_at_once_run_once(
    world: World, client: httpx.AsyncClient, esp: Esp, db: Database
) -> None:
    a = world.a
    await connect(world, client, a)
    email = address("samtidig")
    await subscribe(world, a, await world.person(a, email), email)

    results = await asyncio.gather(run_sync(world, db, a, esp), run_sync(world, db, a, esp))

    assert sorted("skipped" in r for r in results) == [False, True]
    assert {"skipped": "running"} in results
    assert len([c for c in esp.of().calls if c[0] == "upsert_contacts"]) == 1


async def test_a_failed_sync_is_shown_audited_and_backs_off(
    world: World, client: httpx.AsyncClient, esp: Esp, db: Database
) -> None:
    a = world.a
    await connect(world, client, a)
    esp.of().fail_with = EspAuthError("account.get", 401, "unauthorized")
    email = address("fel")
    await subscribe(world, a, await world.person(a, email), email)

    assert await run_sync(world, db, a, esp) == {"error": "auth_failed"}

    row = await connection(world, a)
    assert (row["status"], row["last_error"], row["consecutive_failures"]) == (
        "error",
        "auth_failed",
        1,
    )
    assert row["last_sync_result"]["error"] == "auth_failed"
    # Backing off: not due again in the same minute, even though a sync was requested.
    assert a.id not in await esp_sync.due_orgs(db)
    audits = await world.rows(
        a,
        "select action, metadata from audit_log where organization_id = %s"
        " and action like 'esp.sync%%'",
        (a.id,),
    )
    assert [(x["action"], x["metadata"]["code"]) for x in audits] == [
        ("esp.sync_failed", "auth_failed")
    ]
    page = (await client.get(f"/api/o/{a.slug}/settings/newsletter/esp")).json()
    assert page["connection"]["status"] == "error"
    assert page["connection"]["last_error"] == "auth_failed"


# --- the key ------------------------------------------------------------------------------


async def test_the_key_is_encrypted_never_returned_logged_or_in_the_history(
    world: World,
    client: httpx.AsyncClient,
    esp: Esp,
    db: Database,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    a = world.a
    page = await connect(world, client, a)
    assert DUMMY not in json.dumps(page)
    assert page["connection"]["api_key_hint"] == "…a1b2"
    assert page["connection"]["audience_list_name"] == "Nyhetsbrev"

    second = "fiktiv-brevo-nyckel-c3d4"
    await connect(world, client, a, key=second)
    await run_sync(world, db, a, esp)
    assert esp.keys[-1] == second

    row = await connection(world, a)
    assert DUMMY not in row["api_key_enc"] and second not in row["api_key_enc"]
    history = await world.rows(
        a,
        "select field, old_value, new_value from record_events"
        " where entity_type = 'esp_connection' and entity_id = %s",
        (row["id"],),
    )
    assert all(event["field"] != "api_key_enc" for event in history)
    assert ("api_key_hint", "…a1b2", "…c3d4") in [
        (e["field"], e["old_value"], e["new_value"]) for e in history
    ]
    dumped = json.dumps(history, default=str) + caplog.text
    assert DUMMY not in dumped and second not in dumped
    audits = await world.rows(
        a,
        "select action, metadata from audit_log where organization_id = %s"
        " and action in ('esp.connected', 'esp.updated') order by occurred_at",
        (a.id,),
    )
    assert [x["action"] for x in audits] == ["esp.connected", "esp.updated"]
    assert audits[1]["metadata"]["key_changed"] is True
    assert DUMMY not in json.dumps(audits, default=str)


async def test_the_key_still_decrypts_after_a_key_rotation(
    world: World,
    client: httpx.AsyncClient,
    esp: Esp,
    db: Database,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    a = world.a
    await connect(world, client, a)
    old = get_settings().fernet_keys
    monkeypatch.setenv("TOKEN_ENCRYPTION_KEYS", ",".join([Fernet.generate_key().decode(), *old]))
    get_settings.cache_clear()

    result = await reencrypt_all(db, keyring_from_settings(get_settings()))
    assert result.columns["esp_connections.api_key_enc"].as_dict()["rotated"] == 1
    # Only the new key from here on.
    monkeypatch.setenv("TOKEN_ENCRYPTION_KEYS", get_settings().fernet_keys[0])
    get_settings.cache_clear()

    await run_sync(world, db, a, esp)
    assert esp.keys[-1] == DUMMY


async def test_a_rejected_key_is_not_stored(
    world: World, client: httpx.AsyncClient, esp: Esp
) -> None:
    a = world.a
    esp.of("fiktiv-fel-nyckel").valid = False
    await world.sign_in(client, a.admin)
    response = await client.put(
        f"/api/o/{a.slug}/settings/newsletter/esp",
        json={"api_key": "fiktiv-fel-nyckel", "audience_list_name": "Nyhetsbrev"},
    )
    assert response.status_code == 422
    error = response.json()["error"]
    assert (error["field"], error["reason"]) == ("api_key", "rejected")
    assert (
        await world.rows(a, "select id from esp_connections where organization_id = %s", (a.id,))
        == []
    )


# --- the settings API ---------------------------------------------------------------------


async def test_members_get_403_everywhere(
    world: World, client: httpx.AsyncClient, esp: Esp
) -> None:
    a = world.a
    await connect(world, client, a)
    created = await client.post(
        f"/api/o/{a.slug}/settings/newsletter/segments",
        json={"name": "Segment", "saved_view_id": str(await people_view(world, a))},
    )
    segment = created.json()["segment"]["id"]
    await world.sign_in(client, a.member)
    base = f"/api/o/{a.slug}/settings/newsletter"
    responses = [
        await client.get(f"{base}/esp"),
        await client.put(f"{base}/esp", json={"api_key": "x", "audience_list_name": "N"}),
        await client.post(f"{base}/esp/test"),
        await client.post(f"{base}/esp/sync"),
        await client.delete(f"{base}/esp"),
        await client.get(f"{base}/segments"),
        await client.post(f"{base}/segments", json={"name": "N", "saved_view_id": segment}),
        await client.patch(f"{base}/segments/{segment}", json={"is_active": False}),
        await client.delete(f"{base}/segments/{segment}"),
    ]
    assert [r.status_code for r in responses] == [403] * 9


async def test_test_sync_now_and_disconnect(
    world: World, client: httpx.AsyncClient, esp: Esp, db: Database, app: FastAPI
) -> None:
    a = world.a
    await connect(world, client, a)
    base = f"/api/o/{a.slug}/settings/newsletter/esp"
    assert (await client.post(f"{base}/test")).json() == {"ok": True, "code": None}

    first = await client.post(f"{base}/sync")
    second = await client.post(f"{base}/sync")
    assert first.status_code == second.status_code == 202
    jobs = app.state.queue.jobs
    assert [j["job"] for j in jobs] == ["esp_sync_org", "esp_sync_org"]
    # One job id per organization and minute: arq keeps one of them.
    assert len({j["_job_id"] for j in jobs}) == 1

    email = address("frankopplad")
    await subscribe(world, a, await world.person(a, email), email)
    await run_sync(world, db, a, esp)
    assert await links(world, a)

    gone = await client.delete(base)
    assert gone.status_code == 200 and gone.json() == {"pending_erasures": 0}
    row = await connection(world, a)
    assert row["status"] == "disconnected" and row["api_key_enc"] is None
    assert await links(world, a) == []
    assert (await client.get(base)).json()["connection"] is None
    assert a.id not in await esp_sync.due_orgs(db)
    # Lists stay in the ESP: the CRM only stopped.
    assert email in esp.of().members[esp.of().lists["Nyhetsbrev"]]


async def test_a_segment_needs_a_shared_people_view(
    world: World, client: httpx.AsyncClient, esp: Esp
) -> None:
    a = world.a
    await world.sign_in(client, a.admin)
    base = f"/api/o/{a.slug}/settings/newsletter/segments"
    private = await people_view(world, a, visibility="private")
    response = await client.post(base, json={"name": "Privat", "saved_view_id": str(private)})
    assert response.status_code == 422
    assert response.json()["error"]["reason"] == "private"
    shared = await people_view(world, a)
    ok = await client.post(base, json={"name": "Delad", "saved_view_id": str(shared)})
    assert ok.status_code == 201
    taken = await client.post(base, json={"name": "delad", "saved_view_id": str(shared)})
    assert taken.json()["error"]["reason"] == "taken"
    segment = ok.json()["segment"]
    renamed = await client.patch(f"{base}/{segment['id']}", json={"name": "Partner"})
    assert renamed.json()["segment"]["name"] == "Partner"
    history = await world.rows(
        a,
        "select field, actor_user_id from record_events where entity_type = 'newsletter_segment'"
        " and entity_id = %s and field = 'name'",
        (uuid.UUID(segment["id"]),),
    )
    assert [(h["field"], h["actor_user_id"]) for h in history] == [("name", a.admin)]


# --- isolation ----------------------------------------------------------------------------


async def test_a_sync_reads_only_its_own_organization(
    world: World, client: httpx.AsyncClient, esp: Esp, db: Database
) -> None:
    a, b = world.a, world.b
    await connect(world, client, a)
    await connect(world, client, b, "fiktiv-brevo-nyckel-b999")
    mine = address("a-person")
    theirs = address("b-person")
    await subscribe(world, a, await world.person(a, mine), mine)
    await subscribe(world, b, await world.person(b, theirs), theirs)

    await run_sync(world, db, a, esp)

    assert set(esp.of().contacts) == {mine}
    # B's account was only checked when B connected: A's sync never reached it.
    assert [c[0] for c in esp.of("fiktiv-brevo-nyckel-b999").calls] == [
        "verify_credentials",
        "ensure_list",
    ]
    assert await links(world, b) == []
    # B's admin sees B's connection, never A's.
    page = (await client.get(f"/api/o/{b.slug}/settings/newsletter/esp")).json()
    assert page["connection"]["api_key_hint"] == "…b999"
    assert (await client.get(f"/api/o/{a.slug}/settings/newsletter/esp")).status_code == 404
