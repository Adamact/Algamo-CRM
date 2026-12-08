"""Offerter (#119): quotes, tiers, numbering, history, stage sync, backfill and isolation."""

import asyncio
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any
from uuid import UUID

import httpx
import pytest
from psycopg import errors

from crm.core import clock
from crm.core.db import Database
from crm.kunder import quotes as quote_service
from crm.kunder.field_templates import SystemContext
from crm.kunder.quote_backfill import backfill_quotes
from crm.kunder.templates import seed_kunder_defaults
from crm.tenant.tx import system_tx
from integration.conftest import AppConnection, HarnessDatabase
from integration.isolation.schema_checks import table_violations
from integration.tenancy import in_context
from integration.test_members import Org, as_user, make_org

pytestmark = pytest.mark.integration


@dataclass(frozen=True)
class World:
    a: Org
    b: Org
    sponsor: Org
    db: Database


async def _seeded(owner: AppConnection, db: Database, name: str, template: str) -> Org:
    org = await make_org(owner, name)
    async with system_tx(db, org.id) as conn:
        await seed_kunder_defaults(conn, org.id, template)
    return org


@pytest.fixture
async def world(owner_conn: AppConnection, test_database: HarnessDatabase) -> AsyncIterator[World]:
    db = Database(test_database.app_url, max_size=25)
    await db.open()
    try:
        yield World(
            await _seeded(owner_conn, db, "Offert A AB", "sales_b2b"),
            await _seeded(owner_conn, db, "Offert B AB", "sales_b2b"),
            await _seeded(owner_conn, db, "Offert Sponsring", "sponsorship"),
            db,
        )
    finally:
        await db.close()


def url(org: Org, path: str) -> str:
    return f"/api/o/{org.slug}/{path}"


async def ok(response: httpx.Response) -> Any:
    assert response.status_code in (200, 201, 204), response.text
    return response.json() if response.status_code != 204 else None


def err(response: httpx.Response) -> dict[str, Any]:
    """The error body without its request id: `{code, field?, reason?}`."""
    body = dict(response.json()["error"])
    body.pop("request_id", None)
    return body


def field_error(response: httpx.Response) -> dict[str, Any]:
    body = err(response)
    return {"field": body.get("field"), "reason": body.get("reason")}


async def stages(client: httpx.AsyncClient, org: Org) -> dict[str, dict[str, Any]]:
    pipelines = (await ok(await client.get(url(org, "pipelines"))))["pipelines"]
    return {s["key"]: {**s, "pipeline_id": p["id"]} for p in pipelines for s in p["stages"]}


async def company(client: httpx.AsyncClient, org: Org, name: str = "Ängsbacka AB") -> str:
    response = await client.post(url(org, "companies"), json={"name": name})
    if response.status_code == 409:  # "Skapa ändå" past the duplicate check (#42)
        seen = [c["id"] for c in err(response)["candidates"]]
        response = await client.post(
            url(org, "companies"), json={"name": name, "acknowledged_duplicate_ids": seen}
        )
    data = await ok(response)
    return str(data["company"]["id"])


async def deal(
    client: httpx.AsyncClient, org: Org, *, with_company: bool = True, **values: Any
) -> dict[str, Any]:
    if with_company:
        values.setdefault("company_id", await company(client, org))
    body = {"name": "Attestro Kontroll", "amount_minor": 99_000, **values}
    return (await ok(await client.post(url(org, "deals"), json=body)))["deal"]


async def new_quote(client: httpx.AsyncClient, org: Org, deal_id: str, **values: Any) -> Any:
    return (await ok(await client.post(url(org, "quotes"), json={"deal_id": deal_id, **values})))[
        "quote"
    ]


async def events(owner: AppConnection, org: Org, entity_id: str) -> list[dict[str, Any]]:
    async with in_context(owner, org_id=org.id):
        cur = await owner.execute(
            "select action, field, old_value, new_value, actor_type, actor_user_id, source"
            " from record_events where organization_id = %s and entity_id = %s"
            " order by occurred_at, id",
            (org.id, entity_id),
        )
        return [dict(r) for r in await cur.fetchall()]


async def test_tables_pass_the_isolation_schema_checks(owner_conn: AppConnection) -> None:
    for table in ("quotes", "quote_tiers"):
        assert await table_violations(owner_conn, "public", table) == [], table


