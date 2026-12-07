"""Import mapping targets (#57): `GET /api/o/{slug}/imports/targets?shape=`."""

import uuid
from typing import Any

import httpx
import pytest

from integration.conftest import AppConnection
from integration.tenancy import in_context
from integration.test_members import Org, as_user, make_org

pytestmark = pytest.mark.integration


async def targets(client: httpx.AsyncClient, org: Org, shape: str) -> dict[str, Any]:
    response = await client.get(f"/api/o/{org.slug}/imports/targets", params={"shape": shape})
    assert response.status_code == 200, response.text
    return response.json()


def fields_of(body: dict[str, Any], entity: str) -> dict[str, dict[str, Any]]:
    found = next(item for item in body["entities"] if item["entity"] == entity)
    return {field["field"]: field for field in found["fields"]}


async def seed(owner_conn: AppConnection, org: Org, tag: str) -> None:
    """A Källa option, a pipeline stage and a deactivated member, all named after `tag`."""
    async with in_context(owner_conn, org_id=org.id):
        await owner_conn.execute(
            "insert into field_options (organization_id, object_type, field_key, value, label,"
            " position) values (%s, 'company', 'lead_source', %s, %s, 0)",
            (org.id, f"kalla_{tag.lower()}", f"Källa {tag}"),
        )
        await owner_conn.execute(
            "insert into field_options (organization_id, object_type, field_key, value, label,"
            " position, is_active) values (%s, 'company', 'lead_source', %s, %s, 1, false)",
            (org.id, f"gammal_{tag.lower()}", f"Gammal {tag}"),
        )
        cur = await owner_conn.execute(
            "insert into pipelines (organization_id, name, kind, currency, position)"
            " values (%s, %s, 'sales', 'SEK', 0) returning id",
            (org.id, f"Pipeline {tag}"),
        )
        pipeline = (await cur.fetchone())["id"]  # type: ignore[index]
        await owner_conn.execute(
            "insert into pipeline_stages (organization_id, pipeline_id, key, name, category,"
            " position) values (%s, %s, 'offert', %s, 'open', 0)",
            (org.id, pipeline, f"Offert skickad {tag}"),
        )
        await owner_conn.execute(
            "update memberships set status = 'deactivated' where organization_id = %s"
            " and user_id = %s",
            (org.id, org.reader),
        )


async def custom_field(
    client: httpx.AsyncClient, org: Org, object_type: str, label: str, **extra: Any
) -> None:
    response = await client.post(
        f"/api/o/{org.slug}/custom-fields",
        json={"object_type": object_type, "label": label, **extra},
    )
    assert response.status_code == 201, response.text


async def test_targets_per_shape(
    owner_conn: AppConnection, app_conn: AppConnection, client: httpx.AsyncClient
) -> None:
    org = await make_org(owner_conn, "Mål AB")
    await as_user(app_conn, client, org.member)

    contacts = await targets(client, org, "contacts")
    assert [item["entity"] for item in contacts["entities"]] == ["contact"]
    assert "company_name" in fields_of(contacts, "contact")

    wide = await targets(client, org, "deals_with_company_contact")
    assert [item["entity"] for item in wide["entities"]] == ["deal", "company", "contact"]
    # In the wider shapes the company is its own entity, not a contact field.
    assert "company_name" not in fields_of(wide, "contact")
    deal = fields_of(wide, "deal")
    assert {"name", "stage_id", "amount", "expected_close_date", "owner"} <= set(deal)
    assert deal["stage_id"]["type"] == "select"
    company = fields_of(wide, "company")
    assert company["org_number"]["type"] == "org_number"
    assert company["name"] == {"field": "name", "type": "text", "custom": False}

    response = await client.get(f"/api/o/{org.slug}/imports/targets", params={"shape": "x"})
    assert response.status_code == 422


async def test_only_the_callers_organization(
    owner_conn: AppConnection, app_conn: AppConnection, client: httpx.AsyncClient
) -> None:
    a = await make_org(owner_conn, "Org A")
    b = await make_org(owner_conn, "Org B")
    await seed(owner_conn, a, "A")
    await seed(owner_conn, b, "B")
    for org, tag in ((a, "A"), (b, "B")):
        await as_user(app_conn, client, org.admin)
        await custom_field(
            client, org, "company", f"Nivå {tag}", type="select", options=[f"Guld {tag}"]
        )
        await custom_field(client, org, "person", f"Alumn {tag}", type="boolean")

    await as_user(app_conn, client, a.member)
    body = await targets(client, a, "deals_with_company_contact")
    text = str(body)
    for leaked in ("Källa B", "Offert skickad B", "Nivå B", "Guld B", "Alumn B", "Pipeline B"):
        assert leaked not in text

    company = fields_of(body, "company")
    assert company["lead_source"]["options"] == [{"value": "kalla_a", "label": "Källa A"}]
    level = next(field for field in company.values() if field.get("label") == "Nivå A")
    assert level["custom"] is True
    assert level["field"].startswith("cf_")
    assert [option["label"] for option in level["options"]] == ["Guld A"]
    alumn = [field for field in fields_of(body, "contact").values() if field.get("label")]
    assert [(field["label"], field["custom"]) for field in alumn] == [("Alumn A", True)]
    stages = fields_of(body, "deal")["stage_id"]["options"]
    assert [(stage["label"], stage["group"]) for stage in stages] == [
        ("Offert skickad A", "Pipeline A")
    ]

    members = {uuid.UUID(member["user_id"]) for member in body["members"]}
    assert members == {a.owner, a.admin, a.member}  # the deactivated reader is left out
    assert not members & {b.owner, b.admin, b.member, b.reader}


async def test_needs_the_import_permission(
    owner_conn: AppConnection, app_conn: AppConnection, client: httpx.AsyncClient
) -> None:
    org = await make_org(owner_conn, "Läsare AB")
    await as_user(app_conn, client, org.reader)
    response = await client.get(f"/api/o/{org.slug}/imports/targets", params={"shape": "companies"})
    assert response.status_code == 403
