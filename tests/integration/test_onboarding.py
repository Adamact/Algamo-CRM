"""Kom igång (#29): steps per permission, done-states, dismissal per organization, and
registered steps."""

import httpx
import pytest

from crm.tenant.onboarding import register_onboarding_step, unregister_onboarding_step

from .conftest import AppConnection
from .tenancy import in_context
from .test_members import Org, as_user, make_org

pytestmark = pytest.mark.integration


async def _checklist(client: httpx.AsyncClient, org: Org) -> dict:
    response = await client.get(f"/api/o/{org.slug}/onboarding")
    assert response.status_code == 200, response.text
    return response.json()


def _done(body: dict) -> dict[str, bool]:
    return {step["id"]: step["done"] for step in body["steps"]}


async def test_owners_and_admins_see_the_steps_members_and_readers_none(
    client: httpx.AsyncClient, app_conn: AppConnection, owner_conn: AppConnection
) -> None:
    org = await make_org(owner_conn, "Kom Igång AB")
    for user in (org.owner, org.admin):
        await as_user(app_conn, client, user)
        body = await _checklist(client, org)
        assert [s["id"] for s in body["steps"]] == ["settings", "invite"]
        assert body["steps"][0]["href"] == f"/o/{org.slug}/settings/general"
    for user in (org.member, org.reader):
        await as_user(app_conn, client, user)
        body = await _checklist(client, org)
        assert body["steps"] == [] and body["total"] == 0
        assert (await client.post(f"/api/o/{org.slug}/onboarding/dismiss")).status_code == 403


async def test_steps_are_done_after_saving_settings_and_inviting(
    client: httpx.AsyncClient, app_conn: AppConnection, owner_conn: AppConnection
) -> None:
    org = await make_org(owner_conn, "Nystart AB")
    # make_org adds four members; a fresh org has only its owner.
    async with in_context(owner_conn, org_id=org.id):
        await owner_conn.execute(
            "update memberships set status = 'deactivated' where organization_id = %s"
            " and user_id <> %s",
            (org.id, org.owner),
        )
    await as_user(app_conn, client, org.owner)
    assert _done(await _checklist(client, org)) == {"settings": False, "invite": False}

    # Dismissing writes settings.general: that is not "Fyll i organisationsinställningar".
    await client.post(f"/api/o/{org.slug}/onboarding/dismiss")
    await client.post(f"/api/o/{org.slug}/onboarding/restore")
    assert _done(await _checklist(client, org))["settings"] is False

    current = (await client.get(f"/api/o/{org.slug}/settings/general")).json()
    saved = await client.patch(
        f"/api/o/{org.slug}/settings/general",
        json={"name": "Nystart Sverige AB", "expected_updated_at": current["updated_at"]},
    )
    assert saved.status_code == 200, saved.text
    invited = await client.post(
        f"/api/o/{org.slug}/invitations", json={"email": "ny@example.com", "role": "member"}
    )
    assert invited.status_code == 200, invited.text

    body = await _checklist(client, org)
    assert _done(body) == {"settings": True, "invite": True}
    assert (body["done"], body["total"]) == (2, 2)


async def test_dismissal_is_per_organization_and_recorded(
    client: httpx.AsyncClient, app_conn: AppConnection, owner_conn: AppConnection
) -> None:
    first, second = await make_org(owner_conn, "Första AB"), await make_org(owner_conn, "Andra AB")
    await as_user(app_conn, client, first.owner)

    dismissed = await client.post(f"/api/o/{first.slug}/onboarding/dismiss")
    assert dismissed.json()["dismissed"] is True
    await as_user(app_conn, client, first.admin)
    assert (await _checklist(client, first))["dismissed"] is True  # every admin of the org
    await as_user(app_conn, client, second.owner)
    assert (await _checklist(client, second))["dismissed"] is False

    await as_user(app_conn, client, first.owner)
    restored = await client.post(f"/api/o/{first.slug}/onboarding/restore")
    assert restored.json()["dismissed"] is False

    async with in_context(owner_conn, org_id=first.id):
        cur = await owner_conn.execute(
            "select metadata from audit_log where organization_id = %s"
            " and action = 'org.settings_updated' order by occurred_at",
            (first.id,),
        )
        audits = [row["metadata"] for row in await cur.fetchall()]
        cur = await owner_conn.execute(
            "select count(*) as n from record_events where organization_id = %s"
            " and entity_type = 'organization' and field like 'settings.general%%'",
            (first.id,),
        )
        history = (await cur.fetchone())["n"]
    assert audits == [
        {"section": "general", "keys": ["onboarding_dismissed"]},
        {"section": "general", "keys": ["onboarding_dismissed"]},
    ]
    assert history >= 2


async def test_a_registered_step_appears_for_those_with_its_permission(
    client: httpx.AsyncClient, app_conn: AppConnection, owner_conn: AppConnection
) -> None:
    async def never(conn: object, ctx: object) -> bool:
        return False

    register_onboarding_step(
        "test_import",
        "onboarding.steps.settings",
        "/o/{org_slug}/import",
        permission="records.write",
        is_done=never,
    )
    try:
        org = await make_org(owner_conn, "Steg AB")
        await as_user(app_conn, client, org.member)
        body = await _checklist(client, org)
        assert [(s["id"], s["href"]) for s in body["steps"]] == [
            ("test_import", f"/o/{org.slug}/import")
        ]
        await as_user(app_conn, client, org.reader)
        assert (await _checklist(client, org))["steps"] == []
    finally:
        unregister_onboarding_step("test_import")


async def test_the_template_survives_a_dismissal(
    client: httpx.AsyncClient, app_conn: AppConnection, owner_conn: AppConnection
) -> None:
    org = await make_org(owner_conn, "Mall AB")
    async with in_context(owner_conn, org_id=org.id):
        await owner_conn.execute(
            """update organizations set settings = '{"general": {"template": "sponsorship"}}'"""
            " where id = %s",
            (org.id,),
        )
    await as_user(app_conn, client, org.owner)
    await client.post(f"/api/o/{org.slug}/onboarding/dismiss")
    async with in_context(owner_conn, org_id=org.id):
        cur = await owner_conn.execute(
            "select settings -> 'general' as general from organizations where id = %s", (org.id,)
        )
        general = (await cur.fetchone())["general"]
    assert general == {"template": "sponsorship", "onboarding_dismissed": True}
