"""Inställningar → Översikt → Tratt (#98): the template's stage mapping, admins only,
field history and audit log, a stale form, and the widgets following the settings."""

from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

import httpx
import pytest

from crm.core import clock
from crm.core.db import Database
from crm.kunder.templates import seed_kunder_defaults
from crm.tenant.tx import system_tx
from integration.conftest import AppConnection, HarnessDatabase
from integration.dashboard.funnel_world import World, november, seeded_org
from integration.tenancy import in_context, sign_in
from integration.test_members import as_user, make_org

pytestmark = pytest.mark.integration

URL = "/api/o/{slug}/settings/dashboard/funnel"


@pytest.fixture
def frozen() -> Iterator[None]:
    with clock.freeze(datetime(2026, 12, 8, 9, 0, tzinfo=UTC)):
        yield


async def put(client: httpx.AsyncClient, slug: str, body: dict[str, Any]) -> httpx.Response:
    return await client.put(URL.format(slug=slug), json=body)


def mapping(settings: dict[str, Any]) -> dict[str, str | None]:
    return {s["name"]: s["funnel_step"] for p in settings["pipelines"] for s in p["stages"]}


async def test_defaults_admins_only_history_and_audit(
    client: httpx.AsyncClient,
    owner_conn: AppConnection,
    app_conn: AppConnection,
    test_database: HarnessDatabase,
    frozen: None,
) -> None:
    org = await seeded_org(owner_conn, test_database, "Inställd AB")
    world = await World(owner_conn, org).load()
    await november(world)

    await sign_in(app_conn, client, org.member)
    initial = (await client.get(URL.format(slug=org.slug))).json()
    assert initial["last_step_label"] == "Kund" and initial["updated_at"] is None
    assert initial["can_edit"] is False
    assert mapping(initial) == {
        "Ny lead": None,
        "Kontaktad": None,
        "Möte bokat": "meeting",
        "Demo genomförd": "meeting",
        "Offert skickad": "offer",
        "Förhandling": "offer",
        "Vunnen": "won",
        "Förlorad": None,
    }
    stage_id = {s["name"]: s["id"] for p in initial["pipelines"] for s in p["stages"]}
    body = {
        "last_step_label": "Kund",
        "stages": [{"stage_id": stage_id["Offert skickad"], "funnel_step": None}],
        "expected_updated_at": None,
    }
    assert (await put(client, org.slug, body)).status_code == 403

    await as_user(app_conn, client, org.admin)
    funnel_url = f"/api/o/{org.slug}/dashboard/funnel"
    before = (await client.get(funnel_url, params={"period": "last_month"})).json()
    assert [s["count"] for s in before["steps"]] == [10, 4, 3, 2, 1]

    # "Offert skickad" no longer an offer; the label is Avtal.
    body["last_step_label"] = "  Avtal "
    saved = await put(client, org.slug, body)
    assert saved.status_code == 200, saved.text
    first = saved.json()
    assert first["last_step_label"] == "Avtal" and first["updated_by"]["id"] == str(org.admin)
    assert mapping(first)["Offert skickad"] is None
    after = (await client.get(funnel_url, params={"period": "last_month"})).json()
    assert after["last_step_label"] == "Avtal"
    # Both offers went through Offert skickad only: Offert is now just the customer.
    assert [s["count"] for s in after["steps"]] == [10, 4, 3, 1, 1]

    # A mapping-only save moves the token too; the old form is stale.
    again = await put(
        client,
        org.slug,
        {
            "last_step_label": "Avtal",
            "stages": [{"stage_id": stage_id["Demo genomförd"], "funnel_step": "offer"}],
            "expected_updated_at": first["updated_at"],
        },
    )
    assert again.status_code == 200, again.text
    stale = await put(client, org.slug, {**body, "expected_updated_at": first["updated_at"]})
    assert stale.status_code == 409
    assert (await put(client, org.slug, {**body, "expected_updated_at": None})).status_code == 409
    # Nothing changed: no new audit row.
    unchanged = await put(
        client,
        org.slug,
        {
            "last_step_label": "Avtal",
            "stages": [],
            "expected_updated_at": again.json()["updated_at"],
        },
    )
    assert unchanged.status_code == 200
    invalid = await put(
        client,
        org.slug,
        {"last_step_label": " ", "stages": [], "expected_updated_at": again.json()["updated_at"]},
    )
    assert invalid.status_code == 422

    async with in_context(owner_conn, org_id=org.id):
        cur = await owner_conn.execute(
            "select entity_type, entity_id, field, old_value, new_value, actor_user_id"
            "  from record_events where organization_id = %s and action = 'updated'"
            "   and entity_type in ('dashboard_settings', 'pipeline_stage')"
            " order by occurred_at",
            (org.id,),
        )
        history = [dict(row) for row in await cur.fetchall()]
        cur = await owner_conn.execute(
            "select metadata, actor_user_id from audit_log where organization_id = %s"
            " and action = 'org.settings_updated' order by occurred_at",
            (org.id,),
        )
        audits = [dict(row) for row in await cur.fetchall()]
    assert [(e["entity_type"], e["field"], e["old_value"], e["new_value"]) for e in history] == [
        ("pipeline_stage", "funnel_step", "offer", None),
        ("pipeline_stage", "funnel_step", "meeting", "offer"),
    ]
    assert {e["actor_user_id"] for e in history} == {org.admin}
    # The first save created the settings row (its history is a `created` event).
    assert [a["metadata"] for a in audits] == [
        {"section": "dashboard", "keys": ["funnel_last_step_label", "funnel_step"], "stages": 1},
        {"section": "dashboard", "keys": ["funnel_step"], "stages": 1},
    ]
    assert {a["actor_user_id"] for a in audits} == {org.admin}

    # Renaming the label again is a field change of the settings row.
    latest = (await client.get(URL.format(slug=org.slug))).json()
    renamed = await put(
        client,
        org.slug,
        {"last_step_label": "Kund", "stages": [], "expected_updated_at": latest["updated_at"]},
    )
    assert renamed.status_code == 200
    async with in_context(owner_conn, org_id=org.id):
        cur = await owner_conn.execute(
            "select field, old_value, new_value from record_events where organization_id = %s"
            " and entity_type = 'dashboard_settings' and action = 'updated'",
            (org.id,),
        )
        rows = [tuple(row.values()) for row in await cur.fetchall()]
    assert rows == [("funnel_last_step_label", "Avtal", "Kund")]


async def test_a_sponsorship_organization_counts_sponsors(
    owner_conn: AppConnection, test_database: HarnessDatabase
) -> None:
    org = await make_org(owner_conn, "Sponsring AB")
    db = Database(test_database.app_url, max_size=1)
    await db.open()
    try:
        async with system_tx(db, org.id) as conn:
            await seed_kunder_defaults(conn, org.id, "sponsorship")
    finally:
        await db.close()
    async with in_context(owner_conn, org_id=org.id):
        cur = await owner_conn.execute(
            "select s.name, s.funnel_step from pipeline_stages s"
            " where s.organization_id = %s order by s.position",
            (org.id,),
        )
        steps = {row["name"]: row["funnel_step"] for row in await cur.fetchall()}
        cur = await owner_conn.execute(
            "select funnel_last_step_label from org_dashboard_settings where organization_id = %s",
            (org.id,),
        )
        row = await cur.fetchone()
    assert row is not None and row["funnel_last_step_label"] == "Sponsor"
    assert steps == {
        "Att kontakta": None,
        "Kontaktad": None,
        "Möte/presentation": "meeting",
        "Förslag skickat": "offer",
        "Förhandling": "offer",
        "Avtal klart": "won",
        "Avböjt": None,
    }