async def test_create_takes_defaults_from_the_deal_and_the_settings(
    client: httpx.AsyncClient, app_conn: AppConnection, owner_conn: AppConnection, world: World
) -> None:
    await as_user(app_conn, client, world.a.member)
    current = await deal(client, world.a, amount_interval="monthly")
    quote = await new_quote(client, world.a, current["id"])
    year = clock.today().year
    assert quote["quote_number"] == f"OFF-{year}-0001"
    assert quote["title"] == quote_service.default_title("Attestro Kontroll")
    assert quote["status"] == "draft"
    assert (quote["amount_minor"], quote["currency"], quote["billing_period"]) == (
        99_000,
        "SEK",
        "monthly",
    )
    assert quote["company_id"] == current["company_id"]
    assert quote["valid_until"] == (clock.today() + timedelta(days=30)).isoformat()
    assert quote["owner"]["id"] == str(world.a.member)
    history = await events(owner_conn, world.a, quote["id"])
    assert [(e["action"], e["actor_user_id"]) for e in history] == [("created", world.a.member)]
    async with in_context(owner_conn, org_id=world.a.id):
        cur = await owner_conn.execute(
            "select count(*) as n from audit_log where organization_id = %s"
            " and route = '/api/o/{org_slug}/quotes' and http_method = 'POST'",
            (world.a.id,),
        )
        assert await cur.fetchone() == {"n": 1}

    # The validity setting, and the next number.
    await as_user(app_conn, client, world.a.admin)
    await ok(
        await client.patch(
            url(world.a, "settings/sections/quotes"), json={"default_validity_days": 14}
        )
    )
    second = await new_quote(client, world.a, current["id"], title="  Ny offert  ")
    assert second["quote_number"] == f"OFF-{year}-0002"
    assert second["title"] == "Ny offert"
    assert second["valid_until"] == (clock.today() + timedelta(days=14)).isoformat()

    # Both quotes on the deal's and the company's lists.
    on_deal = await ok(await client.get(url(world.a, f"deals/{current['id']}/quotes")))
    on_company = await ok(
        await client.get(url(world.a, f"companies/{current['company_id']}/quotes"))
    )
    assert {q["id"] for q in on_deal["quotes"]} == {quote["id"], second["id"]}
    assert {q["id"] for q in on_company["quotes"]} == {quote["id"], second["id"]}


async def test_create_validates(
    client: httpx.AsyncClient, app_conn: AppConnection, world: World
) -> None:
    await as_user(app_conn, client, world.a.member)
    without_company = await deal(client, world.a, with_company=False)
    response = await client.post(url(world.a, "quotes"), json={"deal_id": without_company["id"]})
    assert (response.status_code, err(response)["code"]) == (422, "deal_without_company")
    current = await deal(client, world.a)
    for body, field, reason in (
        ({"amount_minor": -1}, "amount_minor", "negative"),
        ({"title": "   "}, "title", "required"),
        ({"status": "sent"}, "status", "read_only"),
        ({"quote_number": "OFF-1999-0001"}, "quote_number", "read_only"),
        ({"surprise": 1}, "surprise", "unknown"),
        ({"billing_period": "weekly"}, "billing_period", "invalid"),
        ({"invoice_volume_per_month": -5}, "invoice_volume_per_month", "negative"),
    ):
        response = await client.post(
            url(world.a, "quotes"), json={"deal_id": current["id"], **body}
        )
        assert response.status_code == 422, (body, response.text)
        assert field_error(response) == {"field": field, "reason": reason}, body
    # A read-only member cannot create.
    await as_user(app_conn, client, world.a.reader)
    response = await client.post(url(world.a, "quotes"), json={"deal_id": current["id"]})
    assert response.status_code == 403
    # Nothing was numbered by the refused creates.
    await as_user(app_conn, client, world.a.member)
    quote = await new_quote(client, world.a, current["id"])
    assert quote["quote_number"].endswith("-0001")


