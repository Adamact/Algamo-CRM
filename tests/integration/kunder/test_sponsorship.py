"""Sponsorship packages, seasons and contributions (#49)."""

from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any

import httpx
import pytest

from crm.core import clock
from crm.core.db import Database
from crm.kunder.templates import seed_kunder_defaults
from crm.tenant.tx import system_tx
from integration.conftest import AppConnection, HarnessDatabase
from integration.isolation.schema_checks import table_violations
from integration.tenancy import in_context
from integration.test_members import Org, as_user, make_org

pytestmark = pytest.mark.integration


@dataclass(frozen=True)
class World:
    sponsor: Org  # a partner organization: sponsorship template
    sales: Org  # sales_b2b only


@pytest.fixture
async def world(owner_conn: AppConnection, test_database: HarnessDatabase) -> AsyncIterator[World]:
    sponsor = await make_org(owner_conn, "Sponsring AB")
    sales = await make_org(owner_conn, "Försäljning AB")
    db = Database(test_database.app_url, max_size=1)
    await db.open()
    try:
        async with system_tx(db, sponsor.id) as conn:
            await seed_kunder_defaults(conn, sponsor.id, "sponsorship")
        async with system_tx(db, sales.id) as conn:
            await seed_kunder_defaults(conn, sales.id, "sales_b2b")
    finally:
        await db.close()
    yield World(sponsor, sales)


def url(org: Org, path: str) -> str:
    return f"/api/o/{org.slug}/{path}"


async def ok(response: httpx.Response) -> Any:
    assert response.status_code in (200, 201, 204), response.text
    return response.json() if response.status_code != 204 else None


async def packages(client: httpx.AsyncClient, org: Org) -> dict[str, dict[str, Any]]:
    data = await ok(await client.get(url(org, "sponsorship-packages")))
    return {p["name"]: p for p in data["packages"]}


async def new_deal(client: httpx.AsyncClient, org: Org, **values: Any) -> dict[str, Any]:
    return (await ok(await client.post(url(org, "deals"), json={"name": "Sponsor", **values})))[
        "deal"
    ]


async def deal_events(owner: AppConnection, org: Org, deal_id: str) -> list[dict[str, Any]]:
    async with in_context(owner, org_id=org.id):
        cur = await owner.execute(
            "select action, field, old_value, new_value from record_events"
            " where organization_id = %s and entity_id = %s order by occurred_at, id",
            (org.id, deal_id),
        )
        return list(await cur.fetchall())


async def test_tables_pass_the_isolation_schema_checks(owner_conn: AppConnection) -> None:
    for table in ("sponsorship_packages", "deal_contributions"):
        assert await table_violations(owner_conn, "public", table) == [], table


async def test_template_packages_and_settings_rights(
    client: httpx.AsyncClient, app_conn: AppConnection, world: World
) -> None:
    await as_user(app_conn, client, world.sponsor.member)
    assert list(await packages(client, world.sponsor)) == ["Guld", "Silver", "Brons", "Supporter"]
    # A Medlem cannot edit packages.
    assert (
        await client.post(url(world.sponsor, "sponsorship-packages"), json={"name": "Platina"})
    ).status_code == 403

    await as_user(app_conn, client, world.sponsor.admin)
    created = await ok(
        await client.post(
            url(world.sponsor, "sponsorship-packages"),
            json={"name": "Platina", "min_amount_minor": 5_000_000},
        )
    )
    platina = created["package"]
    taken = await client.post(url(world.sponsor, "sponsorship-packages"), json={"name": "guld"})
    assert taken.status_code == 409
    order = [p["id"] for p in (await packages(client, world.sponsor)).values()]
    reordered = await ok(
        await client.post(
            url(world.sponsor, "sponsorship-packages/reorder"),
            json={"ids": [platina["id"], *[i for i in order if i != platina["id"]]]},
        )
    )
    assert reordered["packages"][0]["name"] == "Platina"
    # An organization without a sponsorship template has no packages.
    await as_user(app_conn, client, world.sales.admin)
    assert await packages(client, world.sales) == {}


