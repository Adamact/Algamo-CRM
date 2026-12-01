"""Global record search for the ⌘K menu (#51)."""

from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any

import httpx
import pytest

from crm.core.db import Database
from crm.kunder.templates import seed_kunder_defaults
from crm.tenant.tx import system_tx
from integration.conftest import AppConnection, HarnessDatabase
from integration.test_members import Org, as_user, make_org

pytestmark = pytest.mark.integration


@dataclass(frozen=True)
class World:
    a: Org
    b: Org


@pytest.fixture
async def world(owner_conn: AppConnection, test_database: HarnessDatabase) -> AsyncIterator[World]:
    a = await make_org(owner_conn, "Sök A AB")
    b = await make_org(owner_conn, "Sök B AB")
    db = Database(test_database.app_url, max_size=1)
    await db.open()
    try:
        for org in (a, b):
            async with system_tx(db, org.id) as conn:
                await seed_kunder_defaults(conn, org.id, "sales_b2b")
    finally:
        await db.close()
    yield World(a, b)


async def post(client: httpx.AsyncClient, org: Org, path: str, body: dict[str, Any]) -> Any:
    response = await client.post(f"/api/o/{org.slug}/{path}", json=body)
    if response.status_code == 409 and response.json()["error"]["code"] == "duplicate_candidates":
        # Similar names on purpose (ranking): acknowledge them as the dialog does (#42).
        seen = [c["id"] for c in response.json()["error"]["candidates"]]
        response = await client.post(
            f"/api/o/{org.slug}/{path}", json={**body, "acknowledged_duplicate_ids": seen}
        )
    assert response.status_code in (200, 201), response.text
    return response.json()


async def search(client: httpx.AsyncClient, org: Org, q: str) -> dict[str, list[dict]]:
    response = await client.get(f"/api/o/{org.slug}/search", params={"q": q})
    assert response.status_code == 200, response.text
    return response.json()["groups"]


async def test_groups_subtitles_and_normalized_matching(
    client: httpx.AsyncClient, app_conn: AppConnection, world: World
) -> None:
    org = world.a
    await as_user(app_conn, client, org.member)
    company = (
        await post(
            client,
            org,
            "companies",
            {"name": "Exempel Grossisten AB", "city": "Malmö", "org_number": "556677-8899"},
        )
    )["company"]
    await post(
        client,
        org,
        "people",
        {
            "first_name": "Åsa",
            "last_name": "Öberg",
            "job_title": "Inköpare",
            "company_id": company["id"],
            "phone": "070-174 06 52",
            "emails": [{"email": "asa.oberg@example.com"}],
        },
    )
    await post(
        client,
        org,
        "deals",
        {"name": "Attestro Kontroll", "company_id": company["id"], "amount": "990 kr"},
    )

    by_city = await search(client, org, "malmo")
    assert [c["name"] for c in by_city["company"]] == ["Exempel Grossisten AB"]
    assert by_city["company"][0]["city"] == "Malmö" and by_city["company"][0]["status"]

    # Org.nr without its dash, phone digits in any format, an accent-free name.
    assert [c["id"] for c in (await search(client, org, "5566778899"))["company"]] == [
        company["id"]
    ]
    assert [p["name"] for p in (await search(client, org, "0701740652"))["person"]] == ["Åsa Öberg"]
    people = (await search(client, org, "asa oberg"))["person"]
    assert people == [
        {
            "entity_type": "person",
            "id": people[0]["id"],
            "name": "Åsa Öberg",
            "company": "Exempel Grossisten AB",
            "job_title": "Inköpare",
        }
    ]
    assert [p["name"] for p in (await search(client, org, "oberg@example"))["person"]] == [
        "Åsa Öberg"
    ]

    # Deals match their own name and their company's.
    deals = (await search(client, org, "grossisten"))["deal"]
    assert [d["name"] for d in deals] == ["Attestro Kontroll"]
    assert deals[0]["stage"] == "Ny lead" and deals[0]["amount_minor"] == 99000

    empty = await search(client, org, "  ")
    assert empty == {"company": [], "person": [], "deal": []}


async def test_ranking_limit_and_deleted_records(
    client: httpx.AsyncClient, app_conn: AppConnection, world: World
) -> None:
    org = world.a
    await as_user(app_conn, client, org.member)
    for name in ("Bergs Bygg AB", "Berg", "Nordberg AB", "Bergman Fastigheter", "Östberga AB"):
        await post(client, org, "companies", {"name": name})
    names = [c["name"] for c in (await search(client, org, "berg"))["company"]]
    # Exact, then prefix, then the rest; at most five.
    assert names[0] == "Berg" and set(names[1:3]) == {"Bergs Bygg AB", "Bergman Fastigheter"}
    assert len(names) == 5

    for n in range(6):
        await post(client, org, "companies", {"name": f"Testbygg {n} AB"})
    assert len((await search(client, org, "testbygg"))["company"]) == 5

    gone = (await post(client, org, "companies", {"name": "Raderad Kund AB"}))["company"]
    delete = await client.post(
        f"/api/o/{org.slug}/records/company/delete", json={"ids": [gone["id"]]}
    )
    assert delete.status_code == 200, delete.text
    assert (await search(client, org, "raderad"))["company"] == []


async def test_other_organizations_records_never_match_or_resolve(
    client: httpx.AsyncClient, app_conn: AppConnection, world: World
) -> None:
    await as_user(app_conn, client, world.b.member)
    theirs = (await post(client, world.b, "companies", {"name": "Ängsbacka AB"}))["company"]
    await as_user(app_conn, client, world.a.member)
    mine = (await post(client, world.a, "companies", {"name": "Ängsbacka AB"}))["company"]
    deal = (await post(client, world.a, "deals", {"name": "Ängsbacka avtal"}))["deal"]

    found = (await search(client, world.a, "angsbacka"))["company"]
    assert [c["id"] for c in found] == [mine["id"]]

    response = await client.get(
        f"/api/o/{world.a.slug}/search/resolve",
        params={"ids": ",".join([deal["id"], theirs["id"], mine["id"]])},
    )
    assert response.status_code == 200, response.text
    records = response.json()["records"]
    assert [(r["entity_type"], r["id"]) for r in records] == [
        ("deal", deal["id"]),
        ("company", mine["id"]),
    ]
    bad = await client.get(f"/api/o/{world.a.slug}/search/resolve", params={"ids": "nej"})
    assert bad.status_code == 422
