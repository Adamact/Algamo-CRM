"""Accepting the personuppgiftsbiträdesavtal in the app (#114)."""

import uuid
from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest

from crm.core.db import Database
from crm.legal import dpa
from crm.legal.gdpr_role import GdprRoleError, set_gdpr_role
from crm.legal.versions import DPA_VERSION
from integration.conftest import AppConnection, HarnessDatabase
from integration.tenancy import in_context
from integration.test_members import Org, as_user, make_org

pytestmark = pytest.mark.integration

TITLE = "Ordförande"


@pytest.fixture
async def db(test_database: HarnessDatabase) -> AsyncIterator[Database]:
    database = Database(test_database.app_url, max_size=2)
    await database.open()
    try:
        yield database
    finally:
        await database.close()


def url(org: Org, path: str = "") -> str:
    return f"/api/o/{org.slug}/settings/privacy/dpa{path}"


async def accept(client: httpx.AsyncClient, org: Org, **overrides: Any) -> httpx.Response:
    body = {"version": DPA_VERSION, "signatory_title": TITLE, "has_authority": True}
    return await client.post(url(org, "/accept"), json={**body, **overrides})


async def audit_rows(owner: AppConnection, org: Org, action: str) -> list[dict[str, Any]]:
    async with in_context(owner, org_id=org.id):
        cur = await owner.execute(
            "select actor_user_id, actor_type, metadata from audit_log"
            " where organization_id = %s and action = %s order by occurred_at",
            (org.id, action),
        )
        return [dict(row) for row in await cur.fetchall()]


async def settings_events(owner: AppConnection, org: Org) -> list[dict[str, Any]]:
    async with in_context(owner, org_id=org.id):
        cur = await owner.execute(
            "select field, old_value, new_value, actor_user_id from record_events"
            " where organization_id = %s and entity_type = 'organization'"
            " and field in ('settings.privacy', 'gdpr_role') order by occurred_at, id",
            (org.id,),
        )
        return [dict(row) for row in await cur.fetchall()]


async def test_an_admin_accepts_and_it_is_stored_audited_and_in_the_history(
    client: httpx.AsyncClient, app_conn: AppConnection, owner_conn: AppConnection
) -> None:
    org = await make_org(owner_conn, "Avtal AB")
    await as_user(app_conn, client, org.member)
    before = (await client.get(url(org))).json()["dpa"]
    assert before["state"] == "not_accepted"
    assert before["gdpr_role"] == "customer_controller"
    assert before["current_version"] == DPA_VERSION and before["accepted_version"] is None

    await as_user(app_conn, client, org.admin)
    response = await accept(client, org, signatory_title=f"  {TITLE} ")
    assert response.status_code == 200, response.text
    status = response.json()["dpa"]
    assert status["state"] == "accepted"
    assert status["accepted_version"] == DPA_VERSION
    assert status["signatory_title"] == TITLE
    assert status["accepted_by_name"] and status["accepted_at"]

    # Members read the same state.
    await as_user(app_conn, client, org.member)
    assert (await client.get(url(org))).json()["dpa"] == status

    [row] = await audit_rows(owner_conn, org, "privacy.dpa_accepted")
    assert row["actor_user_id"] == org.admin
    assert row["metadata"]["version"] == DPA_VERSION
    assert row["metadata"]["previous_version"] is None

    [event] = await settings_events(owner_conn, org)
    assert event["actor_user_id"] == org.admin
    assert event["new_value"]["dpa_version"] == DPA_VERSION
    assert event["new_value"]["dpa_accepted_by"] == str(org.admin)
    assert event["new_value"]["dpa_signatory_title"] == TITLE


async def test_accepting_the_accepted_version_again_changes_nothing(
    client: httpx.AsyncClient, app_conn: AppConnection, owner_conn: AppConnection
) -> None:
    org = await make_org(owner_conn, "Två gånger AB")
    await as_user(app_conn, client, org.admin)
    first = (await accept(client, org)).json()["dpa"]
    await as_user(app_conn, client, org.owner)
    second = await accept(client, org, signatory_title="Kassör")
    assert second.status_code == 200
    assert second.json()["dpa"] == first
    assert len(await audit_rows(owner_conn, org, "privacy.dpa_accepted")) == 1


async def test_members_and_readers_get_403(
    client: httpx.AsyncClient, app_conn: AppConnection, owner_conn: AppConnection
) -> None:
    org = await make_org(owner_conn, "Medlem AB")
    for user in (org.member, org.reader):
        await as_user(app_conn, client, user)
        response = await accept(client, org)
        assert response.status_code == 403, response.text
    await as_user(app_conn, client, org.admin)
    assert (await client.get(url(org))).json()["dpa"]["state"] == "not_accepted"


