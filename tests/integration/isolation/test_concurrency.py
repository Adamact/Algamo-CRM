"""A user in two organizations firing requests at both at once never gets the other
organization's data: no context bleed across pooled connections (R3)."""

import asyncio

import pytest

from .conftest import ClientFactory
from .fixtures import IsolationFixtures

pytestmark = pytest.mark.integration

ITERATIONS = 20


async def test_concurrent_requests_to_both_organizations_never_mix(
    iso: IsolationFixtures, client_as: ClientFactory
) -> None:
    client = await client_as(iso.users["ab_admin"])
    sides = [iso.a, iso.b]

    for _ in range(ITERATIONS):
        requests = []
        for side in sides:
            requests.append(client.get(f"/api/o/{side.slug}/context"))
            requests.append(
                client.get(f"/api/o/{side.slug}/timeline/organization/{side.org_id}?limit=5")
            )
        responses = await asyncio.gather(*requests)

        for index, response in enumerate(responses):
            side = sides[index // 2]
            other = sides[1 - index // 2]
            assert response.status_code == 200, response.text
            body = response.text
            assert str(side.org_id) in body or side.slug in body or "items" in body
            assert str(other.org_id) not in body, f"{side.name} got {other.name}'s data"
            assert other.slug not in body
        context_a, _, context_b, _ = (r.json() for r in responses)
        assert context_a["organization"]["id"] == str(iso.a.org_id)
        assert context_b["organization"]["id"] == str(iso.b.org_id)
