"""Register extracts (#115): the personal-data registry, subjects, exports, isolation."""

import io
import json
import os
import tempfile
import uuid
import zipfile
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import httpx
import pytest

from crm.core.db import Database
from crm.gdpr.email_hash import normalize_email
from crm.gdpr.registry import registered
from integration.conftest import AppConnection, HarnessDatabase
from integration.kunder.test_deals import World, _seeded
from integration.tenancy import in_context
from integration.test_members import Org, as_user

pytestmark = pytest.mark.integration

PERSON_COLUMNS = (
    "contact_id",
    "person_id",
    "email",
    "email_address",
    "address_normalized",
    "handle",
    "user_id",
)


async def unregistered_tables(conn: AppConnection) -> list[str]:
    # By column name, and by any foreign key to `people` whatever its column is called
    # (quotes.contact_person_id once slipped past the names alone).
    cur = await conn.execute(
        "select distinct table_name::text as table_name from information_schema.columns"
        " where table_schema = 'public' and (column_name = any(%s)"
        " or column_name like '%%\\_contact\\_id')"
        " union"
        " select c.conrelid::regclass::text from pg_constraint c"
        " where c.contype = 'f' and c.confrelid = 'public.people'::regclass",
        (list(PERSON_COLUMNS),),
    )
    return sorted(
        row["table_name"] for row in await cur.fetchall() if not registered(row["table_name"])
    )


@pytest.fixture
async def world(owner_conn: AppConnection, test_database: HarnessDatabase) -> AsyncIterator[World]:
    db = Database(test_database.app_url, max_size=2)
    await db.open()
    try:
        yield World(
            await _seeded(owner_conn, db, "Utdrag A AB", "sales_b2b"),
            await _seeded(owner_conn, db, "Utdrag B AB", "sales_b2b"),
            db,
        )
    finally:
        await db.close()


async def message(
    owner: AppConnection,
    org: Org,
    subject: str,
    address: str,
    contact_id: str | None = None,
) -> None:
    async with in_context(owner, org_id=org.id):
        cur = await owner.execute(
            "insert into email_messages (organization_id, dedupe_key, direction, subject,"
            " body_text, from_address, sent_at) values (%s, %s, 'inbound', %s, %s, %s, now())"
            " returning id",
            (org.id, uuid.uuid4().hex, subject, f"Hej! {subject}", address.lower()),
        )
        row = await cur.fetchone()
        assert row is not None
        await owner.execute(
            "insert into email_participants (organization_id, email_message_id, role, address,"
            " contact_id) values (%s, %s, 'from', %s, %s)",
            (org.id, row["id"], address.lower(), contact_id),
        )


async def export(client: httpx.AsyncClient, org: Org, **body: Any) -> httpx.Response:
    return await client.post(f"/api/o/{org.slug}/gdpr/export", json=body)


def files(response: httpx.Response) -> dict[str, Any]:
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["content-disposition"].startswith("attachment;")
    out: dict[str, Any] = {}
    with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
        for name in archive.namelist():
            text = archive.read(name).decode("utf-8")
            out[name] = json.loads(text) if name.endswith(".json") else text
    return out


async def audits(owner: AppConnection, org: Org) -> list[dict[str, Any]]:
    async with in_context(owner, org_id=org.id):
        cur = await owner.execute(
            "select metadata from audit_log where organization_id = %s and action = 'gdpr.export'",
            (org.id,),
        )
        return [row["metadata"] for row in await cur.fetchall()]


async def test_every_table_with_personal_data_is_registered(owner_conn: AppConnection) -> None:
    assert await unregistered_tables(owner_conn) == []


async def test_a_new_table_with_a_contact_column_fails_the_registry_check(
    owner_conn: AppConnection,
) -> None:
    table = f"gdpr_probe_{uuid.uuid4().hex[:8]}"
    await owner_conn.execute(f"create table {table} (id uuid, contact_id uuid)")
    try:
        assert table in await unregistered_tables(owner_conn)
    finally:
        await owner_conn.execute(f"drop table {table}")


def test_unicode_and_punycode_addresses_are_the_same_subject() -> None:
    unicode = normalize_email(" Anna@Exempel-Å.example ")
    punycode = normalize_email("anna@" + "exempel-å.example".encode("idna").decode())
    assert unicode == punycode and unicode is not None and unicode.startswith("anna@xn--")


