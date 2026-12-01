"""Pipelines, stages and deals (#37): templates, stage rules, moves, hooks, isolation."""

from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any

import httpx
import pytest
from psycopg import errors

from crm.core.db import Database
from crm.kunder import deals as deal_service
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
    db: Database


async def _seeded(
    owner: AppConnection, db: Database, name: str, template: str, locale: str = "sv"
) -> Org:
    org = await make_org(owner, name)
    if locale != "sv":
        async with in_context(owner, org_id=org.id):
            await owner.execute(
                "update organizations set default_locale = %s where id = %s", (locale, org.id)
            )
    async with system_tx(db, org.id) as conn:
        await seed_kunder_defaults(conn, org.id, template)
    return org


@pytest.fixture
async def world(owner_conn: AppConnection, test_database: HarnessDatabase) -> AsyncIterator[World]:
    db = Database(test_database.app_url, max_size=2)
    await db.open()
    try:
        yield World(
            await _seeded(owner_conn, db, "Affärer A AB", "sales_b2b"),
            await _seeded(owner_conn, db, "Affärer B AB", "sales_b2b"),
            db,
        )
    finally:
        await db.close()


async def stages(client: httpx.AsyncClient, org: Org) -> dict[str, dict[str, Any]]:
    [pipeline] = (await client.get(f"/api/o/{org.slug}/pipelines")).json()["pipelines"]
    return {s["key"]: {**s, "pipeline_id": pipeline["id"]} for s in pipeline["stages"]}


async def deal(client: httpx.AsyncClient, org: Org, **values: object) -> dict[str, Any]:
    response = await client.post(
        f"/api/o/{org.slug}/deals", json={"name": "Attestro Kontroll", **values}
    )
    assert response.status_code == 201, response.text
    return response.json()["deal"]


async def move(
    client: httpx.AsyncClient, org: Org, current: dict[str, Any], stage_id: str, **extra: object
) -> httpx.Response:
    return await client.post(
        f"/api/o/{org.slug}/deals/{current['id']}/move",
        json={"stage_id": stage_id, "expected_updated_at": current["updated_at"], **extra},
    )


async def test_tables_pass_the_isolation_schema_checks(owner_conn: AppConnection) -> None:
    for table in ("pipelines", "pipeline_stages", "deals"):
        assert await table_violations(owner_conn, "public", table) == [], table


@pytest.mark.parametrize(
    ("template", "locale", "expected"),
    [
        (
            "sales_b2b",
            "sv",
            [
                ("Ny lead", "open", 10), ("Kontaktad", "open", 20), ("Möte bokat", "open", 30),
                ("Demo genomförd", "open", 50), ("Offert skickad", "open", 70),
                ("Förhandling", "open", 80), ("Vunnen", "won", 100), ("Förlorad", "lost", 0),
            ],
        ),
        (
            "sponsorship",
            "sv",
            [
                ("Att kontakta", "open", 5), ("Kontaktad", "open", 15),
                ("Möte/presentation", "open", 35), ("Förslag skickat", "open", 60),
                ("Förhandling", "open", 75), ("Avtal klart", "won", 100), ("Avböjt", "lost", 0),
            ],
        ),
        (
            "empty",
            "en",
            [
                ("New", "open", 10), ("In progress", "open", 40), ("Quote sent", "open", 70),
                ("Won", "won", 100), ("Lost", "lost", 0),
            ],
        ),
    ],
)  # fmt: skip
async def test_templates_seed_the_stages_once(
    client: httpx.AsyncClient,
    owner_conn: AppConnection,
    app_conn: AppConnection,
    test_database: HarnessDatabase,
    template: str,
    locale: str,
    expected: list[tuple[str, str, int]],
) -> None:
    db = Database(test_database.app_url, max_size=1)
    await db.open()
    try:
        org = await _seeded(owner_conn, db, "Mall AB", template, locale)
        async with system_tx(db, org.id) as conn:
            await seed_kunder_defaults(conn, org.id, template)  # twice: nothing new
    finally:
        await db.close()
    await as_user(app_conn, client, org.reader)

    pipelines = (await client.get(f"/api/o/{org.slug}/pipelines")).json()["pipelines"]

    assert len(pipelines) == 1 and pipelines[0]["is_default"] and pipelines[0]["currency"] == "SEK"
    assert [
        (s["name"], s["category"], s["probability"]) for s in pipelines[0]["stages"]
    ] == expected


async def test_stage_rules_for_closed_at_and_lost_reason(
    client: httpx.AsyncClient, app_conn: AppConnection, world: World
) -> None:
    await as_user(app_conn, client, world.a.member)
    s = await stages(client, world.a)
    created = await deal(client, world.a, amount="990 kr", amount_interval="monthly")
    assert (created["stage"]["key"], created["closed_at"]) == ("new_lead", None)
    assert (created["amount_minor"], created["annualized_minor"]) == (99000, 1188000)
    assert created["effective_probability"] == 10

    won = (await move(client, world.a, created, s["won"]["id"])).json()["deal"]
    lost = (await move(client, world.a, won, s["lost"]["id"], lost_reason="För dyrt")).json()[
        "deal"
    ]
    reopened = (await move(client, world.a, lost, s["demo_done"]["id"])).json()["deal"]

    assert won["closed_at"] is not None and won["lost_reason"] is None
    assert lost["closed_at"] is not None and lost["lost_reason"] == "För dyrt"
    assert reopened["closed_at"] is None and reopened["lost_reason"] is None
    assert reopened["stage_changed_at"] > created["stage_changed_at"]