async def test_parallel_creates_get_unique_gapless_numbers_per_org_and_year(
    world: World,
) -> None:
    year = 2031

    async def allocate(org: Org) -> str:
        async with system_tx(world.db, org.id) as conn:
            number = await quote_service.next_quote_number(conn, org.id, year)
            await asyncio.sleep(0.01)  # hold the counter row while others queue
            return number

    numbers = await asyncio.gather(*(allocate(world.a) for _ in range(20)))
    assert sorted(numbers) == [f"OFF-{year}-{n:04d}" for n in range(1, 21)]
    # Independent per organization and per year.
    assert await allocate(world.b) == f"OFF-{year}-0001"
    async with system_tx(world.db, world.a.id) as conn:
        assert await quote_service.next_quote_number(conn, world.a.id, year + 1) == (
            f"OFF-{year + 1}-0001"
        )
    # A rolled-back allocation leaves no gap.
    with pytest.raises(RuntimeError):
        async with system_tx(world.db, world.a.id) as conn:
            await quote_service.next_quote_number(conn, world.a.id, year)
            raise RuntimeError("rollback")
    assert await allocate(world.a) == f"OFF-{year}-0021"


async def test_the_year_is_the_calendar_year_in_stockholm(world: World) -> None:
    # 23:30 UTC on New Year's Eve is already 2028 in Stockholm.
    with clock.freeze(datetime(2027, 12, 31, 23, 30, tzinfo=UTC)):
        async with system_tx(world.db, world.a.id) as conn:
            assert await quote_service.next_quote_number(conn, world.a.id) == "OFF-2028-0001"


async def test_patch_needs_the_current_version_and_writes_history(
    client: httpx.AsyncClient, app_conn: AppConnection, owner_conn: AppConnection, world: World
) -> None:
    await as_user(app_conn, client, world.a.admin)
    tier = (
        await ok(
            await client.post(
                url(world.a, "quote-tiers"),
                json={
                    "name": "Kontroll 300",
                    "default_amount_minor": 199_000,
                    "invoice_quota_per_month": 300,
                    "binding_months": 12,
                },
            )
        )
    )["tier"]
    await as_user(app_conn, client, world.a.member)
    current = await deal(client, world.a)
    quote = await new_quote(client, world.a, current["id"], tier_id=tier["id"])
    # The tier's defaults.
    assert (quote["amount_minor"], quote["invoice_volume_per_month"], quote["binding_months"]) == (
        199_000,
        300,
        12,
    )
    stale = await client.patch(
        url(world.a, f"quotes/{quote['id']}"),
        json={"values": {"amount_minor": 1}, "expected_updated_at": "2020-01-01T00:00:00Z"},
    )
    assert (stale.status_code, err(stale)["code"]) == (409, "stale_write")
    status = await client.patch(
        url(world.a, f"quotes/{quote['id']}"),
        json={"values": {"status": "sent"}, "expected_updated_at": quote["updated_at"]},
    )
    assert status.status_code == 422 and err(status)["reason"] == "read_only"
    unchanged = (await ok(await client.get(url(world.a, f"quotes/{quote['id']}"))))["quote"]
    assert unchanged["amount_minor"] == 199_000 and unchanged["status"] == "draft"

    await as_user(app_conn, client, world.a.admin)
    other = (await ok(await client.post(url(world.a, "quote-tiers"), json={"name": "Enterprise"})))[
        "tier"
    ]
    await as_user(app_conn, client, world.a.member)
    valid = date(2027, 3, 31)
    updated = (
        await ok(
            await client.patch(
                url(world.a, f"quotes/{quote['id']}"),
                json={
                    "values": {
                        "amount": "2 490 kr",
                        "valid_until": valid.isoformat(),
                        "tier_id": other["id"],
                    },
                    "expected_updated_at": quote["updated_at"],
                },
            )
        )
    )["quote"]
    assert updated["amount_minor"] == 249_000 and updated["tier"]["name"] == "Enterprise"
    changes = {
        e["field"]: (e["old_value"], e["new_value"], e["actor_user_id"])
        for e in await events(owner_conn, world.a, quote["id"])
        if e["action"] == "updated"
    }
    assert changes == {
        "amount_minor": (199_000, 249_000, world.a.member),
        "valid_until": (quote["valid_until"], valid.isoformat(), world.a.member),
        "tier_id": (tier["id"], other["id"], world.a.member),
    }
    # The edits also show on the Affär (#120): values for plain fields, the field for ids.
    on_deal = await ok(await client.get(url(world.a, f"timeline/deal/{current['id']}")))
    edits = {
        i["payload"]["params"].get("field"): i["payload"]
        for i in on_deal["items"]
        if i["kind"] == "child" and i["payload"]["message_key"].startswith("kunder.child.quoteCh")
    }
    amount = edits["fields.quote.amount"]
    assert amount["message_key"] == "kunder.child.quoteChangedFromTo"
    assert (amount["params"]["old"], amount["params"]["new"]) == (199_000, 249_000)
    assert (amount["params"]["money"], amount["params"]["currency"]) == (1, "SEK")
    valid_until = edits["fields.quote.valid_until"]["params"]
    assert (valid_until["old"], valid_until["new"]) == (quote["valid_until"], valid.isoformat())
    assert edits["fields.quote.tier"]["message_key"] == "kunder.child.quoteChanged"
    assert "old" not in edits["fields.quote.tier"]["params"]

    # Soft delete and restore are history too.
    await ok(await client.delete(url(world.a, f"quotes/{quote['id']}")))
    listed = await ok(await client.get(url(world.a, "quotes")))
    assert quote["id"] not in {q["id"] for q in listed["quotes"]}
    deleted = (await ok(await client.get(url(world.a, f"quotes/{quote['id']}"))))["quote"]
    assert deleted["deleted_at"] is not None
    await ok(await client.post(url(world.a, f"quotes/{quote['id']}/restore")))
    actions = [e["action"] for e in await events(owner_conn, world.a, quote["id"])]
    assert actions[-2:] == ["deleted", "restored"]


