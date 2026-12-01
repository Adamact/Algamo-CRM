"""Snabbregistrera kontakt (#65): parse, matches, save, privacy of the pasted text."""

import logging
import socket
from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest

from crm.core.db import Database
from integration.conftest import AppConnection, HarnessDatabase
from integration.kunder.test_deals import World, _seeded
from integration.tenancy import in_context
from integration.test_members import Org, as_user

pytestmark = pytest.mark.integration

SENTINEL = "ZZ-SIGNATUR-4711"
SIGNATURE = f"""Hej!

Med vänliga hälsningar
Anna Berg
Inköpschef
Exempel Grossisten AB
Mobil: 070-174 06 05
anna.berg@exempelgrossisten.test
www.exempelgrossisten.test
{SENTINEL}
"""


@pytest.fixture
async def world(owner_conn: AppConnection, test_database: HarnessDatabase) -> AsyncIterator[World]:
    db = Database(test_database.app_url, max_size=2)
    await db.open()
    try:
        yield World(
            await _seeded(owner_conn, db, "Snabb A AB", "sales_b2b"),
            await _seeded(owner_conn, db, "Snabb B AB", "sales_b2b"),
            db,
        )
    finally:
        await db.close()


async def parse(client: httpx.AsyncClient, org: Org, text: str) -> dict[str, Any]:
    response = await client.post(f"/api/o/{org.slug}/quick-add/parse", json={"text": text})
    assert response.status_code == 200, response.text
    return response.json()


async def save(client: httpx.AsyncClient, org: Org, **body: Any) -> httpx.Response:
    return await client.post(f"/api/o/{org.slug}/quick-add/save", json=body)


async def contains_sentinel(owner: AppConnection, org: Org) -> list[str]:
    """Every table of the organization whose rows mention the sentinel."""
    found = []
    async with in_context(owner, org_id=org.id):
        cur = await owner.execute(
            "select table_name from information_schema.columns where table_schema = 'public'"
            " and column_name = 'organization_id'"
        )
        tables = [row["table_name"] for row in await cur.fetchall()]
        for table in tables:
            cur = await owner.execute(
                f"select count(*) as n from {table} t where t::text like %s",  # noqa: S608
                (f"%{SENTINEL}%",),
            )
            row = await cur.fetchone()
            if row and row["n"]:
                found.append(table)
    return found


async def test_parse_finds_the_fields_and_matches_only_this_organization(
    world: World, client: httpx.AsyncClient, app_conn: AppConnection
) -> None:
    for org in (world.a, world.b):
        await as_user(app_conn, client, org.member)
        response = await client.post(
            f"/api/o/{org.slug}/companies",
            json={"name": "Exempel Grossisten AB", "domain": "exempelgrossisten.test"},
        )
        assert response.status_code == 201, response.text
    await as_user(app_conn, client, world.b.member)
    await client.post(
        f"/api/o/{world.b.slug}/people",
        json={"first_name": "Anna", "emails": [{"email": "anna.berg@exempelgrossisten.test"}]},
    )
    await as_user(app_conn, client, world.a.member)

    result = await parse(client, world.a, SIGNATURE)

    assert result["contact"] == {
        "email": "anna.berg@exempelgrossisten.test",
        "mobile_phone": "+46701740605",
        "job_title": "Inköpschef",
        "first_name": "Anna",
        "last_name": "Berg",
    }
    assert result["company"]["name"] == "Exempel Grossisten AB"
    assert result["company"]["domain"] == "exempelgrossisten.test"
    assert result["existing_person"] is None  # B's Anna is not A's
    assert result["company_match"]["name"] == "Exempel Grossisten AB"


async def test_save_creates_contact_and_company_with_provenance_and_quick_add_history(
    world: World, client: httpx.AsyncClient, app_conn: AppConnection, owner_conn: AppConnection
) -> None:
    org = world.a
    await as_user(app_conn, client, org.member)
    parsed = await parse(client, org, SIGNATURE)

    response = await save(
        client,
        org,
        contact=parsed["contact"],
        company_mode="new",
        company=parsed["company"],
        text=SIGNATURE,
    )

    assert response.status_code == 201, response.text
    person = response.json()["person"]
    assert person["company"]["name"] == "Exempel Grossisten AB"
    assert person["data_source"] == "manual" and person["data_source_detail"] == "Snabbregistrering"
    async with in_context(owner_conn, org_id=org.id):
        cur = await owner_conn.execute(
            "select source from record_events where entity_id = %s and action = 'created'",
            (person["id"],),
        )
        assert await cur.fetchone() == {"source": "quick_add"}
    # The text was sent but not asked to be kept: it is nowhere.
    assert await contains_sentinel(owner_conn, org) == []

    # Parsing the same signature again now finds the contact and the company.
    again = await parse(client, org, SIGNATURE)
    assert again["existing_person"]["id"] == person["id"]
    assert again["company_match"]["id"] == person["company"]["id"]