async def test_moves_are_history_with_current_stage_names_and_stale_moves_fail(
    client: httpx.AsyncClient, owner_conn: AppConnection, app_conn: AppConnection, world: World
) -> None:
    await as_user(app_conn, client, world.a.member)
    s = await stages(client, world.a)
    created = await deal(client, world.a, stage_id=s["demo_done"]["id"])
    moved = (await move(client, world.a, created, s["quote_sent"]["id"])).json()["deal"]

    stale = await move(client, world.a, created, s["negotiation"]["id"])
    assert stale.status_code == 409
    assert (await client.get(f"/api/o/{world.a.slug}/deals/{created['id']}")).json()["deal"][
        "stage_id"
    ] == moved["stage_id"]

    async with in_context(owner_conn, org_id=world.a.id):
        await owner_conn.execute(
            "update pipeline_stages set name = 'Demo klar' where id = %s", (s["demo_done"]["id"],)
        )
        await owner_conn.execute(
            "update pipeline_stages set deleted_at = now() where id = %s", (s["demo_done"]["id"],)
        )
    timeline = (await client.get(f"/api/o/{world.a.slug}/timeline/deal/{created['id']}")).json()
    [change] = [
        c
        for i in timeline["items"]
        if i["kind"] == "history" and i["payload"]["action"] == "updated"
        for c in i["payload"]["changes"]
        if c["field"] == "stage_id"
    ]
    assert (change["old"], change["new"]) == (s["demo_done"]["id"], s["quote_sent"]["id"])
    assert timeline["records"][s["demo_done"]["id"]]["name"] == "Demo klar"
    assert timeline["records"][s["quote_sent"]["id"]]["name"] == "Offert skickad"


async def test_position_only_moves_write_no_history(
    client: httpx.AsyncClient, owner_conn: AppConnection, app_conn: AppConnection, world: World
) -> None:
    await as_user(app_conn, client, world.a.member)
    s = await stages(client, world.a)
    first = await deal(client, world.a, name="Första")
    second = await deal(client, world.a, name="Andra")
    assert first["position"] < second["position"]

    response = await move(client, world.a, second, s["new_lead"]["id"], before_id=first["id"])

    assert response.json()["deal"]["position"] < first["position"]
    async with in_context(owner_conn, org_id=world.a.id):
        cur = await owner_conn.execute(
            "select action from record_events where entity_id = %s", (second["id"],)
        )
        assert [r["action"] for r in await cur.fetchall()] == ["created"]
    listed = (await client.get(f"/api/o/{world.a.slug}/deals")).json()["deals"]
    assert [d["name"] for d in listed] == ["Andra", "Första"]


async def test_hooks_run_in_the_move_and_can_roll_it_back(
    client: httpx.AsyncClient, app_conn: AppConnection, world: World
) -> None:
    await as_user(app_conn, client, world.a.member)
    s = await stages(client, world.a)
    created = await deal(client, world.a)
    seen: list[tuple[str, str]] = []

    async def record(conn, ctx, deal_id, old, new):  # type: ignore[no-untyped-def]
        cur = await conn.execute("select stage_id from deals where id = %s", (deal_id,))
        row = await cur.fetchone()
        seen.append((old["key"], new["key"]))
        assert str(row["stage_id"]) == str(new["id"])  # inside the same transaction

    async def refuse(conn, ctx, deal_id, old, new):  # type: ignore[no-untyped-def]
        if new["key"] == "won":
            raise RuntimeError("follow-ups say no")

    deal_service.on_deal_stage_changed(record)
    try:
        moved = (await move(client, world.a, created, s["contacted"]["id"])).json()["deal"]
        deal_service.on_deal_stage_changed(refuse)
        failed = await move(client, world.a, moved, s["won"]["id"])
    finally:
        deal_service.remove_deal_stage_hook(record)
        deal_service.remove_deal_stage_hook(refuse)

    assert ("new_lead", "contacted") in seen
    assert failed.status_code == 500
    now = (await client.get(f"/api/o/{world.a.slug}/deals/{created['id']}")).json()["deal"]
    assert now["stage"]["key"] == "contacted"