async def test_the_quote_panel_round_trip(
    client: httpx.AsyncClient, app_conn: AppConnection, world: World
) -> None:
    """The requests the Offerter panel (#120) sends: the amount the user typed as
    "12 500,50", parsed to öre in the browser; a save with only the changed fields and the
    version it read; and the histories the panel and the deal show."""
    await as_user(app_conn, client, world.a.member)
    current = await deal(client, world.a)
    quote = await new_quote(client, world.a, current["id"], amount_minor=1_250_050)
    assert quote["amount_minor"] == 1_250_050
    stored = (await ok(await client.get(url(world.a, f"quotes/{quote['id']}"))))["quote"]
    assert stored["amount_minor"] == 1_250_050
    # The API's own Swedish parser agrees with the browser's.
    typed = await new_quote(client, world.a, current["id"], amount="12 500,50")
    assert typed["amount_minor"] == 1_250_050

    saved = (
        await ok(
            await client.patch(
                url(world.a, f"quotes/{quote['id']}"),
                json={
                    "values": {"title": "Min rubrik", "amount_minor": 2_490_000},
                    "expected_updated_at": quote["updated_at"],
                },
            )
        )
    )["quote"]
    assert (saved["title"], saved["amount_minor"]) == ("Min rubrik", 2_490_000)
    # A second tab still holding the first version is refused, not overwritten.
    stale = await client.patch(
        url(world.a, f"quotes/{quote['id']}"),
        json={"values": {"title": "Annan"}, "expected_updated_at": quote["updated_at"]},
    )
    assert (stale.status_code, err(stale)["code"]) == (409, "stale_write")

    timeline = await ok(await client.get(url(world.a, f"timeline/quote/{quote['id']}")))
    changes = {
        c["field"]: (c["old"], c["new"])
        for i in timeline["items"]
        if i["kind"] == "history" and i["payload"]["action"] == "updated"
        for c in i["payload"]["changes"]
    }
    assert changes == {
        "title": (quote["title"], "Min rubrik"),
        "amount_minor": (1_250_050, 2_490_000),
    }
    assert {i["actor"]["user_id"] for i in timeline["items"]} == {str(world.a.member)}
    on_deal = await ok(await client.get(url(world.a, f"timeline/deal/{current['id']}")))
    keys = [i["payload"]["message_key"] for i in on_deal["items"] if i["kind"] == "child"]
    assert keys.count("kunder.child.quoteAdded") == 2