@pytest.mark.parametrize(
    ("overrides", "status", "code"),
    [
        ({"version": "0.9"}, 409, "dpa_version_mismatch"),
        ({"has_authority": False}, 400, "dpa_authority_required"),
        ({"signatory_title": "   "}, 400, "invalid_field"),
    ],
)
async def test_refused_acceptances(
    client: httpx.AsyncClient,
    app_conn: AppConnection,
    owner_conn: AppConnection,
    overrides: dict[str, Any],
    status: int,
    code: str,
) -> None:
    org = await make_org(owner_conn, "Fel AB")
    await as_user(app_conn, client, org.admin)
    response = await accept(client, org, **overrides)
    assert response.status_code == status, response.text
    assert response.json()["error"]["code"] == code
    assert (await client.get(url(org))).json()["dpa"]["state"] == "not_accepted"
    assert await audit_rows(owner_conn, org, "privacy.dpa_accepted") == []


async def test_a_new_dpa_version_asks_for_a_new_acceptance(
    client: httpx.AsyncClient,
    app_conn: AppConnection,
    owner_conn: AppConnection,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    org = await make_org(owner_conn, "Ny version AB")
    await as_user(app_conn, client, org.admin)
    assert (await accept(client, org)).status_code == 200

    monkeypatch.setattr(dpa, "DPA_VERSION", "2.0")
    status = (await client.get(url(org))).json()["dpa"]
    assert status["state"] == "new_version"
    assert status["accepted_version"] == DPA_VERSION and status["current_version"] == "2.0"

    # The old version can no longer be accepted; the new one can.
    assert (await accept(client, org)).status_code == 409
    response = await accept(client, org, version="2.0")
    assert response.status_code == 200, response.text
    assert response.json()["dpa"]["state"] == "accepted"
    rows = await audit_rows(owner_conn, org, "privacy.dpa_accepted")
    assert [row["metadata"]["previous_version"] for row in rows] == [None, DPA_VERSION]


async def test_the_generic_settings_patch_cannot_forge_an_acceptance(
    client: httpx.AsyncClient, app_conn: AppConnection, owner_conn: AppConnection
) -> None:
    """The dpa_* and lia_updated_* keys are server keys of the privacy section."""
    org = await make_org(owner_conn, "Förfalskning AB")
    await as_user(app_conn, client, org.admin)
    forged = {
        "dpa_version": DPA_VERSION,
        "dpa_accepted_at": "2026-01-01T00:00:00+00:00",
        "dpa_accepted_by": str(org.owner),
        "dpa_signatory_title": "VD",
        "lia_updated_by": str(org.owner),
    }
    response = await client.patch(f"/api/o/{org.slug}/settings/sections/privacy", json=forged)
    assert response.status_code == 200, response.text
    response = await client.put(f"/api/o/{org.slug}/settings/privacy", json=forged)
    assert response.status_code == 200, response.text
    assert (await client.get(url(org))).json()["dpa"]["state"] == "not_accepted"
    settings = (await client.get(f"/api/o/{org.slug}/settings/privacy")).json()["settings"]
    assert settings["lia_updated_by"] is None and settings["dpa_accepted_by"] is None


async def test_a_controller_self_org_has_nothing_to_accept(
    client: httpx.AsyncClient, app_conn: AppConnection, owner_conn: AppConnection, db: Database
) -> None:
    org = await make_org(owner_conn, "Älgamo Software AB")
    assert await set_gdpr_role(db, org.id, "controller_self", operator="ops") == (
        "customer_controller"
    )
    # Unchanged: no second audit row.
    assert await set_gdpr_role(db, org.id, "controller_self", operator="ops") == "controller_self"
    [row] = await audit_rows(owner_conn, org, "org.gdpr_role_changed")
    assert row["actor_type"] == "system"
    assert row["metadata"] == {
        "old": "customer_controller",
        "new": "controller_self",
        "operator": "ops",
    }
    [event] = await settings_events(owner_conn, org)
    assert (event["field"], event["old_value"], event["new_value"]) == (
        "gdpr_role",
        "customer_controller",
        "controller_self",
    )

    await as_user(app_conn, client, org.admin)
    assert (await client.get(url(org))).json()["dpa"]["state"] == "not_applicable"
    response = await accept(client, org)
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "dpa_not_applicable"


async def test_set_gdpr_role_refuses_unknown_roles_and_orgs(
    owner_conn: AppConnection, db: Database
) -> None:
    org = await make_org(owner_conn, "Roll AB")
    with pytest.raises(GdprRoleError):
        await set_gdpr_role(db, org.id, "processor", operator="ops")
    with pytest.raises(GdprRoleError):
        await set_gdpr_role(db, uuid.uuid4(), "controller_self", operator="ops")
