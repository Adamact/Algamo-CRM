"""GDPR provenance and objection per contact (#111)."""

import json
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from typing import Any

import httpx
import pytest

from crm.core.db import Database
from crm.privacy.provenance import merge_privacy_fields, set_provenance
from crm.tenant.tx import system_tx
from integration.conftest import AppConnection, HarnessDatabase
from integration.kunder.test_deals import World, _seeded
from integration.tenancy import in_context
from integration.test_members import Org, as_user

pytestmark = pytest.mark.integration


@pytest.fixture
async def world(owner_conn: AppConnection, test_database: HarnessDatabase) -> AsyncIterator[World]:
    db = Database(test_database.app_url, max_size=2)
    await db.open()
    try:
        yield World(
            await _seeded(owner_conn, db, "Integritet A AB", "sales_b2b"),
            await _seeded(owner_conn, db, "Integritet B AB", "sales_b2b"),
            db,
        )
    finally:
        await db.close()


async def person(client: httpx.AsyncClient, org: Org, **values: Any) -> dict[str, Any]:
    response = await client.post(f"/api/o/{org.slug}/people", json=values)
    assert response.status_code == 201, response.text
    return response.json()["person"]


async def privacy(
    client: httpx.AsyncClient, org: Org, person_id: str, **values: Any
) -> httpx.Response:
    return await client.put(f"/api/o/{org.slug}/people/{person_id}/privacy", json=values)


async def events(owner: AppConnection, org: Org, entity_type: str, entity_id: Any) -> list[dict]:
    async with in_context(owner, org_id=org.id):
        cur = await owner.execute(
            "select field, old_value, new_value, actor_user_id from record_events"
            " where organization_id = %s and entity_type = %s and entity_id = %s"
            " order by occurred_at, id",
            (org.id, entity_type, entity_id),
        )
        return [dict(row) for row in await cur.fetchall()]


async def test_new_contacts_get_the_default_legal_basis_and_collected_at(
    world: World, client: httpx.AsyncClient, app_conn: AppConnection
) -> None:
    org = world.a
    await as_user(app_conn, client, org.member)
    first = await person(client, org, first_name="Åsa")
    assert first["legal_basis"] == "legitimate_interest"
    assert first["data_source"] == "manual" and first["collected_at"]
    assert first["do_not_contact"] is False

    await as_user(app_conn, client, org.admin)
    response = await client.put(
        f"/api/o/{org.slug}/settings/privacy", json={"default_legal_basis": "consent"}
    )
    assert response.status_code == 200, response.text
    second = await person(client, org, first_name="Örjan")
    assert second["legal_basis"] == "consent"


async def test_settings_validation_history_and_roles(
    world: World, client: httpx.AsyncClient, app_conn: AppConnection, owner_conn: AppConnection
) -> None:
    org = world.a
    url = f"/api/o/{org.slug}/settings/privacy"
    await as_user(app_conn, client, org.member)
    assert (await client.get(url)).json()["settings"]["stale_after_months"] == 24
    assert (await client.put(url, json={"lia_text": "x"})).status_code == 403

    await as_user(app_conn, client, org.admin)
    for bad in ("http://exempel.test/integritet", "inte en länk"):
        response = await client.put(url, json={"privacy_notice_url": bad})
        assert response.status_code == 422, bad
    response = await client.put(url, json={"stale_after_months": 3})
    assert response.status_code == 422

    response = await client.put(
        url,
        json={
            "lia_text": "Vi kontaktar inköpsansvariga om tjänster som rör deras arbete.",
            "privacy_notice_url": "https://exempel.test/integritet",
            "lia_updated_by": "forged",
        },
    )
    assert response.status_code == 200, response.text
    saved = response.json()["settings"]
    assert saved["lia_updated_by"] == str(org.admin) and saved["lia_updated_at"]
    history = await events(owner_conn, org, "organization", org.id)
    assert any(e["field"] == "settings.privacy" for e in history)


async def test_do_not_contact_rules_and_history(
    world: World, client: httpx.AsyncClient, app_conn: AppConnection, owner_conn: AppConnection
) -> None:
    org = world.a
    await as_user(app_conn, client, org.member)
    contact = await person(client, org, first_name="Märta", last_name="Öst")

    response = await privacy(client, org, contact["id"], do_not_contact=True, legal_basis="other")
    assert response.status_code == 200, response.text
    marked = response.json()["person"]
    assert marked["do_not_contact"] and marked["objected_at"] and marked["legal_basis"] == "other"

    # A member sets it but cannot clear it; an admin can, only with a note.
    response = await privacy(client, org, contact["id"], do_not_contact=False)
    assert response.status_code == 403
    await as_user(app_conn, client, org.admin)
    response = await privacy(client, org, contact["id"], do_not_contact=False)
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "objection_note_required"
    response = await privacy(
        client, org, contact["id"], do_not_contact=False, objection_note="Bad själv om kontakt."
    )
    assert response.status_code == 200
    cleared = response.json()["person"]
    assert not cleared["do_not_contact"] and cleared["objected_at"] == marked["objected_at"]

    history = await events(owner_conn, org, "person", contact["id"])
    changes = [(e["field"], e["old_value"], e["new_value"]) for e in history]
    assert ("legal_basis", "legitimate_interest", "other") in changes
    assert ("do_not_contact", False, True) in changes and ("do_not_contact", True, False) in changes
    assert any(e["field"] == "do_not_contact" and e["actor_user_id"] == org.member for e in history)