async def test_tiers_are_admin_only_and_never_change_quotes(
    client: httpx.AsyncClient, app_conn: AppConnection, world: World
) -> None:
    await as_user(app_conn, client, world.a.member)
    assert (
        await client.post(url(world.a, "quote-tiers"), json={"name": "Kontroll 100"})
    ).status_code == 403
    await as_user(app_conn, client, world.a.admin)
    tier = (
        await ok(
            await client.post(
                url(world.a, "quote-tiers"),
                json={"name": "Kontroll 100", "default_amount_minor": 99_000},
            )
        )
    )["tier"]
    spare = (
        await ok(await client.post(url(world.a, "quote-tiers"), json={"name": "Kontroll 750"}))
    )["tier"]
    taken = await client.post(url(world.a, "quote-tiers"), json={"name": "kontroll 100"})
    assert (taken.status_code, err(taken)["code"]) == (409, "tier_name_taken")
    await as_user(app_conn, client, world.a.member)
    for response in (
        await client.patch(url(world.a, f"quote-tiers/{tier['id']}"), json={"name": "X"}),
        await client.delete(url(world.a, f"quote-tiers/{tier['id']}")),
        await client.post(url(world.a, "quote-tiers/reorder"), json={"ids": [tier["id"]]}),
    ):
        assert response.status_code == 403
    # Members read the tiers (the quote form picks one).
    names = [t["name"] for t in (await ok(await client.get(url(world.a, "quote-tiers"))))["tiers"]]
    assert names == ["Kontroll 100", "Kontroll 750"]

    current = await deal(client, world.a)
    quote = await new_quote(client, world.a, current["id"], tier_id=tier["id"])
    await as_user(app_conn, client, world.a.admin)
    in_use = await client.delete(url(world.a, f"quote-tiers/{tier['id']}"))
    assert (in_use.status_code, err(in_use)["code"]) == (409, "tier_in_use")
    await ok(
        await client.patch(
            url(world.a, f"quote-tiers/{tier['id']}"),
            json={"default_amount_minor": 1, "is_active": False},
        )
    )
    after = (await ok(await client.get(url(world.a, f"quotes/{quote['id']}"))))["quote"]
    assert after["amount_minor"] == 99_000 and after["tier"]["is_active"] is False
    # An inactive tier cannot be chosen for a new quote.
    inactive = await client.post(
        url(world.a, "quotes"), json={"deal_id": current["id"], "tier_id": tier["id"]}
    )
    assert inactive.status_code == 422 and err(inactive)["reason"] == "inactive"
    await ok(await client.delete(url(world.a, f"quote-tiers/{spare['id']}")))
    reordered = await ok(
        await client.post(url(world.a, "quote-tiers/reorder"), json={"ids": [tier["id"]]})
    )
    assert [t["name"] for t in reordered["tiers"]] == ["Kontroll 100"]


async def test_sponsorship_quotes_name_the_package(
    client: httpx.AsyncClient, app_conn: AppConnection, world: World
) -> None:
    await as_user(app_conn, client, world.sponsor.member)
    packages = (await ok(await client.get(url(world.sponsor, "sponsorship-packages"))))["packages"]
    guld = next(p for p in packages if p["name"] == "Guld")
    current = await deal(client, world.sponsor, sponsorship_package_id=guld["id"], season="2026/27")
    quote = await new_quote(
        client, world.sponsor, current["id"], value_description="2 st 3D-skrivare + 20 % rabatt"
    )
    assert quote["sponsorship_package"]["name"] == "Guld" and quote["tier"] is None
    assert quote["value_description"] == "2 st 3D-skrivare + 20 % rabatt"
    # A package only on sponsorship deals.
    await as_user(app_conn, client, world.a.member)
    sales = await deal(client, world.a)
    await as_user(app_conn, client, world.sponsor.member)
    response = await client.post(
        url(world.a, "quotes"), json={"deal_id": sales["id"], "sponsorship_package_id": guld["id"]}
    )
    assert response.status_code == 404  # not a member of A
    await as_user(app_conn, client, world.a.member)
    response = await client.post(
        url(world.a, "quotes"), json={"deal_id": sales["id"], "sponsorship_package_id": guld["id"]}
    )
    assert response.status_code == 422  # B's package is not found in A
    assert field_error(response) == {"field": "sponsorship_package_id", "reason": "not_found"}


