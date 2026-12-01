"""The deals kanban board (#45): columns, sums, closed columns, paging and moves."""

from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest

from crm.core.db import Database
from crm.kunder import deals_board
from crm.kunder.templates import seed_kunder_defaults
from crm.tenant.tx import system_tx
from integration.conftest import AppConnection, HarnessDatabase
from integration.tenancy import in_context
from integration.test_members import Org, as_user, make_org

pytestmark = pytest.mark.integration


@dataclass(frozen=True)
class World:
    a: Org
    b: Org


@pytest.fixture
async def world(owner_conn: AppConnection, test_database: HarnessDatabase) -> AsyncIterator[World]:
    a = await make_org(owner_conn, "Tavla A AB")
    b = await make_org(owner_conn, "Tavla B AB")
    db = Database(test_database.app_url, max_size=1)
    await db.open()
    try:
        for org in (a, b):
            async with system_tx(db, org.id) as conn:
                await seed_kunder_defaults(conn, org.id, "sales_b2b")
    finally:
        await db.close()
    yield World(a, b)


async def stages(client: httpx.AsyncClient, org: Org) -> dict[str, dict[str, Any]]:
    [pipeline] = (await client.get(f"/api/o/{org.slug}/pipelines")).json()["pipelines"]
    return {s["key"]: {**s, "pipeline_id": pipeline["id"]} for s in pipeline["stages"]}


async def deal(client: httpx.AsyncClient, org: Org, **values: object) -> dict[str, Any]:
    response = await client.post(f"/api/o/{org.slug}/deals", json={"name": "Attestro", **values})
    assert response.status_code == 201, response.text
    return response.json()["deal"]


async def move(
    client: httpx.AsyncClient, org: Org, current: dict[str, Any], stage_id: str, **extra: object
) -> httpx.Response:
    return await client.post(
        f"/api/o/{org.slug}/deals/{current['id']}/move",
        json={"stage_id": stage_id, "expected_updated_at": current["updated_at"], **extra},
    )


async def board(client: httpx.AsyncClient, org: Org, **params: Any) -> dict[str, Any]:
    response = await client.get(f"/api/o/{org.slug}/deals/board", params=params)
    assert response.status_code == 200, response.text
    return response.json()


def column(data: dict[str, Any], key: str) -> dict[str, Any]:
    return next(c for c in data["columns"] if c["stage"]["key"] == key)


async def test_columns_sums_and_closed_columns(
    client: httpx.AsyncClient, owner_conn: AppConnection, app_conn: AppConnection, world: World
) -> None:
    org = world.a
    await as_user(app_conn, client, org.member)
    s = await stages(client, org)
    demo = s["demo_done"]["id"]
    await deal(client, org, name="Månad", stage_id=demo, amount="990 kr", amount_interval="monthly")
    await deal(client, org, name="År", stage_id=demo, amount="10 000 kr", amount_interval="yearly")
    await deal(client, org, name="Engång", stage_id=demo, amount="5 000 kr")
    await deal(client, org, name="Euro", stage_id=demo, amount="100", currency="EUR")
    await deal(client, org, name="Utan belopp", stage_id=demo)
    won_recent = await deal(client, org, name="Vunnen nyss")
    won_recent = (await move(client, org, won_recent, s["won"]["id"])).json()["deal"]
    won_old = await deal(client, org, name="Vunnen förr")
    won_old = (await move(client, org, won_old, s["won"]["id"])).json()["deal"]
    async with in_context(owner_conn, org_id=org.id):
        await owner_conn.execute(
            "update deals set closed_at = %s where id = %s",
            (datetime.now(UTC) - timedelta(days=120), won_old["id"]),
        )

    data = await board(client, org)
    assert data["pipeline"]["currency"] == "SEK" and data["show_closed"] is False
    assert [c["stage"]["key"] for c in data["columns"]] == [
        "new_lead",
        "contacted",
        "meeting_booked",
        "demo_done",
        "quote_sent",
        "negotiation",
        "won",
        "lost",
    ]
    demo_column = column(data, "demo_done")
    assert demo_column["count"] == 5
    # 990 kr/mån x 12 + 10 000 kr/år + 5 000 kr once; the EUR deal is left out and counted.
    assert demo_column["annualized_minor"] == 99000 * 12 + 1_000_000 + 500_000
    assert demo_column["other_currency"] == 1
    assert [c["name"] for c in demo_column["cards"]] == [
        "Månad",
        "År",
        "Engång",
        "Euro",
        "Utan belopp",
    ]
    # Closed columns: counted (last 90 days only), cards only with show_closed.
    won = column(data, "won")
    assert won["count"] == 1 and won["cards"] == []
    shown = column(await board(client, org, show_closed="true"), "won")
    assert [c["name"] for c in shown["cards"]] == ["Vunnen nyss"]

    filtered = await board(client, org, search="Månad")
    assert [c["name"] for c in column(filtered, "demo_done")["cards"]] == ["Månad"]