async def test_provenance_never_undoes_an_objection(
    world: World, client: httpx.AsyncClient, app_conn: AppConnection, owner_conn: AppConnection
) -> None:
    org = world.a
    await as_user(app_conn, client, org.member)
    contact = await person(client, org, first_name="Per")
    marked = (await privacy(client, org, contact["id"], do_not_contact=True)).json()["person"]

    async with system_tx(world.db, org.id) as conn:
        assert await set_provenance(
            conn, org.id, contact["id"], "import", "kunder_2024.xlsx (rad 14)"
        )
    shown = (await client.get(f"/api/o/{org.slug}/people/{contact['id']}")).json()["person"]

    assert shown["data_source"] == "import"
    assert shown["data_source_detail"] == "kunder_2024.xlsx (rad 14)"
    assert shown["do_not_contact"] and shown["objected_at"] == marked["objected_at"]
    assert shown["collected_at"] == contact["collected_at"]


async def test_organizations_are_separate_controllers(
    world: World, client: httpx.AsyncClient, app_conn: AppConnection, owner_conn: AppConnection
) -> None:
    contacts = {}
    for org in (world.a, world.b):
        await as_user(app_conn, client, org.member)
        contacts[org.slug] = await person(
            client, org, first_name="Åsa", emails=[{"email": "asa@angsbacka.test"}]
        )
    await as_user(app_conn, client, world.a.admin)
    await privacy(client, world.a, contacts[world.a.slug]["id"], do_not_contact=True)

    # B's contact with the same address is unaffected, and A's admin cannot reach it.
    response = await privacy(client, world.a, contacts[world.b.slug]["id"], do_not_contact=True)
    assert response.status_code == 404
    assert (await client.get(f"/api/o/{world.b.slug}/settings/privacy")).status_code in (403, 404)
    async with in_context(owner_conn, org_id=world.b.id):
        cur = await owner_conn.execute(
            "select do_not_contact from people where id = %s", (contacts[world.b.slug]["id"],)
        )
        assert await cur.fetchone() == {"do_not_contact": False}


async def test_privacy_filters_in_the_contacts_table(
    world: World, client: httpx.AsyncClient, app_conn: AppConnection
) -> None:
    org = world.a
    await as_user(app_conn, client, org.member)
    blocked = await person(client, org, first_name="Örjan", last_name="Åkesson")
    informed = await person(client, org, first_name="Ärla", last_name="Ek")
    await privacy(client, org, blocked["id"], do_not_contact=True, legal_basis="consent")
    await privacy(client, org, informed["id"], privacy_info_provided_at="2026-11-30")

    async def names(filters: list[dict[str, Any]]) -> set[str]:
        response = await client.get(
            f"/api/o/{org.slug}/records/person", params={"filters": json.dumps(filters)}
        )
        assert response.status_code == 200, response.text
        return {row["first_name"] for row in response.json()["rows"]}

    assert await names([{"field": "do_not_contact", "op": "true"}]) == {"Örjan"}
    assert await names([{"field": "legal_basis", "op": "any_of", "value": ["consent"]}]) == {
        "Örjan"
    }
    assert "Ärla" not in await names([{"field": "privacy_info_provided_at", "op": "empty"}])
    assert "Örjan" in await names([{"field": "privacy_info_provided_at", "op": "empty"}])


def test_merge_keeps_the_earliest_collection_and_the_strictest_objection() -> None:
    early, late = datetime(2025, 1, 1, tzinfo=UTC), datetime(2026, 6, 1, tzinfo=UTC)
    merged = merge_privacy_fields(
        {"collected_at": late, "do_not_contact": False, "legal_basis": "contract"},
        {
            "collected_at": early,
            "do_not_contact": True,
            "objected_at": late,
            "objection_note": "Nej",
        },
    )
    assert merged["collected_at"] == early and merged["do_not_contact"] is True
    assert merged["objected_at"] == late and merged["legal_basis"] == "contract"
    assert merged["objection_note"] == "Nej"