async def test_filters_and_cursor_pages(
    client: httpx.AsyncClient, app_conn: AppConnection, owner_conn: AppConnection, world: World
) -> None:
    await as_user(app_conn, client, world.a.member)
    current = await deal(client, world.a)
    created = []
    today = clock.today()
    for days in (3, 10, None, 40, 1):
        values = (
            {"valid_until": (today + timedelta(days=days)).isoformat()} if days is not None else {}
        )
        created.append(await new_quote(client, world.a, current["id"], **values))
    # valid_until null: set directly, the API always gives a default.
    async with in_context(owner_conn, org_id=world.a.id):
        await owner_conn.execute(
            "update quotes set valid_until = null where id = %s", (created[2]["id"],)
        )

    seen: list[str] = []
    cursor = None
    while True:
        params: dict[str, Any] = {"sort": "valid_until", "order": "asc", "limit": 2}
        if cursor:
            params["cursor"] = cursor
        page = await ok(await client.get(url(world.a, "quotes"), params=params))
        seen += [q["id"] for q in page["quotes"]]
        cursor = page["next_cursor"]
        if cursor is None:
            break
    order = [created[i]["id"] for i in (4, 0, 1, 3, 2)]  # nulls last
    assert seen == order

    within = await ok(await client.get(url(world.a, "quotes"), params={"valid_within_days": 7}))
    assert {q["id"] for q in within["quotes"]} == {created[0]["id"], created[4]["id"]}
    ranged = await ok(
        await client.get(
            url(world.a, "quotes"),
            params={
                "valid_until_from": (today + timedelta(days=5)).isoformat(),
                "valid_until_to": (today + timedelta(days=50)).isoformat(),
            },
        )
    )
    assert {q["id"] for q in ranged["quotes"]} == {created[1]["id"], created[3]["id"]}
    bad = await client.get(url(world.a, "quotes"), params={"cursor": "not-a-cursor"})
    assert bad.status_code == 422

    # owner_missing: no owner, or one who has left the organization.
    async with in_context(owner_conn, org_id=world.a.id):
        await owner_conn.execute(
            "update quotes set owner_user_id = null where id = %s", (created[0]["id"],)
        )
        await owner_conn.execute(
            "update quotes set owner_user_id = %s where id = %s",
            (world.a.admin, created[1]["id"]),
        )
        await owner_conn.execute(
            "update memberships set status = 'deactivated', deactivated_at = now()"
            " where organization_id = %s and user_id = %s",
            (world.a.id, world.a.admin),
        )
    missing = await ok(await client.get(url(world.a, "quotes"), params={"owner_missing": "true"}))
    assert {q["id"] for q in missing["quotes"]} == {created[0]["id"], created[1]["id"]}
    mine = await ok(
        await client.get(url(world.a, "quotes"), params={"owner_user_id": str(world.a.member)})
    )
    assert {q["id"] for q in mine["quotes"]} == {created[i]["id"] for i in (2, 3, 4)}
    drafts = await ok(await client.get(url(world.a, "quotes"), params={"status": "sent"}))
    assert drafts["quotes"] == []


# --- deal stage sync -------------------------------------------------------------------------


async def _sent(conn: Any, org: Org, quote_id: str) -> dict[str, Any]:
    await conn.execute(
        "update quotes set status = 'sent', sent_at = now() where organization_id = %s and id = %s",
        (org.id, quote_id),
    )
    cur = await conn.execute("select * from quotes where id = %s", (quote_id,))
    row = await cur.fetchone()
    assert row is not None
    return dict(row)


async def _sync(world: World, org: Org, quote_id: str) -> dict[str, Any] | None:
    """What #121 does: mark the quote sent and sync the deal, in one transaction."""
    from crm.tenant.context import OrgContext  # noqa: F401 - documents the ctx shape

    async with system_tx(world.db, org.id, source="ui") as conn:
        quote = await _sent(conn, org, quote_id)
        return await quote_service.sync_deal_stage_from_quote(
            conn,
            SystemContext.for_org(org.id),  # type: ignore[arg-type]
            quote,
        )