async def test_links_must_be_of_the_same_org_and_pipeline(
    client: httpx.AsyncClient, owner_conn: AppConnection, app_conn: AppConnection, world: World
) -> None:
    await as_user(app_conn, client, world.b.member)
    company_b = (
        await client.post(f"/api/o/{world.b.slug}/companies", json={"name": "B AB"})
    ).json()["company"]["id"]
    person_b = (
        await client.post(f"/api/o/{world.b.slug}/people", json={"first_name": "Bo"})
    ).json()["person"]["id"]
    s_b = await stages(client, world.b)
    await as_user(app_conn, client, world.a.member)
    s_a = await stages(client, world.a)

    for values in (
        {"company_id": company_b},
        {"primary_contact_id": person_b},
        {"stage_id": s_b["won"]["id"]},
        {"pipeline_id": s_b["won"]["pipeline_id"]},
    ):
        response = await client.post(f"/api/o/{world.a.slug}/deals", json={"name": "X", **values})
        assert response.status_code == 422, values

    # The composite foreign key refuses a stage of another pipeline.
    async with in_context(owner_conn, org_id=world.a.id):
        cur = await owner_conn.execute(
            "insert into pipelines (organization_id, name, kind, currency, position)"
            " values (%s, 'Andra', 'sales', 'SEK', 1) returning id",
            (world.a.id,),
        )
        other = (await cur.fetchone() or {})["id"]
        with pytest.raises(errors.ForeignKeyViolation, match="deals_stage_fkey"):
            async with owner_conn.transaction():
                await owner_conn.execute(
                    "insert into deals (organization_id, name, pipeline_id, stage_id, currency,"
                    " position) values (%s, 'X', %s, %s, 'SEK', 'a0')",
                    (world.a.id, other, s_a["won"]["id"]),
                )


async def test_contact_of_another_company_is_a_warning(
    client: httpx.AsyncClient, app_conn: AppConnection, world: World
) -> None:
    await as_user(app_conn, client, world.a.member)
    one = (await client.post(f"/api/o/{world.a.slug}/companies", json={"name": "Ett AB"})).json()[
        "company"
    ]["id"]
    two = (await client.post(f"/api/o/{world.a.slug}/companies", json={"name": "Två AB"})).json()[
        "company"
    ]["id"]
    person = (
        await client.post(
            f"/api/o/{world.a.slug}/people", json={"first_name": "Åsa", "company_id": two}
        )
    ).json()["person"]["id"]

    response = await client.post(
        f"/api/o/{world.a.slug}/deals",
        json={"name": "Ett AB", "company_id": one, "primary_contact_id": person},
    )

    assert response.status_code == 201
    assert response.json()["warnings"] == ["contact_other_company"]


async def test_audit_and_reader_and_delete_restore(
    client: httpx.AsyncClient, owner_conn: AppConnection, app_conn: AppConnection, world: World
) -> None:
    await as_user(app_conn, client, world.a.member)
    s = await stages(client, world.a)
    created = await deal(client, world.a)
    url = f"/api/o/{world.a.slug}/deals/{created['id']}"
    assert (await client.delete(url)).status_code == 204
    restored = (await client.post(f"{url}/restore")).json()["deal"]
    async with in_context(owner_conn, org_id=world.a.id):
        cur = await owner_conn.execute(
            "select count(*) as n from audit_log where organization_id = %s"
            " and action = 'http.request' and route like '%%/deals%%'",
            (world.a.id,),
        )
        assert (await cur.fetchone() or {})["n"] == 3

    await as_user(app_conn, client, world.a.reader)
    responses = [
        await client.post(f"/api/o/{world.a.slug}/deals", json={"name": "X"}),
        await client.patch(
            url, json={"changes": [{"field": "name", "expected": created["name"], "value": "Y"}]}
        ),
        await move(client, world.a, restored, s["won"]["id"]),
        await client.delete(url),
    ]
    assert [r.status_code for r in responses] == [403] * 4


async def test_inline_edit_with_a_new_pipeline_needs_its_stage(
    client: httpx.AsyncClient, owner_conn: AppConnection, app_conn: AppConnection, world: World
) -> None:
    await as_user(app_conn, client, world.a.member)
    created = await deal(client, world.a)
    async with in_context(owner_conn, org_id=world.a.id):
        cur = await owner_conn.execute(
            "insert into pipelines (organization_id, name, kind, currency, position)"
            " values (%s, 'Sponsring', 'sponsorship', 'SEK', 1) returning id",
            (world.a.id,),
        )
        pipeline = (await cur.fetchone() or {})["id"]
        cur = await owner_conn.execute(
            "insert into pipeline_stages (organization_id, pipeline_id, key, name, category,"
            " probability, position) values (%s, %s, 'pitch', 'Pitch', 'open', 30, 0) returning id",
            (world.a.id, pipeline),
        )
        stage = (await cur.fetchone() or {})["id"]
    url = f"/api/o/{world.a.slug}/deals/{created['id']}"

    alone = await client.patch(
        url,
        json={
            "changes": [
                {"field": "pipeline_id", "expected": created["pipeline_id"], "value": str(pipeline)}
            ]
        },
    )
    both = await client.patch(
        url,
        json={
            "changes": [
                {
                    "field": "pipeline_id",
                    "expected": created["pipeline_id"],
                    "value": str(pipeline),
                },
                {"field": "stage_id", "expected": created["stage_id"], "value": str(stage)},
            ]
        },
    )

    assert alone.json()["error"]["reason"] == "other_pipeline"
    assert both.json()["deal"]["stage"]["name"] == "Pitch"
