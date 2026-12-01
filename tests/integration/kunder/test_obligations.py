"""Sponsor return obligations (Motprestationer, #50)."""

import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import httpx
import pytest

from crm.core import clock
from crm.core.db import Database
from crm.kunder import obligations
from crm.kunder.templates import seed_kunder_defaults
from crm.tenant.tx import system_tx
from integration.conftest import AppConnection, HarnessDatabase
from integration.isolation.allowlist import ALLOWLIST
from integration.isolation.schema_checks import table_violations
from integration.tenancy import in_context
from integration.test_members import Org, as_user, make_org

pytestmark = pytest.mark.integration


@dataclass(frozen=True)
class World:
    sponsor: Org
    sales: Org
    db: Database


@pytest.fixture
async def world(owner_conn: AppConnection, test_database: HarnessDatabase) -> AsyncIterator[World]:
    sponsor = await make_org(owner_conn, "Motprestation AB")
    sales = await make_org(owner_conn, "Sälj AB")
    db = Database(test_database.app_url, max_size=2)
    await db.open()
    try:
        async with system_tx(db, sponsor.id) as conn:
            await seed_kunder_defaults(conn, sponsor.id, "sponsorship")
        async with system_tx(db, sales.id) as conn:
            await seed_kunder_defaults(conn, sales.id, "sales_b2b")
        yield World(sponsor, sales, db)
    finally:
        await db.close()


def url(org: Org, path: str) -> str:
    return f"/api/o/{org.slug}/{path}"


async def ok(response: httpx.Response) -> Any:
    assert response.status_code in (200, 201, 204), response.text
    return response.json() if response.status_code != 204 else None


async def sponsor_deal(client: httpx.AsyncClient, org: Org, **values: Any) -> dict[str, Any]:
    company = (
        await ok(await client.post(url(org, "companies"), json={"name": "Exempel Sponsor AB"}))
    )["company"]
    body = {"name": "Sponsoravtal", "company_id": company["id"], **values}
    return (await ok(await client.post(url(org, "deals"), json=body)))["deal"]


async def add(client: httpx.AsyncClient, org: Org, deal_id: str, **values: Any) -> dict[str, Any]:
    body = {"type": "logo_placement", "description": "Logga på bilen", **values}
    response = await client.post(url(org, f"deals/{deal_id}/obligations"), json=body)
    return (await ok(response))["sponsor_obligation"]


async def patch(
    client: httpx.AsyncClient, org: Org, item: dict[str, Any], field: str, value: Any
) -> httpx.Response:
    return await client.patch(
        url(org, f"obligations/{item['id']}"),
        json={"changes": [{"field": field, "expected": item[field], "value": value}]},
    )


async def test_table_passes_the_isolation_schema_checks(owner_conn: AppConnection) -> None:
    found = await table_violations(owner_conn, "public", "sponsor_obligations")
    assert [v for v in found if (v.table, v.check) not in ALLOWLIST] == []


async def test_create_rules_and_evidence_links(
    client: httpx.AsyncClient, app_conn: AppConnection, world: World
) -> None:
    await as_user(app_conn, client, world.sponsor.member)
    deal = await sponsor_deal(client, world.sponsor)
    item = await add(client, world.sponsor, deal["id"], due_date="2026-12-15")
    # Ansvarig defaults to the creator; the company is the deal's.
    assert item["responsible_user_id"] == str(world.sponsor.member)
    assert item["company"]["name"] == "Exempel Sponsor AB" and item["status"] == "planned"

    bad = await client.post(
        url(world.sponsor, f"deals/{deal['id']}/obligations"),
        json={"type": "event", "description": "Event", "evidence_url": "http://example.com/x"},
    )
    assert bad.status_code == 422 and bad.json()["error"]["reason"] == "https"
    good = await patch(client, world.sponsor, item, "evidence_url", "https://example.com/bild")
    assert (await ok(good))["sponsor_obligation"]["evidence_url"] == "https://example.com/bild"

    # Another organization's member cannot be Ansvarig.
    foreign = await patch(
        client, world.sponsor, item, "responsible_user_id", str(world.sales.member)
    )
    assert foreign.status_code == 422

    await as_user(app_conn, client, world.sales.member)
    sales_deal = (await ok(await client.post(url(world.sales, "deals"), json={"name": "Sälj"})))[
        "deal"
    ]
    refused = await client.post(
        url(world.sales, f"deals/{sales_deal['id']}/obligations"),
        json={"type": "event", "description": "Event"},
    )
    assert refused.status_code == 422
    # The other organization cannot see or change it.
    assert (await patch(client, world.sales, item, "status", "delivered")).status_code == 404
    assert (await client.get(url(world.sales, "records/sponsor_obligation"))).json()["rows"] == []


async def test_delivered_status_history_on_deal_and_company(
    client: httpx.AsyncClient, app_conn: AppConnection, world: World
) -> None:
    org = world.sponsor
    await as_user(app_conn, client, org.member)
    deal = await sponsor_deal(client, org)
    item = await add(client, org, deal["id"])

    delivered = (await ok(await patch(client, org, item, "status", "delivered")))[
        "sponsor_obligation"
    ]
    assert delivered["delivered_at"] == clock.today().isoformat()
    back = (await ok(await patch(client, org, delivered, "status", "in_progress")))[
        "sponsor_obligation"
    ]
    assert back["delivered_at"] is None

    for entity, record in (("deal", deal["id"]), ("company", deal["company_id"])):
        timeline = await ok(await client.get(url(org, f"timeline/{entity}/{record}")))
        keys = [i["payload"]["message_key"] for i in timeline["items"] if i["kind"] == "child"]
        assert "kunder.child.obligationStatus.delivered" in keys, entity
        assert "kunder.child.obligationAdded" in keys, entity

    assert (await client.delete(url(org, f"obligations/{item['id']}"))).status_code == 204
    listed = await ok(await client.get(url(org, f"deals/{deal['id']}/obligations")))
    assert listed["obligations"] == []
    restored = await ok(await client.post(url(org, f"obligations/{item['id']}/restore")))
    assert restored["sponsor_obligation"]["id"] == item["id"]