async def test_moving_updates_stage_history_and_sums(
    client: httpx.AsyncClient, owner_conn: AppConnection, app_conn: AppConnection, world: World
) -> None:
    org = world.a
    await as_user(app_conn, client, org.member)
    s = await stages(client, org)
    created = await deal(client, org, stage_id=s["demo_done"]["id"], amount="1 000 kr")

    moved = await move(client, org, created, s["quote_sent"]["id"])
    assert moved.status_code == 200, moved.text
    after = moved.json()["deal"]
    assert after["stage_changed_at"] > created["stage_changed_at"]
    data = await board(client, org)
    assert column(data, "demo_done")["annualized_minor"] == 0
    assert column(data, "quote_sent")["annualized_minor"] == 100_000
    assert [c["id"] for c in column(data, "quote_sent")["cards"]] == [created["id"]]

    async with in_context(owner_conn, org_id=org.id):
        cur = await owner_conn.execute(
            "select old_value, new_value from record_events"
            " where entity_id = %s and field = 'stage_id'",
            (created["id"],),
        )
        changes = [(r["old_value"], r["new_value"]) for r in await cur.fetchall()]
    assert changes == [(s["demo_done"]["id"], s["quote_sent"]["id"])]

    # A stale card: 409, nothing overwritten.
    stale = await move(client, org, created, s["negotiation"]["id"])
    assert stale.status_code == 409
    assert column(await board(client, org), "quote_sent")["count"] == 1

    # Lost needs its reason from the dialog; back to an open stage clears it.
    lost = (await move(client, org, after, s["lost"]["id"], lost_reason="För dyrt")).json()["deal"]
    assert lost["closed_at"] is not None and lost["lost_reason"] == "För dyrt"
    reopened = (await move(client, org, lost, s["demo_done"]["id"])).json()["deal"]
    assert reopened["closed_at"] is None and reopened["lost_reason"] is None


async def test_reordering_persists_without_history(
    client: httpx.AsyncClient, owner_conn: AppConnection, app_conn: AppConnection, world: World
) -> None:
    org = world.a
    await as_user(app_conn, client, org.member)
    s = await stages(client, org)
    first = await deal(client, org, name="Första")
    second = await deal(client, org, name="Andra")
    third = await deal(client, org, name="Tredje")

    response = await move(
        client, org, third, s["new_lead"]["id"], after_id=first["id"], before_id=second["id"]
    )
    assert response.status_code == 200, response.text
    cards = column(await board(client, org), "new_lead")["cards"]
    assert [c["name"] for c in cards] == ["Första", "Tredje", "Andra"]
    async with in_context(owner_conn, org_id=org.id):
        cur = await owner_conn.execute(
            "select action from record_events where entity_id = %s", (third["id"],)
        )
        assert [r["action"] for r in await cur.fetchall()] == ["created"]


