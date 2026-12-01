"""Pipeline settings (#46): pipelines and stages, deal moves, invariants, roles, history."""

from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest

from crm.core.db import Database
from integration.conftest import AppConnection, HarnessDatabase
from integration.kunder.test_deals import World, _seeded, deal, stages
from integration.tenancy import in_context
from integration.test_members import Org, as_user

pytestmark = pytest.mark.integration


@pytest.fixture
async def world(owner_conn: AppConnection, test_database: HarnessDatabase) -> AsyncIterator[World]:
    db = Database(test_database.app_url, max_size=2)
    await db.open()
    try:
        yield World(
            await _seeded(owner_conn, db, "Pipelines A AB", "sales_b2b"),
            await _seeded(owner_conn, db, "Pipelines B AB", "sales_b2b"),
            db,
        )
    finally:
        await db.close()


async def pipelines(client: httpx.AsyncClient, org: Org) -> list[dict[str, Any]]:
    response = await client.get(f"/api/o/{org.slug}/pipelines")
    assert response.status_code == 200, response.text
    return response.json()["pipelines"]


async def new_pipeline(
    client: httpx.AsyncClient, org: Org, name: str, kind: str = "sales", template: str = "blank"
) -> dict[str, Any]:
    response = await client.post(
        f"/api/o/{org.slug}/pipelines", json={"name": name, "kind": kind, "template": template}
    )
    assert response.status_code == 201, response.text
    [found] = [
        p for p in await pipelines(client, org) if p["id"] == response.json()["pipeline"]["id"]
    ]
    return found


async def history(owner: AppConnection, org: Org, entity_type: str, entity_id: str) -> list[dict]:
    async with in_context(owner, org_id=org.id):
        cur = await owner.execute(
            "select action, field, old_value, new_value from record_events"
            " where organization_id = %s and entity_type = %s and entity_id = %s"
            " order by occurred_at, id",
            (org.id, entity_type, entity_id),
        )
        return [dict(row) for row in await cur.fetchall()]


async def test_new_pipeline_from_each_template(
    world: World, client: httpx.AsyncClient, app_conn: AppConnection
) -> None:
    await as_user(app_conn, client, world.a.admin)

    blank = await new_pipeline(client, world.a, "Partnerskap", template="blank")
    sponsor = await new_pipeline(client, world.a, "Sponsorer", "sponsorship", "sponsorship")

    assert [(s["name"], s["category"]) for s in blank["stages"]] == [
        ("Ny", "open"),
        ("Vunnen", "won"),
        ("Förlorad", "lost"),
    ]
    assert sponsor["kind"] == "sponsorship" and len(sponsor["stages"]) == 7
    assert not blank["is_default"] and not sponsor["is_default"]


async def test_members_and_readers_get_403_on_every_mutation(
    world: World, client: httpx.AsyncClient, app_conn: AppConnection
) -> None:
    await as_user(app_conn, client, world.a.member)
    [pipeline] = await pipelines(client, world.a)
    stage = pipeline["stages"][0]
    base = f"/api/o/{world.a.slug}/pipelines"
    calls = [
        ("POST", base, {"name": "X", "kind": "sales", "template": "blank"}),
        ("PATCH", f"{base}/{pipeline['id']}", {"name": "X"}),
        ("DELETE", f"{base}/{pipeline['id']}", None),
        ("POST", f"{base}/{pipeline['id']}/stages", {"name": "X"}),
        ("PATCH", f"{base}/{pipeline['id']}/stages/{stage['id']}", {"name": "X"}),
        ("DELETE", f"{base}/{pipeline['id']}/stages/{stage['id']}", None),
        (
            "POST",
            f"{base}/{pipeline['id']}/stages/reorder",
            {"stage_ids": [s["id"] for s in pipeline["stages"]]},
        ),
    ]
    for user in (world.a.member, world.a.reader):
        await as_user(app_conn, client, user)
        for method, url, body in calls:
            response = await client.request(method, url, json=body)
            assert response.status_code == 403, (method, url, response.text)
    assert (await pipelines(client, world.a)) == [pipeline]


