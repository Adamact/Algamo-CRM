"""System-defined values (#134, part 3): a template's stages, pipeline and select options
carry a `system_key` (the frontend shows `systemValues.<system_key>`) until renamed."""

from typing import Any

import httpx
import pytest

from integration.conftest import AppConnection
from integration.kunder.test_deals import World, deal, move, stages
from integration.kunder.test_options_tags_admin import by_value, option_settings
from integration.kunder.test_pipelines_admin import (  # noqa: F401 - fixture
    history,
    new_pipeline,
    pipelines,
    world,
)
from integration.test_members import as_user

pytestmark = pytest.mark.integration


def _keys(rows: list[dict[str, Any]], field: str = "key") -> dict[str, str | None]:
    return {row[field]: row["system_key"] for row in rows}


async def test_a_new_organizations_template_values_have_system_keys(
    world: World,  # noqa: F811
    client: httpx.AsyncClient,
    app_conn: AppConnection,
) -> None:
    await as_user(app_conn, client, world.a.member)
    [pipeline] = await pipelines(client, world.a)
    assert pipeline["system_key"] == "pipelines.sales_b2b"
    assert _keys(pipeline["stages"])["meeting_booked"] == "stages.meeting_booked"
    assert all(s["system_key"] == f"stages.{s['key']}" for s in pipeline["stages"])

    company = await option_settings(client, world.a)
    assert _keys(company["status"], "value")["lead"] == "options.company.status.lead"
    assert _keys(company["industry"], "value")["other"] == "options.company.industry.other"
    person = await option_settings(client, world.a, "person")
    assert (
        _keys(person["outreach_status"], "value")["replied"]
        == "options.person.outreach_status.replied"
    )

    # The field lists and the history labels say which options are shown translated.
    meta = (await client.get(f"/api/o/{world.a.slug}/meta/company")).json()
    status = next(f for f in meta["fields"] if f["name"] == "status")
    assert by_value(status["options"], "customer")["system_key"] == (
        "options.company.status.customer"
    )
    entities = (await client.get(f"/api/o/{world.a.slug}/meta/entities")).json()["entities"]
    fields = next(e for e in entities if e["entity_type"] == "company")["fields"]
    assert fields["status"]["option_system_keys"]["lead"] == "options.company.status.lead"
    assert fields["status"]["option_labels"]["lead"] == "Lead"

    # The kanban and Översikt carry the keys too.
    board = (await client.get(f"/api/o/{world.a.slug}/deals/board")).json()
    assert board["pipeline"]["system_key"] == "pipelines.sales_b2b"
    assert board["columns"][0]["stage"]["system_key"] == "stages.new_lead"
    by_stage = (await client.get(f"/api/o/{world.a.slug}/dashboard/pipeline")).json()
    assert by_stage["pipeline"]["system_key"] == "pipelines.sales_b2b"
    assert by_stage["stages"][0]["system_key"] == "stages.new_lead"

    # A deal row names its stage and pipeline; the timeline resolves a move's stages.
    s = await stages(client, world.a)
    created = await deal(client, world.a, stage_id=s["contacted"]["id"])
    assert created["stage"]["system_key"] == "stages.contacted"
    assert created["pipeline_system_key"] == "pipelines.sales_b2b"
    assert (await move(client, world.a, created, s["won"]["id"])).status_code == 200
    timeline = (await client.get(f"/api/o/{world.a.slug}/timeline/deal/{created['id']}")).json()
    assert timeline["records"][s["contacted"]["id"]]["system_key"] == "stages.contacted"
    assert timeline["records"][s["won"]["id"]]["system_key"] == "stages.won"

    # The command menu's search names the stage and the company status the same way.
    found = (await client.get(f"/api/o/{world.a.slug}/search", params={"q": "Attestro"})).json()[
        "groups"
    ]
    assert found["deal"][0]["stage_system_key"] == "stages.won"


async def test_renaming_drops_the_key_and_nothing_else_does(
    world: World,  # noqa: F811
    client: httpx.AsyncClient,
    app_conn: AppConnection,
    owner_conn: AppConnection,
) -> None:
    await as_user(app_conn, client, world.a.admin)
    [pipeline] = await pipelines(client, world.a)
    stages = {s["key"]: s for s in pipeline["stages"]}
    url = f"/api/o/{world.a.slug}/pipelines/{pipeline['id']}"

    # Another column changing keeps the key.
    contacted = stages["contacted"]
    response = await client.patch(
        f"{url}/stages/{contacted['id']}",
        json={"probability": 25, "expected_updated_at": contacted["updated_at"]},
    )
    assert response.status_code == 200, response.text
    [pipeline] = await pipelines(client, world.a)
    contacted = next(s for s in pipeline["stages"] if s["key"] == "contacted")
    assert contacted["system_key"] == "stages.contacted"

    # A rename shows exactly as typed from then on; the other stages keep theirs.
    response = await client.patch(
        f"{url}/stages/{contacted['id']}",
        json={"name": "Het lead", "expected_updated_at": contacted["updated_at"]},
    )
    assert response.status_code == 200, response.text
    [pipeline] = await pipelines(client, world.a)
    keys = _keys(pipeline["stages"])
    assert keys["contacted"] is None and keys["won"] == "stages.won"
    response = await client.patch(url, json={"name": "Våra affärer"})
    assert response.status_code == 200, response.text
    [pipeline] = await pipelines(client, world.a)
    assert pipeline["system_key"] is None

    # The key is never part of the field history.
    events = await history(owner_conn, world.a, "pipeline_stage", contacted["id"])
    assert [e for e in events if e["field"] == "system_key"] == []
    assert any(e["field"] == "name" and e["new_value"] == "Het lead" for e in events)

    lead = by_value((await option_settings(client, world.a))["status"], "lead")
    response = await client.patch(
        f"/api/o/{world.a.slug}/field-options/{lead['id']}",
        json={"label": "Ny kontakt", "expected_updated_at": lead["updated_at"]},
    )
    assert response.status_code == 200, response.text
    statuses = (await option_settings(client, world.a))["status"]
    assert by_value(statuses, "lead")["system_key"] is None
    assert by_value(statuses, "customer")["system_key"] == "options.company.status.customer"


async def test_values_an_admin_adds_have_no_key(
    world: World,  # noqa: F811
    client: httpx.AsyncClient,
    app_conn: AppConnection,
) -> None:
    await as_user(app_conn, client, world.a.admin)
    response = await client.post(
        f"/api/o/{world.a.slug}/field-options",
        json={"object_type": "company", "field_key": "status", "label": "Tackat nej i år"},
    )
    assert response.status_code == 201, response.text
    statuses = (await option_settings(client, world.a))["status"]
    assert by_value(statuses, "tackat_nej_i_ar")["system_key"] is None

    # A pipeline from a template: its name is the admin's, its stages are the template's.
    created = await new_pipeline(client, world.a, "Sponsorer", "sponsorship", "sponsorship")
    assert created["system_key"] is None
    assert _keys(created["stages"])["agreement_signed"] == "stages.agreement_signed"
    response = await client.post(
        f"/api/o/{world.a.slug}/pipelines/{created['id']}/stages",
        json={"name": "Väntar på svar", "category": "open"},
    )
    assert response.status_code == 201, response.text
    [found] = [p for p in await pipelines(client, world.a) if p["id"] == created["id"]]
    assert [s["system_key"] for s in found["stages"] if s["name"] == "Väntar på svar"] == [None]