async def test_package_and_season_only_on_sponsorship_deals(
    client: httpx.AsyncClient, app_conn: AppConnection, world: World
) -> None:
    await as_user(app_conn, client, world.sponsor.member)
    guld = (await packages(client, world.sponsor))["Guld"]
    deal = await new_deal(
        client, world.sponsor, sponsorship_package_id=guld["id"], season="2026/27"
    )
    assert deal["season"] == "2026/27" and deal["sponsorship_package"]["name"] == "Guld"
    assert deal["pipeline_kind"] == "sponsorship"

    for season in ("2026/28", "26/27", "2026-27"):
        bad = await client.post(url(world.sponsor, "deals"), json={"name": "Fel", "season": season})
        assert bad.status_code == 422, season

    await as_user(app_conn, client, world.sales.member)
    sales = await client.post(url(world.sales, "deals"), json={"name": "Sälj", "season": "2026/27"})
    assert sales.status_code == 422 and sales.json()["error"]["reason"] == ("not_sponsorship")
    plain = await new_deal(client, world.sales)
    contribution = await client.post(
        url(world.sales, f"deals/{plain['id']}/contributions"),
        json={"type": "money", "description": "Pengar", "estimated_value_minor": 100},
    )
    assert contribution.status_code == 422

    # A deactivated package stays on its deals but cannot be chosen for new ones.
    await as_user(app_conn, client, world.sponsor.admin)
    await ok(
        await client.patch(
            url(world.sponsor, f"sponsorship-packages/{guld['id']}"), json={"is_active": False}
        )
    )
    refused = await client.post(
        url(world.sponsor, "deals"), json={"name": "Ny", "sponsorship_package_id": guld["id"]}
    )
    assert refused.status_code == 422
    kept = await ok(await client.get(url(world.sponsor, f"deals/{deal['id']}")))
    assert kept["deal"]["sponsorship_package"] == {
        "id": guld["id"],
        "name": "Guld",
        "is_active": False,
    }
    in_use = await client.delete(url(world.sponsor, f"sponsorship-packages/{guld['id']}"))
    assert in_use.status_code == 409


async def test_contributions_decide_the_amount_with_history(
    client: httpx.AsyncClient, owner_conn: AppConnection, app_conn: AppConnection, world: World
) -> None:
    org = world.sponsor
    await as_user(app_conn, client, org.member)
    deal = await new_deal(client, org, amount="990 kr", amount_interval="monthly")
    base = url(org, f"deals/{deal['id']}/contributions")

    money = (
        await ok(
            await client.post(
                base,
                json={
                    "type": "money",
                    "description": "Kontant",
                    "estimated_value_minor": 2_000_000,
                },
            )
        )
    )["contribution"]
    material = (
        await ok(
            await client.post(
                base,
                json={
                    "type": "product",
                    "description": "Material",
                    "estimated_value_minor": 1_500_000,
                    "status": "received",
                },
            )
        )
    )["contribution"]
    assert material["received_at"] == clock.today().isoformat()

    current = (await ok(await client.get(url(org, f"deals/{deal['id']}"))))["deal"]
    assert current["amount_minor"] == 3_500_000 and current["amount_interval"] == "one_time"
    assert current["contribution_count"] == 2

    # The amount cannot be edited directly while contributions decide it.
    locked = await client.patch(
        url(org, f"deals/{deal['id']}"),
        json={"changes": [{"field": "amount_minor", "expected": 3_500_000, "value": 1}]},
    )
    assert locked.status_code == 422

    await ok(await client.patch(f"{base}/{money['id']}", json={"estimated_value_minor": 1_000_000}))
    await ok(await client.delete(f"{base}/{material['id']}"))
    after_delete = (await ok(await client.get(url(org, f"deals/{deal['id']}"))))["deal"]
    assert after_delete["amount_minor"] == 1_000_000
    await ok(await client.post(f"{base}/{material['id']}/restore"))
    restored = (await ok(await client.get(url(org, f"deals/{deal['id']}"))))["deal"]
    assert restored["amount_minor"] == 2_500_000

    listed = (await ok(await client.get(base)))["contributions"]
    assert [c["description"] for c in listed] == ["Kontant", "Material"]

    amounts = [
        (e["old_value"], e["new_value"])
        for e in await deal_events(owner_conn, org, deal["id"])
        if e["field"] == "amount_minor"
    ]
    assert amounts == [
        (99000, 2_000_000),
        (2_000_000, 3_500_000),
        (3_500_000, 2_500_000),
        (2_500_000, 1_000_000),
        (1_000_000, 2_500_000),
    ]

    timeline = await ok(await client.get(url(org, f"timeline/deal/{deal['id']}")))
    keys = [i["payload"]["message_key"] for i in timeline["items"] if i["kind"] == "child"]
    assert "kunder.child.contributionAdded.product" in keys
    assert "kunder.child.contributionRemoved.product" in keys
    assert "kunder.child.contributionRestored.product" in keys

    # A Läsare can edit neither contributions nor packages.
    await as_user(app_conn, client, org.reader)
    assert (await client.post(base, json={"type": "money", "description": "X"})).status_code == 403
    assert (await client.get(base)).status_code == 200
