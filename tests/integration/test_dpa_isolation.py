"""An admin of organization A can neither read nor accept organization B's DPA (#114)."""

import httpx
import pytest

from crm.legal.versions import DPA_VERSION
from integration.conftest import AppConnection
from integration.test_members import as_user, make_org

pytestmark = pytest.mark.integration


async def test_an_admin_of_a_cannot_read_or_accept_for_b(
    client: httpx.AsyncClient, app_conn: AppConnection, owner_conn: AppConnection
) -> None:
    a = await make_org(owner_conn, "Avtal A AB")
    b = await make_org(owner_conn, "Avtal B AB")
    body = {"version": DPA_VERSION, "signatory_title": "Ordförande", "has_authority": True}

    await as_user(app_conn, client, a.admin)
    read = await client.get(f"/api/o/{b.slug}/settings/privacy/dpa")
    assert read.status_code == 404, read.text
    accepted = await client.post(f"/api/o/{b.slug}/settings/privacy/dpa/accept", json=body)
    assert accepted.status_code == 404, accepted.text
    # A body naming B changes nothing either: the organization is the URL's.
    own = await client.post(
        f"/api/o/{a.slug}/settings/privacy/dpa/accept",
        json={**body, "organization_id": str(b.id)},
    )
    assert own.status_code == 200, own.text

    await as_user(app_conn, client, b.admin)
    status = (await client.get(f"/api/o/{b.slug}/settings/privacy/dpa")).json()["dpa"]
    assert status["state"] == "not_accepted" and status["accepted_by_name"] is None