async def test_rename_a_stage_changes_only_its_name_and_key_and_kind_are_immutable(
    world: World, client: httpx.AsyncClient, app_conn: AppConnection, owner_conn: AppConnection
) -> None:
    await as_user(app_conn, client, world.a.admin)
    by_key = await stages(client, world.a)
    contacted = by_key["contacted"]
    url = f"/api/o/{world.a.slug}/pipelines/{contacted['pipeline_id']}"
    created = await deal(client, world.a, stage_id=contacted["id"])

    response = await client.patch(
        f"{url}/stages/{contacted['id']}",
        json={"name": "Het lead", "expected_updated_at": contacted["updated_at"]},
    )
    assert response.status_code == 200, response.text
    assert response.json()["stage"]["key"] == "contacted"
    shown = (await client.get(f"/api/o/{world.a.slug}/deals/{created['id']}")).json()["deal"]
    assert shown["stage"]["name"] == "Het lead" and shown["stage_id"] == contacted["id"]
    assert {"field": "name", "old_value": "Kontaktad", "new_value": "Het lead"}.items() <= next(
        e
        for e in await history(owner_conn, world.a, "pipeline_stage", contacted["id"])
        if e["field"] == "name"
    ).items()

    response = await client.patch(f"{url}/stages/{contacted['id']}", json={"key": "hot"})
    assert response.status_code == 422 and response.json()["error"]["code"] == "immutable_field"
    response = await client.patch(url, json={"kind": "sponsorship"})
    assert response.status_code == 422 and response.json()["error"]["code"] == "immutable_field"

    # A stale token is a conflict.
    response = await client.patch(
        f"{url}/stages/{contacted['id']}",
        json={"name": "Igen", "expected_updated_at": contacted["updated_at"]},
    )
    assert response.status_code == 409 and response.json()["error"]["code"] == "stale_write"


async def test_every_pipeline_keeps_an_open_a_won_and_a_lost_stage(
    world: World, client: httpx.AsyncClient, app_conn: AppConnection
) -> None:
    await as_user(app_conn, client, world.a.admin)
    blank = await new_pipeline(client, world.a, "Tom")
    url = f"/api/o/{world.a.slug}/pipelines/{blank['id']}/stages"
    open_, won, lost = blank["stages"]

    for stage in (open_, won, lost):
        response = await client.delete(f"{url}/{stage['id']}")
        assert response.status_code == 422, response.text
        assert response.json()["error"]["code"] == "pipeline_stage_categories"
    response = await client.patch(f"{url}/{won['id']}", json={"category": "open"})
    assert response.json()["error"]["code"] == "pipeline_stage_categories"

    # A second won stage can go; then the first one can too.
    response = await client.post(url, json={"name": "Avtal", "category": "won"})
    assert response.status_code == 201, response.text
    assert response.json()["stage"]["key"] == "avtal"
    assert (await client.delete(f"{url}/{won['id']}")).status_code == 200


async def test_new_open_stage_goes_before_the_closed_stages_and_reorder(
    world: World, client: httpx.AsyncClient, app_conn: AppConnection
) -> None:
    await as_user(app_conn, client, world.a.admin)
    blank = await new_pipeline(client, world.a, "Ordning")
    url = f"/api/o/{world.a.slug}/pipelines/{blank['id']}/stages"

    response = await client.post(url, json={"name": "Möte bokat"})
    assert response.status_code == 201
    [after] = [p for p in await pipelines(client, world.a) if p["id"] == blank["id"]]
    assert [s["name"] for s in after["stages"]] == ["Ny", "Möte bokat", "Vunnen", "Förlorad"]
    assert after["stages"][1]["key"] == "mote_bokat"

    order = [s["id"] for s in reversed(after["stages"])]
    assert (await client.post(f"{url}/reorder", json={"stage_ids": order})).status_code == 204
    [after] = [p for p in await pipelines(client, world.a) if p["id"] == blank["id"]]
    assert [s["id"] for s in after["stages"]] == order
    response = await client.post(f"{url}/reorder", json={"stage_ids": order[:2]})
    assert response.status_code == 422