async def test_long_position_keys_are_rebalanced(
    client: httpx.AsyncClient, owner_conn: AppConnection, app_conn: AppConnection, world: World
) -> None:
    org = world.a
    await as_user(app_conn, client, org.member)
    s = await stages(client, org)
    first = await deal(client, org, name="Första")
    second = await deal(client, org, name="Andra")
    third = await deal(client, org, name="Tredje")
    async with in_context(owner_conn, org_id=org.id):
        await owner_conn.execute(
            "update deals set position = %s where id = %s", ("a" + "0" * 60 + "1", first["id"])
        )
        await owner_conn.execute(
            "update deals set position = %s where id = %s", ("a" + "0" * 60 + "2", second["id"])
        )
    third = (await client.get(f"/api/o/{org.slug}/deals/{third['id']}")).json()["deal"]

    response = await move(
        client, org, third, s["new_lead"]["id"], after_id=first["id"], before_id=second["id"]
    )
    assert response.status_code == 200, response.text
    cards = column(await board(client, org), "new_lead")["cards"]
    assert [c["name"] for c in cards] == ["Första", "Tredje", "Andra"]
    assert max(len(c["position"]) for c in cards) <= deals_board.REBALANCE_LENGTH


async def test_column_paging(
    client: httpx.AsyncClient,
    app_conn: AppConnection,
    world: World,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(deals_board, "PAGE", 2)
    org = world.a
    await as_user(app_conn, client, org.member)
    s = await stages(client, org)
    for name in ("Ett", "Två", "Tre", "Fyra", "Fem"):
        await deal(client, org, name=name)

    first = column(await board(client, org), "new_lead")
    assert [c["name"] for c in first["cards"]] == ["Ett", "Två"] and first["count"] == 5
    url = f"/api/o/{org.slug}/deals/board/columns/{s['new_lead']['id']}"
    second = (await client.get(url, params={"cursor": first["next_cursor"]})).json()
    assert [c["name"] for c in second["cards"]] == ["Tre", "Fyra"]
    third = (await client.get(url, params={"cursor": second["next_cursor"]})).json()
    assert [c["name"] for c in third["cards"]] == ["Fem"] and third["next_cursor"] is None
    assert (await client.get(url, params={"cursor": "inte-en-markör"})).status_code == 400


async def test_other_organizations_stages_and_readers(
    client: httpx.AsyncClient, app_conn: AppConnection, world: World
) -> None:
    await as_user(app_conn, client, world.b.member)
    foreign = await stages(client, world.b)
    await as_user(app_conn, client, world.a.member)
    s = await stages(client, world.a)
    created = await deal(client, world.a)

    # A stage or pipeline of another organization is not found.
    refused = await move(client, world.a, created, foreign["demo_done"]["id"])
    assert refused.status_code == 422 and refused.json()["error"]["code"] == "invalid_field"
    assert (
        await client.get(
            f"/api/o/{world.a.slug}/deals/board",
            params={"pipeline_id": foreign["won"]["pipeline_id"]},
        )
    ).status_code == 404
    url = f"/api/o/{world.a.slug}/deals/board/columns/{foreign['demo_done']['id']}"
    assert (await client.get(url)).status_code == 404

    # A reader sees the board but a forged move is refused.
    await as_user(app_conn, client, world.a.reader)
    assert column(await board(client, world.a), "new_lead")["count"] == 1
    assert (await move(client, world.a, created, s["demo_done"]["id"])).status_code == 403


async def test_an_organization_without_pipelines_gets_an_empty_board(
    client: httpx.AsyncClient, owner_conn: AppConnection, app_conn: AppConnection
) -> None:
    org = await make_org(owner_conn, "Tom Tavla AB")
    await as_user(app_conn, client, org.member)
    data = await board(client, org)
    assert data["pipeline"] is None and data["columns"] == []