async def test_create_from_package_is_idempotent(
    client: httpx.AsyncClient, app_conn: AppConnection, world: World
) -> None:
    org = world.sponsor
    await as_user(app_conn, client, org.admin)
    packages = (await ok(await client.get(url(org, "sponsorship-packages"))))["packages"]
    guld = next(p for p in packages if p["name"] == "Guld")
    items = [
        {"id": str(uuid.uuid4()), "type": "logo_placement", "description": "Logga på bilen",
         "due_offset_days": 30},
        {"id": str(uuid.uuid4()), "type": "social_media_post", "description": "Tre inlägg"},
    ]  # fmt: skip
    await ok(
        await client.patch(
            url(org, f"sponsorship-packages/{guld['id']}"), json={"default_obligations": items}
        )
    )
    deal = await sponsor_deal(client, org, sponsorship_package_id=guld["id"], season="2026/27")
    listed = await ok(await client.get(url(org, f"deals/{deal['id']}/obligations")))
    assert listed["default_season_start"] == "2026-09-01"

    first = await ok(
        await client.post(
            url(org, f"deals/{deal['id']}/obligations/from-package"),
            json={"season_start": "2026-09-01"},
        )
    )
    assert {(o["description"], o["due_date"]) for o in first["created"]} == {
        ("Logga på bilen", "2026-10-01"),
        ("Tre inlägg", None),
    }
    again = await ok(
        await client.post(url(org, f"deals/{deal['id']}/obligations/from-package"), json={})
    )
    assert again["created"] == [] and len(again["obligations"]) == 2


async def test_overdue_turns_at_midnight_in_stockholm(
    client: httpx.AsyncClient, app_conn: AppConnection, world: World
) -> None:
    org = world.sponsor
    await as_user(app_conn, client, org.member)
    deal = await sponsor_deal(client, org)
    await add(client, org, deal["id"], due_date="2026-12-01")

    async def overdue_at(instant: datetime) -> bool:
        with clock.freeze(instant):
            async with system_tx(world.db, org.id) as conn:
                [row] = await obligations.list_for_deal(conn, _Ctx(org.id), uuid.UUID(deal["id"]))
        return row["overdue"]

    # 23:30 on 1 December in Stockholm: due today, not overdue; 00:30 on 2 December: overdue.
    assert await overdue_at(datetime(2026, 12, 1, 22, 30, tzinfo=UTC)) is False
    assert await overdue_at(datetime(2026, 12, 1, 23, 30, tzinfo=UTC)) is True


class _Ctx:
    def __init__(self, org_id: uuid.UUID) -> None:
        self.org = type("Org", (), {"id": org_id, "time_zone": "Europe/Stockholm"})()


async def test_bulk_change_owner_and_handover(
    client: httpx.AsyncClient, owner_conn: AppConnection, app_conn: AppConnection, world: World
) -> None:
    org = world.sponsor
    await as_user(app_conn, client, org.member)
    deal = await sponsor_deal(client, org)
    items = [await add(client, org, deal["id"], description=f"Inlägg {n}") for n in range(20)]
    ids = [i["id"] for i in items]

    # All or nothing: one foreign id fails the batch.
    bulk = url(org, "records/sponsor_obligation/bulk")
    refused = await client.post(
        bulk,
        json={"selection": {"ids": [*ids, str(uuid.uuid4())]}, "action": "set_owner",
              "params": {"user_id": str(org.admin)}},
    )  # fmt: skip
    assert refused.status_code == 404
    done = await ok(
        await client.post(
            bulk,
            json={"selection": {"ids": ids}, "action": "set_owner",
                  "params": {"user_id": str(org.admin)}},
        )
    )  # fmt: skip
    assert done["updated"] == 20
    async with in_context(owner_conn, org_id=org.id):
        cur = await owner_conn.execute(
            "select count(*) as n from record_events where organization_id = %s"
            " and entity_type = 'sponsor_obligation' and field = 'responsible_user_id'",
            (org.id,),
        )
        assert (await cur.fetchone())["n"] == 20
        cur = await owner_conn.execute(
            "select count(*) as n from audit_log where organization_id = %s"
            " and action = 'records.bulk_updated'",
            (org.id,),
        )
        assert (await cur.fetchone())["n"] == 1

    status = await ok(
        await client.post(
            bulk,
            json={"selection": {"ids": ids[:2]}, "action": "set_status",
                  "params": {"value": "delivered"}},
        )
    )  # fmt: skip
    assert status["updated"] == 2
    rows = (await ok(await client.get(url(org, f"deals/{deal['id']}/obligations"))))["obligations"]
    assert sum(1 for r in rows if r["delivered_at"]) == 2

    # A handover of the admin's records lists their open obligations (not delivered ones).
    await as_user(app_conn, client, org.owner)
    preview = await ok(await client.get(url(org, f"handover/preview/{org.admin}")))
    types = {t["entity_type"]: t for t in preview["types"]}
    assert len(types["sponsor_obligation"]["ids"]) == 18
