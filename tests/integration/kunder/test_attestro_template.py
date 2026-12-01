"""The Attestro field template and tier hint (#48)."""

from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest

from crm.core.db import Database
from crm.kunder.field_templates import SystemContext, apply_field_template
from crm.kunder.templates import seed_kunder_defaults
from crm.tenant.tx import system_tx
from integration.conftest import AppConnection, HarnessDatabase
from integration.tenancy import in_context
from integration.test_members import Org, as_user, make_org

pytestmark = pytest.mark.integration


@pytest.fixture
async def orgs(
    owner_conn: AppConnection, test_database: HarnessDatabase
) -> AsyncIterator[tuple[Org, Org]]:
    a = await make_org(owner_conn, "Attestro A AB")
    b = await make_org(owner_conn, "Attestro B AB")
    db = Database(test_database.app_url, max_size=1)
    await db.open()
    try:
        for org in (a, b):
            async with system_tx(db, org.id) as conn:
                await seed_kunder_defaults(conn, org.id, "sales_b2b")
        for _ in range(2):  # twice: nothing changes the second time
            async with system_tx(db, a.id) as conn:
                await apply_field_template(conn, SystemContext.for_org(a.id), "attestro")  # type: ignore[arg-type]
    finally:
        await db.close()
    yield a, b


def url(org: Org, path: str) -> str:
    return f"/api/o/{org.slug}/{path}"


async def ok(response: httpx.Response) -> Any:
    assert response.status_code in (200, 201), response.text
    return response.json()


async def test_the_template_creates_the_four_fields_once(
    client: httpx.AsyncClient, app_conn: AppConnection, orgs: tuple[Org, Org]
) -> None:
    a, _ = orgs
    await as_user(app_conn, client, a.admin)
    fields = (await ok(await client.get(url(a, "custom-fields"))))["fields"]
    assert [(f["key"], f["label"], f["type"]) for f in fields] == [
        ("invoices_per_month", "Fakturor/mån", "number"),
        ("accounting_system", "Bokföringssystem", "select"),
        ("accounting_system_other", "Annat bokföringssystem", "text"),
        ("estimated_tier", "Uppskattad nivå", "select"),
    ]
    assert {f["source_template"] for f in fields} == {"attestro"}
    other = next(f for f in fields if f["key"] == "accounting_system_other")
    assert other["visible_when"] == {"field_key": "cf_accounting_system", "equals": "other"}

    meta = await ok(await client.get(url(a, "meta/company")))
    by_name = {f["name"]: f for f in meta["fields"]}
    assert [o["value"] for o in by_name["cf_accounting_system"]["options"]] == [
        "fortnox",
        "spiris",
        "other",
    ]
    tier = by_name["cf_estimated_tier"]
    assert [(o["value"], o["label"]) for o in tier["options"]][1] == (
        "tier_300",
        "300 fakturor/mån",
    )
    assert tier["hint"]["kind"] == "attestro_tier"
    assert tier["hint"]["source_field"] == "cf_invoices_per_month"
    assert tier["hint"]["tiers"][0] == {"max": 100, "value": "tier_100"}
    assert by_name["cf_invoices_per_month"]["hint"] is None


async def test_using_the_suggestion_is_a_user_edit_with_history(
    client: httpx.AsyncClient,
    owner_conn: AppConnection,
    app_conn: AppConnection,
    orgs: tuple[Org, Org],
) -> None:
    a, _ = orgs
    await as_user(app_conn, client, a.member)
    company = (
        await ok(
            await client.post(
                url(a, "companies"),
                json={
                    "name": "Exempel Grossisten AB",
                    "custom_fields": {"invoices_per_month": 250},
                },
            )
        )
    )["company"]
    assert company["cf_invoices_per_month"] == 250 and company["cf_estimated_tier"] is None
    used = await ok(
        await client.patch(
            url(a, f"companies/{company['id']}"),
            json={
                "changes": [{"field": "cf_estimated_tier", "expected": None, "value": "tier_300"}]
            },
        )
    )
    assert used["company"]["cf_estimated_tier"] == "tier_300"
    async with in_context(owner_conn, org_id=a.id):
        cur = await owner_conn.execute(
            "select old_value, new_value, actor_user_id from record_events"
            " where entity_id = %s and field = 'custom_fields.estimated_tier'",
            (company["id"],),
        )
        [row] = await cur.fetchall()
        assert (row["old_value"], row["new_value"], row["actor_user_id"]) == (
            None,
            "tier_300",
            a.member,
        )
        cur = await owner_conn.execute(
            "select count(*) as n from audit_log where organization_id = %s"
            " and action = 'http.request' and actor_user_id = %s",
            (a.id, a.member),
        )
        assert (await cur.fetchone())["n"] >= 2

    # The other system's text stays when the system changes.
    await ok(
        await client.patch(
            url(a, f"companies/{company['id']}"),
            json={
                "changes": [
                    {"field": "cf_accounting_system", "expected": None, "value": "other"},
                    {"field": "cf_accounting_system_other", "expected": None, "value": "Eget"},
                ]
            },
        )
    )
    after = await ok(
        await client.patch(
            url(a, f"companies/{company['id']}"),
            json={
                "changes": [
                    {"field": "cf_accounting_system", "expected": "other", "value": "fortnox"}
                ]
            },
        )
    )
    assert after["company"]["cf_accounting_system_other"] == "Eget"


async def test_another_organization_has_none_of_it(
    client: httpx.AsyncClient, app_conn: AppConnection, orgs: tuple[Org, Org]
) -> None:
    _, b = orgs
    await as_user(app_conn, client, b.admin)
    meta = await ok(await client.get(url(b, "meta/company")))
    assert not [f for f in meta["fields"] if f["name"].startswith("cf_") or f.get("hint")]
    assert (await ok(await client.get(url(b, "custom-fields"))))["fields"] == []
    entities = (await ok(await client.get(url(b, "meta/entities"))))["entities"]
    company = next(e for e in entities if e["entity_type"] == "company")
    assert company["fields"]["custom_fields"]["custom"] == {}