async def test_the_note_is_the_only_way_the_text_is_stored(
    world: World,
    client: httpx.AsyncClient,
    app_conn: AppConnection,
    owner_conn: AppConnection,
    caplog: pytest.LogCaptureFixture,
) -> None:
    org = world.a
    caplog.set_level(logging.DEBUG)
    await as_user(app_conn, client, org.member)
    parsed = await parse(client, org, SIGNATURE)
    assert SENTINEL not in caplog.text

    response = await save(client, org, contact=parsed["contact"], text=SIGNATURE, save_note=True)

    assert response.status_code == 201, response.text
    # Only the note, and the note's own history.
    assert set(await contains_sentinel(owner_conn, org)) <= {"notes", "record_events"}
    async with in_context(owner_conn, org_id=org.id):
        cur = await owner_conn.execute(
            "select distinct entity_type from record_events where organization_id = %s"
            " and record_events::text like %s",
            (org.id, f"%{SENTINEL}%"),
        )
        assert [row["entity_type"] for row in await cur.fetchall()] == ["note"]
    assert SENTINEL not in caplog.text


async def test_update_existing_fills_only_empty_fields(
    world: World, client: httpx.AsyncClient, app_conn: AppConnection
) -> None:
    org = world.a
    await as_user(app_conn, client, org.member)
    response = await client.post(
        f"/api/o/{org.slug}/people",
        json={
            "first_name": "Anna",
            "job_title": "Ekonomichef",
            "emails": [{"email": "anna.berg@exempelgrossisten.test"}],
        },
    )
    existing = response.json()["person"]
    parsed = await parse(client, org, SIGNATURE)
    assert parsed["existing_person"]["id"] == existing["id"]

    response = await save(client, org, contact=parsed["contact"], update_person_id=existing["id"])

    assert response.status_code == 200, response.text
    updated = response.json()["person"]
    assert updated["job_title"] == "Ekonomichef"  # kept
    assert updated["last_name"] == "Berg" and updated["mobile_phone"] == "+46701740605"


async def test_free_mail_never_matches_a_company(
    world: World, client: httpx.AsyncClient, app_conn: AppConnection
) -> None:
    org = world.a
    await as_user(app_conn, client, org.member)
    address = "karin" + "@" + "gmail.com"
    result = await parse(client, org, f"Mvh\nKarin Söderberg\n{address}")

    assert result["company_match"] is None and "domain" not in result["company"]


async def test_no_outbound_connection_is_made(
    world: World,
    client: httpx.AsyncClient,
    app_conn: AppConnection,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    org = world.a
    await as_user(app_conn, client, org.member)
    real_connect = socket.socket.connect

    def local_only(self: socket.socket, address: Any) -> Any:
        host = address[0] if isinstance(address, tuple) else str(address)
        if host not in ("127.0.0.1", "::1", "localhost"):
            raise AssertionError(f"outbound connection to {host}")
        return real_connect(self, address)

    monkeypatch.setattr(socket.socket, "connect", local_only)
    text = "Mvh\nIda Wallin\nhttps://se.linkedin.com/in/ida-wallin-1a2b3c\nida@wallins.test"

    result = await parse(client, org, text)

    assert result["contact"]["linkedin_url"].endswith("/in/ida-wallin-1a2b3c")


async def test_oversized_text_is_refused_without_echo(
    world: World, client: httpx.AsyncClient, app_conn: AppConnection
) -> None:
    org = world.a
    await as_user(app_conn, client, org.member)

    response = await client.post(
        f"/api/o/{org.slug}/quick-add/parse", json={"text": SENTINEL * 3000}
    )

    assert response.status_code in (413, 422)
    assert SENTINEL not in response.text