async def test_a_sent_quote_moves_the_deal_forward_only(
    client: httpx.AsyncClient, app_conn: AppConnection, owner_conn: AppConnection, world: World
) -> None:
    await as_user(app_conn, client, world.a.member)
    by_key = await stages(client, world.a)
    early = await deal(client, world.a, stage_id=by_key["meeting_booked"]["id"])
    late = await deal(client, world.a, stage_id=by_key["negotiation"]["id"])
    won_key = next(k for k, s in by_key.items() if s["category"] == "won")
    won = await deal(client, world.a, stage_id=by_key[won_key]["id"])
    q_early = await new_quote(client, world.a, early["id"])
    q_late = await new_quote(client, world.a, late["id"])
    q_won = await new_quote(client, world.a, won["id"])

    # A draft does nothing.
    async with system_tx(world.db, world.a.id) as conn:
        cur = await conn.execute("select * from quotes where id = %s", (q_early["id"],))
        draft = dict(await cur.fetchone() or {})
        assert (
            await quote_service.sync_deal_stage_from_quote(
                conn,
                SystemContext.for_org(world.a.id),  # type: ignore[arg-type]
                draft,
            )
            is None
        )

    moved = await _sync(world, world.a, q_early["id"])
    assert moved is not None and str(moved["stage_id"]) == by_key["quote_sent"]["id"]
    history = [
        e for e in await events(owner_conn, world.a, early["id"]) if e["field"] == "stage_id"
    ]
    assert history[-1]["new_value"] == by_key["quote_sent"]["id"]
    assert history[-1]["source"] == "quote"
    # Later and closed deals stay where they are.
    assert await _sync(world, world.a, q_late["id"]) is None
    assert await _sync(world, world.a, q_won["id"]) is None
    deals = {d["id"]: d for d in (await ok(await client.get(url(world.a, "deals"))))["deals"]}
    assert deals[late["id"]]["stage_id"] == by_key["negotiation"]["id"]
    assert deals[won["id"]]["stage_id"] == by_key[won_key]["id"]


async def test_stage_sync_uses_the_setting_and_is_a_no_op_without_a_stage(
    client: httpx.AsyncClient, app_conn: AppConnection, owner_conn: AppConnection, world: World
) -> None:
    await as_user(app_conn, client, world.a.admin)
    by_key = await stages(client, world.a)
    won_key = next(k for k, s in by_key.items() if s["category"] == "won")
    refused = await client.patch(
        url(world.a, "settings/sections/quotes"), json={"sent_stage_id": by_key[won_key]["id"]}
    )
    assert refused.status_code == 422 and err(refused)["reason"] == "closed_stage"
    await as_user(app_conn, client, world.b.admin)
    b_stage = (await stages(client, world.b))["negotiation"]["id"]
    await as_user(app_conn, client, world.a.admin)
    foreign = await client.patch(
        url(world.a, "settings/sections/quotes"), json={"sent_stage_id": b_stage}
    )
    assert foreign.status_code == 422 and err(foreign)["reason"] == "not_found"
    member_write = None
    await ok(
        await client.patch(
            url(world.a, "settings/sections/quotes"),
            json={"sent_stage_id": by_key["demo_done"]["id"]},
        )
    )
    await as_user(app_conn, client, world.a.member)
    member_write = await client.patch(
        url(world.a, "settings/sections/quotes"), json={"default_validity_days": 7}
    )
    assert member_write.status_code == 403

    first = await deal(client, world.a, stage_id=by_key["new_lead"]["id"])
    quote = await new_quote(client, world.a, first["id"])
    moved = await _sync(world, world.a, quote["id"])
    assert moved is not None and str(moved["stage_id"]) == by_key["demo_done"]["id"]

    # The configured stage removed: nothing moves (no fallback to "Offert skickad").
    async with in_context(owner_conn, org_id=world.a.id):
        await owner_conn.execute(
            "update pipeline_stages set deleted_at = now() where id = %s",
            (by_key["demo_done"]["id"],),
        )
    second = await deal(client, world.a, stage_id=by_key["new_lead"]["id"])
    quote = await new_quote(client, world.a, second["id"])
    assert await _sync(world, world.a, quote["id"]) is None

    # No setting and no "Offert skickad" stage: nothing moves.
    await as_user(app_conn, client, world.b.member)
    b_by_key = await stages(client, world.b)
    async with in_context(owner_conn, org_id=world.b.id):
        await owner_conn.execute(
            "update pipeline_stages set deleted_at = now() where id = %s",
            (b_by_key["quote_sent"]["id"],),
        )
    third = await deal(client, world.b, stage_id=b_by_key["new_lead"]["id"])
    quote = await new_quote(client, world.b, third["id"])
    assert await _sync(world, world.b, quote["id"]) is None


# --- backfill --------------------------------------------------------------------------------


