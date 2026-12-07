"""Regression tests for the security review of 2026-12-06: the generic delete and restore
are limited to record types (finding 6), and an erased person's address cannot be added
again (finding 7). All names and addresses are fictional (R2)."""

import httpx
import pytest

from crm.core.config import get_settings
from crm.gdpr.email_hash import email_hash
from integration.conftest import AppConnection
from integration.kunder.test_people import World, person, world  # noqa: F401
from integration.tenancy import in_context
from integration.test_members import as_user

pytestmark = pytest.mark.integration


async def _field_option(owner: AppConnection, world: World) -> str:  # noqa: F811
    async with in_context(owner, org_id=world.a.id):
        cur = await owner.execute(
            "select id from field_options where organization_id = %s and deleted_at is null"
            " limit 1",
            (world.a.id,),
        )
        row = await cur.fetchone()
    assert row is not None
    return str(row["id"])


async def _deleted_at(owner: AppConnection, world: World, option_id: str) -> object:  # noqa: F811
    async with in_context(owner, org_id=world.a.id):
        cur = await owner.execute(
            "select deleted_at from field_options where id = %s", (option_id,)
        )
        row = await cur.fetchone()
    assert row is not None
    return row["deleted_at"]


@pytest.mark.parametrize("role", ["member", "owner"])
async def test_generic_delete_refuses_configuration_types(
    client: httpx.AsyncClient,
    app_conn: AppConnection,
    owner_conn: AppConnection,
    world: World,  # noqa: F811
    role: str,
) -> None:
    option = await _field_option(owner_conn, world)
    await as_user(app_conn, client, getattr(world.a, role))

    response = await client.post(
        f"/api/o/{world.a.slug}/records/field_option/delete", json={"ids": [option]}
    )

    assert response.status_code == 404
    assert await _deleted_at(owner_conn, world, option) is None


async def test_generic_restore_of_configuration_is_admin_only(
    client: httpx.AsyncClient,
    app_conn: AppConnection,
    owner_conn: AppConnection,
    world: World,  # noqa: F811
) -> None:
    async with in_context(owner_conn, org_id=world.a.id):
        cur = await owner_conn.execute(
            "insert into tags (organization_id, name, deleted_at, deleted_by_user_id)"
            " values (%s, 'Gammal tagg', now(), %s) returning id",
            (world.a.id, world.a.member),
        )
        tag = str((await cur.fetchone())["id"])
    await as_user(app_conn, client, world.a.member)
    url = f"/api/o/{world.a.slug}/records/tag/restore"

    refused = await client.post(url, json={"ids": [tag]})
    assert refused.status_code == 403

    await as_user(app_conn, client, world.a.admin)
    restored = await client.post(url, json={"ids": [tag]})
    assert restored.status_code == 200, restored.text
    assert restored.json()["restored"] == [tag]


async def test_generic_delete_still_serves_records(
    client: httpx.AsyncClient,
    app_conn: AppConnection,
    world: World,  # noqa: F811
) -> None:
    await as_user(app_conn, client, world.a.member)
    created = await person(client, world.a)
    assert created.status_code == 201, created.text
    person_id = created.json()["person"]["id"]

    response = await client.post(
        f"/api/o/{world.a.slug}/records/person/delete", json={"ids": [person_id]}
    )

    assert response.json() == {"deleted": 1}


async def test_an_erased_address_cannot_be_added_again(
    client: httpx.AsyncClient,
    app_conn: AppConnection,
    owner_conn: AppConnection,
    world: World,  # noqa: F811
) -> None:
    address = "raderad.person@example.test"
    async with in_context(owner_conn, org_id=world.a.id):
        await owner_conn.execute(
            "insert into gdpr_suppressions (organization_id, email_hash, reason)"
            " values (%s, %s, 'subject_request')",
            (world.a.id, email_hash(get_settings(), world.a.id, address)),
        )
    await as_user(app_conn, client, world.a.member)

    refused = await person(client, world.a, emails=[{"email": address.upper()}])
    assert refused.status_code == 409
    assert refused.json()["error"]["code"] == "email_suppressed"

    # The suppression is per organization: B never erased this person.
    await as_user(app_conn, client, world.b.member)
    allowed = await person(client, world.b, emails=[{"email": address}])
    assert allowed.status_code == 201, allowed.text
