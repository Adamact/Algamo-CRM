"""`Cache-Control: no-store` on authenticated API responses (#133): no personal data in
browser, proxy or back/forward caches, and nothing the installable app could keep."""

import httpx
import pytest

from .conftest import AppConnection
from .test_members import Org, as_user, make_org

pytestmark = pytest.mark.integration


@pytest.fixture
async def org(owner_conn: AppConnection) -> Org:
    return await make_org(owner_conn, "Cachefri AB")


async def test_authenticated_api_responses_are_never_stored(
    client: httpx.AsyncClient, app_conn: AppConnection, org: Org
) -> None:
    await as_user(app_conn, client, org.owner)
    base = f"/api/o/{org.slug}"

    responses = {
        "session": await client.get("/api/auth/session"),
        "org context": await client.get(f"{base}/context"),
        "companies": await client.get(f"{base}/companies"),
        "audit csv": await client.post(f"{base}/audit-log/export.csv", json={}),
        "not found": await client.get(f"{base}/companies/00000000-0000-0000-0000-000000000000"),
    }

    for name, response in responses.items():
        assert response.status_code < 500, (name, response.status_code)
        assert response.headers["cache-control"] == "no-store", name
    assert responses["audit csv"].headers["content-type"].startswith("text/csv")


async def test_sign_out_response_is_not_stored(
    client: httpx.AsyncClient, app_conn: AppConnection, org: Org
) -> None:
    await as_user(app_conn, client, org.member)
    response = await client.post("/api/auth/logout")
    assert response.headers["cache-control"] == "no-store"