async def test_backfill_is_idempotent_and_written_by_the_migration(
    client: httpx.AsyncClient, app_conn: AppConnection, owner_conn: AppConnection, world: World
) -> None:
    await as_user(app_conn, client, world.a.member)
    by_key = await stages(client, world.a)
    sent = await deal(client, world.a, stage_id=by_key["quote_sent"]["id"], amount_minor=500_000)
    no_company = await deal(
        client, world.a, with_company=False, stage_id=by_key["quote_sent"]["id"]
    )
    has_quote = await deal(client, world.a, stage_id=by_key["quote_sent"]["id"])
    await new_quote(client, world.a, has_quote["id"])
    elsewhere = await deal(client, world.a, stage_id=by_key["contacted"]["id"])

    dry = await backfill_quotes(world.db, world.a.id, dry_run=True)
    assert [d for d, *_ in dry.created] == [UUID(sent["id"])]
    assert [(d, reason) for d, _, reason in dry.skipped] == [(UUID(no_company["id"]), "no_company")]
    listed = await ok(await client.get(url(world.a, "quotes")))
    assert len(listed["quotes"]) == 1  # the dry run wrote nothing

    real = await backfill_quotes(world.db, world.a.id, dry_run=False)
    assert [d for d, *_ in real.created] == [UUID(sent["id"])]
    on_deal = (await ok(await client.get(url(world.a, f"deals/{sent['id']}/quotes"))))["quotes"]
    [quote] = on_deal
    assert quote["status"] == "sent" and quote["amount_minor"] == 500_000
    assert quote["title"] == quote_service.default_title("Attestro Kontroll")
    assert quote["sent_at"] is not None
    assert quote["owner"]["id"] == str(world.a.member)  # the deal's owner
    [created] = await events(owner_conn, world.a, quote["id"])
    assert (created["actor_type"], created["actor_user_id"], created["source"]) == (
        "system",
        None,
        "migration",
    )
    async with in_context(owner_conn, org_id=world.a.id):
        cur = await owner_conn.execute(
            "select metadata from audit_log where organization_id = %s"
            " and action = 'quotes.backfilled'",
            (world.a.id,),
        )
        assert [r["metadata"] for r in await cur.fetchall()] == [{"created": 1, "skipped": 1}]

    again = await backfill_quotes(world.db, world.a.id, dry_run=False)
    assert again.created == []
    assert elsewhere["id"] not in {
        q["deal_id"] for q in (await ok(await client.get(url(world.a, "quotes"))))["quotes"]
    }


# --- isolation -------------------------------------------------------------------------------


async def test_quotes_cannot_reference_another_organization(
    client: httpx.AsyncClient, app_conn: AppConnection, world: World
) -> None:
    await as_user(app_conn, client, world.b.member)
    b_deal = await deal(client, world.b)
    b_quote = await new_quote(client, world.b, b_deal["id"])
    await as_user(app_conn, client, world.b.admin)
    b_tier = (await ok(await client.post(url(world.b, "quote-tiers"), json={"name": "Hemlig"})))[
        "tier"
    ]

    await as_user(app_conn, client, world.a.member)
    a_deal = await deal(client, world.a)
    # B's deal, tier, owner and contact are not found in A.
    response = await client.post(url(world.a, "quotes"), json={"deal_id": b_deal["id"]})
    assert field_error(response) == {"field": "deal_id", "reason": "not_found"}
    response = await client.post(
        url(world.a, "quotes"), json={"deal_id": a_deal["id"], "tier_id": b_tier["id"]}
    )
    assert field_error(response) == {"field": "tier_id", "reason": "not_found"}
    response = await client.post(
        url(world.a, "quotes"), json={"deal_id": a_deal["id"], "owner_user_id": str(world.b.member)}
    )
    assert err(response)["code"] == "owner_not_assignable"
    for path in (
        f"quotes/{b_quote['id']}",
        f"deals/{b_deal['id']}/quotes",
        f"companies/{b_deal['company_id']}/quotes",
    ):
        assert (await client.get(url(world.a, path))).status_code == 404, path
    assert (await ok(await client.get(url(world.a, "quotes"))))["quotes"] == []

    # At the database level too: the composite foreign keys refuse cross-org links, as the
    # app role under row-level security.
    a_quote = await new_quote(client, world.a, a_deal["id"])
    async with in_context(app_conn, org_id=world.a.id, user_id=world.a.member):
        for column, value in (
            ("deal_id", b_deal["id"]),
            ("company_id", b_deal["company_id"]),
            ("tier_id", b_tier["id"]),
            ("supersedes_quote_id", b_quote["id"]),
        ):
            with pytest.raises(errors.ForeignKeyViolation):
                async with app_conn.transaction():
                    await app_conn.execute(
                        f"update quotes set {column} = %s where id = %s",  # noqa: S608
                        (value, a_quote["id"]),
                    )