async def test_a_contact_extract_has_every_category(
    world: World,
    client: httpx.AsyncClient,
    app_conn: AppConnection,
    owner_conn: AppConnection,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    org = world.a
    await as_user(app_conn, client, org.member)
    company = (
        await client.post(f"/api/o/{org.slug}/companies", json={"name": "Ängsbacka Trä AB"})
    ).json()["company"]
    person = (
        await client.post(
            f"/api/o/{org.slug}/people",
            json={
                "first_name": "Åsa",
                "last_name": "Öberg",
                "company_id": company["id"],
                "emails": [{"email": "asa.oberg@angsbacka.test"}],
            },
        )
    ).json()["person"]
    pid = person["id"]
    await client.patch(
        f"/api/o/{org.slug}/people/{pid}",
        json={"changes": [{"field": "job_title", "expected": None, "value": "Ekonomichef"}]},
    )
    stages = (await client.get(f"/api/o/{org.slug}/pipelines")).json()["pipelines"][0]["stages"]
    await client.post(
        f"/api/o/{org.slug}/deals",
        json={"name": "Årsavtal", "primary_contact_id": pid, "stage_id": stages[0]["id"]},
    )
    response = await client.post(
        f"/api/o/{org.slug}/tasks",
        json={"title": "Ring Åsa", "links": [{"entity_type": "person", "id": pid}]},
    )
    assert response.status_code == 201, response.text
    await client.post(
        f"/api/o/{org.slug}/notes",
        json={
            "body": {"type": "doc", "content": [
                {"type": "paragraph", "content": [{"type": "text", "text": "Träffade Åsa."}]}
            ]},
            "links": [{"entity_type": "person", "id": pid}],
        },
    )  # fmt: skip
    await message(owner_conn, org, "Offert på årsavtal", "asa.oberg@angsbacka.test")

    await as_user(app_conn, client, org.member)
    assert (await export(client, org, contact_id=pid)).status_code == 403
    await as_user(app_conn, client, org.admin)
    # The export builds its file in memory: nothing lands in the temp directory. This
    # test's own directory, so files of other xdist workers cannot fail the check (#362).
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    out = files(await export(client, org, contact_id=pid))

    assert out["kontakt.json"]["first_name"] == "Åsa" and out["kontakt.json"]["legal_basis"]
    assert out["kontakt.json"]["emails"][0]["email"] == "asa.oberg@angsbacka.test"
    assert any(e["field"] == "job_title" for e in out["historik.json"])
    relations = out["relationer.json"]
    assert relations["company"]["name"] == "Ängsbacka Trä AB"
    assert relations["deals"][0]["name"] == "Årsavtal"
    assert relations["tasks"][0]["title"] == "Ring Åsa"
    assert relations["notes"][0]["body_text"].startswith("Träffade Åsa")
    assert out["epost.json"][0]["subject"] == "Offert på årsavtal"
    assert out["uppfoljning.json"] == {"follow_ups": [], "outreach_events": []}
    for heading in ("Uppgifter om dig", "Varifrån uppgifterna kommer", "Rättslig grund",
                    "Hur länge vi sparar uppgifterna"):  # fmt: skip
        assert heading in out["sammanfattning.html"]
    [audit] = await audits(owner_conn, org)
    assert audit["subject_id"] == pid and audit["counts"]["epost"] == 1
    assert "angsbacka" not in json.dumps(audit) and "Åsa" not in json.dumps(audit)
    assert os.listdir(tmp_path) == []


async def test_an_unlinked_participant_address_is_found_and_exported(
    world: World, client: httpx.AsyncClient, app_conn: AppConnection, owner_conn: AppConnection
) -> None:
    org = world.a
    await message(owner_conn, org, "Fråga om pris", "Okand@Exempel-Å.example")
    await as_user(app_conn, client, org.admin)
    punycode = "okand@" + "exempel-å.example".encode("idna").decode()

    found = (
        await client.get(f"/api/o/{org.slug}/gdpr/subjects", params={"email": punycode})
    ).json()
    out = files(await export(client, org, email="okand@exempel-å.example"))

    assert found["contacts"] == [] and found["unlinked_messages"] == 1
    assert [m["subject"] for m in out["epost.json"]] == ["Fråga om pris"]
    [audit] = await audits(owner_conn, org)
    assert audit["subject_type"] == "email" and len(audit["email_hmac"]) == 64
    assert "okand" not in json.dumps(audit)


async def test_another_organization_is_a_separate_controller(
    world: World, client: httpx.AsyncClient, app_conn: AppConnection, owner_conn: AppConnection
) -> None:
    ids = {}
    for org in (world.a, world.b):
        await as_user(app_conn, client, org.member)
        response = await client.post(
            f"/api/o/{org.slug}/people",
            json={"first_name": "Åsa", "emails": [{"email": "asa@delad.test"}]},
        )
        ids[org.slug] = response.json()["person"]["id"]
    await message(owner_conn, world.b, "Bara i B", "asa@delad.test", ids[world.b.slug])

    await as_user(app_conn, client, world.a.admin)
    out = files(await export(client, world.a, contact_id=ids[world.a.slug]))
    foreign = await export(client, world.a, contact_id=ids[world.b.slug])

    assert out["epost.json"] == [] and "Bara i B" not in json.dumps(out)
    assert ids[world.b.slug] not in json.dumps(out)
    assert foreign.status_code == 404


async def test_a_member_extract_has_memberships_and_actions_but_no_secrets(
    world: World, client: httpx.AsyncClient, app_conn: AppConnection, owner_conn: AppConnection
) -> None:
    org = world.a
    await as_user(app_conn, client, org.member)
    await client.post(f"/api/o/{org.slug}/companies", json={"name": "Medlemmens Bolag AB"})
    await as_user(app_conn, client, org.admin)

    response = await export(client, org, user_id=str(org.member))
    out = files(response)

    assert out["medlemskap.json"][0]["role"] == "member"
    assert any(a["action"] == "http.request" for a in out["granskningslogg.json"])
    assert set(out["granskningslogg.json"][0]) == {"occurred_at", "action"}
    assert out["poster.json"]["companies"][0]["name"] == "Medlemmens Bolag AB"
    raw = json.dumps(out)
    for secret in ("password_hash", "token", "$argon2", "session"):
        assert secret not in raw, secret
    stranger = await export(client, org, user_id=str(uuid.uuid4()))
    assert stranger.status_code == 404


async def test_exports_are_rate_limited(
    world: World, client: httpx.AsyncClient, app_conn: AppConnection
) -> None:
    org = world.a
    await as_user(app_conn, client, org.owner)
    statuses = [
        (await export(client, org, email=f"x{i}@exempel.test")).status_code for i in range(11)
    ]
    assert statuses[:10] == [200] * 10 and statuses[10] == 429