async def test_removing_a_stage_with_deals_moves_them_with_history(
    world: World, client: httpx.AsyncClient, app_conn: AppConnection, owner_conn: AppConnection
) -> None:
    await as_user(app_conn, client, world.a.admin)
    by_key = await stages(client, world.a)
    demo, negotiation = by_key["demo_done"], by_key["negotiation"]
    deals = [await deal(client, world.a, name=f"Affär {i}", stage_id=demo["id"]) for i in range(3)]
    url = f"/api/o/{world.a.slug}/pipelines/{demo['pipeline_id']}/stages/{demo['id']}"

    counts = (await client.get(f"/api/o/{world.a.slug}/pipelines/deal-counts")).json()["counts"]
    assert counts[demo["id"]] == 3
    response = await client.delete(url)
    assert response.status_code == 409
    error = response.json()["error"]
    assert error["code"] == "move_target_required" and error["deals"] == 3
    response = await client.delete(url, params={"move_to_stage_id": demo["id"]})
    assert response.status_code == 422

    response = await client.delete(url, params={"move_to_stage_id": negotiation["id"]})
    assert response.status_code == 200 and response.json() == {"moved": 3}

    remaining = await stages(client, world.a)
    assert "demo_done" not in remaining
    for created in deals:
        shown = (await client.get(f"/api/o/{world.a.slug}/deals/{created['id']}")).json()["deal"]
        assert shown["stage_id"] == negotiation["id"]
        events = await history(owner_conn, world.a, "deal", created["id"])
        assert {
            "field": "stage_id",
            "old_value": demo["id"],
            "new_value": negotiation["id"],
        }.items() <= next(e for e in events if e["field"] == "stage_id").items()
    async with in_context(owner_conn, org_id=world.a.id):
        cur = await owner_conn.execute(
            "select count(*) as n from deals d join pipeline_stages s on s.id = d.stage_id"
            " where d.organization_id = %s and s.deleted_at is not null",
            (world.a.id,),
        )
        row = await cur.fetchone()
    assert row is not None and row["n"] == 0


async def test_removing_a_pipeline_moves_deals_to_the_same_kind_and_never_the_last(
    world: World, client: httpx.AsyncClient, app_conn: AppConnection
) -> None:
    await as_user(app_conn, client, world.a.admin)
    [default] = await pipelines(client, world.a)
    response = await client.delete(f"/api/o/{world.a.slug}/pipelines/{default['id']}")
    assert response.status_code == 409 and response.json()["error"]["code"] == "last_pipeline"

    extra = await new_pipeline(client, world.a, "Extra")
    sponsor = await new_pipeline(client, world.a, "Sponsorer", "sponsorship", "sponsorship")
    created = await deal(client, world.a, stage_id=extra["stages"][0]["id"])
    url = f"/api/o/{world.a.slug}/pipelines/{extra['id']}"

    assert (await client.delete(url)).json()["error"]["code"] == "move_target_required"
    response = await client.delete(url, params={"move_to_stage_id": sponsor["stages"][0]["id"]})
    assert response.status_code == 422  # another kind
    response = await client.delete(url, params={"move_to_stage_id": extra["stages"][1]["id"]})
    assert response.status_code == 422  # its own stage

    won = next(s for s in default["stages"] if s["category"] == "won")
    response = await client.delete(url, params={"move_to_stage_id": won["id"]})
    assert response.status_code == 200 and response.json() == {"moved": 1}
    shown = (await client.get(f"/api/o/{world.a.slug}/deals/{created['id']}")).json()["deal"]
    assert shown["pipeline_id"] == default["id"] and shown["stage_id"] == won["id"]
    assert shown["closed_at"] is not None  # the #37 stage rules applied
    assert {p["id"] for p in await pipelines(client, world.a)} == {default["id"], sponsor["id"]}

    # The empty sponsorship pipeline goes directly; the default moves when it is removed.
    response = await client.patch(
        f"/api/o/{world.a.slug}/pipelines/{sponsor['id']}", json={"is_default": True}
    )
    assert response.status_code == 200 and response.json()["pipeline"]["is_default"]
    assert (await client.delete(f"/api/o/{world.a.slug}/pipelines/{sponsor['id']}")).json() == {
        "moved": 0
    }
    [left] = await pipelines(client, world.a)
    assert left["id"] == default["id"] and left["is_default"]


async def test_another_organizations_stage_is_never_a_target(
    world: World, client: httpx.AsyncClient, app_conn: AppConnection
) -> None:
    await as_user(app_conn, client, world.b.admin)
    b_stage = next(iter((await stages(client, world.b)).values()))
    await as_user(app_conn, client, world.a.admin)
    by_key = await stages(client, world.a)
    await deal(client, world.a, stage_id=by_key["contacted"]["id"])
    url = (
        f"/api/o/{world.a.slug}/pipelines/{by_key['contacted']['pipeline_id']}"
        f"/stages/{by_key['contacted']['id']}"
    )

    response = await client.delete(url, params={"move_to_stage_id": b_stage["id"]})

    assert response.status_code == 422
    assert "contacted" in await stages(client, world.a)
