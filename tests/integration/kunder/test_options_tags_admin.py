"""Select options and tags in Inställningar → Fält och taggar (#46)."""

import uuid
from typing import Any

import httpx
import pytest

from integration.conftest import AppConnection
from integration.kunder.test_deals import World
from integration.kunder.test_pipelines_admin import history, world  # noqa: F401 - fixture
from integration.tenancy import in_context
from integration.test_members import Org, as_user

pytestmark = pytest.mark.integration


async def option_settings(
    client: httpx.AsyncClient, org: Org, object_type: str = "company"
) -> dict[str, list[dict[str, Any]]]:
    response = await client.get(
        f"/api/o/{org.slug}/field-options/settings", params={"object_type": object_type}
    )
    assert response.status_code == 200, response.text
    return {f["field_key"]: f["options"] for f in response.json()["fields"]}


def by_value(options: list[dict[str, Any]], value: str) -> dict[str, Any]:
    return next(o for o in options if o["value"] == value)


async def company(client: httpx.AsyncClient, org: Org, **values: object) -> dict[str, Any]:
    response = await client.post(
        f"/api/o/{org.slug}/companies", json={"name": "Grossisten AB", **values}
    )
    assert response.status_code == 201, response.text
    return response.json()["company"]


async def test_option_fields_are_listed_with_usage(
    world: World,  # noqa: F811
    client: httpx.AsyncClient,
    app_conn: AppConnection,
) -> None:
    await as_user(app_conn, client, world.a.member)
    first = by_value((await option_settings(client, world.a))["status"], "lead")
    await company(client, world.a, status=first["value"])

    fields = await option_settings(client, world.a)
    people = await option_settings(client, world.a, "person")

    assert set(fields) == {"status", "industry", "lead_source"}
    assert set(people) == {"outreach_status"}
    assert by_value(fields["status"], "lead")["usage"] == 1


async def test_rename_add_reorder_and_default(
    world: World,  # noqa: F811
    client: httpx.AsyncClient,
    app_conn: AppConnection,
    owner_conn: AppConnection,
) -> None:
    await as_user(app_conn, client, world.a.admin)
    statuses = (await option_settings(client, world.a))["status"]
    prospect = statuses[0]
    created = await company(client, world.a, status=prospect["value"])

    response = await client.patch(
        f"/api/o/{world.a.slug}/field-options/{prospect['id']}",
        json={"label": "Het lead", "expected_updated_at": prospect["updated_at"]},
    )
    assert response.status_code == 200, response.text
    assert response.json()["option"]["value"] == prospect["value"]
    shown = (await client.get(f"/api/o/{world.a.slug}/companies/{created['id']}")).json()
    assert shown["company"]["status"] == prospect["value"]
    meta = (await client.get(f"/api/o/{world.a.slug}/field-options?object_type=company")).json()
    assert by_value(meta["fields"]["status"], prospect["value"])["label"] == "Het lead"
    events = await history(owner_conn, world.a, "field_option", prospect["id"])
    assert any(e["field"] == "label" and e["new_value"] == "Het lead" for e in events)

    response = await client.patch(
        f"/api/o/{world.a.slug}/field-options/{prospect['id']}", json={"value": "het_lead"}
    )
    assert response.json()["error"]["code"] == "immutable_field"

    response = await client.post(
        f"/api/o/{world.a.slug}/field-options",
        json={"object_type": "company", "field_key": "status", "label": "Tackat nej i år"},
    )
    assert response.status_code == 201, response.text
    new = response.json()["option"]
    assert new["value"] == "tackat_nej_i_ar" and new["is_active"]

    response = await client.patch(
        f"/api/o/{world.a.slug}/field-options/{new['id']}", json={"is_default": True}
    )
    assert response.status_code == 200
    statuses = (await option_settings(client, world.a))["status"]
    assert [o["value"] for o in statuses if o["is_default"]] == [new["value"]]

    order = [o["id"] for o in reversed(statuses)]
    response = await client.post(
        f"/api/o/{world.a.slug}/field-options/reorder",
        json={"object_type": "company", "field_key": "status", "option_ids": order},
    )
    assert response.status_code == 204
    assert [o["id"] for o in (await option_settings(client, world.a))["status"]] == order

    response = await client.post(
        f"/api/o/{world.a.slug}/field-options",
        json={"object_type": "company", "field_key": "name", "label": "X"},
    )
    assert response.status_code == 422


async def test_deactivate_rules(
    world: World,  # noqa: F811
    client: httpx.AsyncClient,
    app_conn: AppConnection,
) -> None:
    await as_user(app_conn, client, world.a.admin)
    outreach = (await option_settings(client, world.a, "person"))["outreach_status"]
    not_contacted = by_value(outreach, "not_contacted")
    url = f"/api/o/{world.a.slug}/field-options"

    response = await client.patch(f"{url}/{not_contacted['id']}", json={"is_active": False})
    assert response.status_code == 422 and response.json()["error"]["code"] == "option_system"

    statuses = (await option_settings(client, world.a))["status"]
    default = next(o for o in statuses if o["is_default"])
    other = next(o for o in statuses if not o["is_default"] and not o["is_system"])
    response = await client.patch(f"{url}/{default['id']}", json={"is_active": False})
    assert response.json()["error"]["code"] == "option_default_inactive"

    created = await company(client, world.a, status=other["value"])
    response = await client.patch(f"{url}/{other['id']}", json={"is_active": False})
    assert response.status_code == 200 and not response.json()["option"]["is_active"]
    # The record keeps the value; new values may not use it.
    shown = (await client.get(f"/api/o/{world.a.slug}/companies/{created['id']}")).json()
    assert shown["company"]["status"] == other["value"]
    response = await client.post(
        f"/api/o/{world.a.slug}/companies", json={"name": "Ny AB", "status": other["value"]}
    )
    assert response.status_code == 422
    response = await client.patch(f"{url}/{other['id']}", json={"is_default": True})
    assert response.json()["error"]["code"] == "option_default_inactive"


async def test_members_get_403_on_option_and_tag_mutations(
    world: World,  # noqa: F811
    client: httpx.AsyncClient,
    app_conn: AppConnection,
) -> None:
    await as_user(app_conn, client, world.a.admin)
    option = (await option_settings(client, world.a))["status"][0]
    tag = (await client.post(f"/api/o/{world.a.slug}/tags", json={"name": "Grossist"})).json()
    tag_id = tag["tag"]["id"]
    calls = [
        ("POST", "/field-options", {"object_type": "company", "field_key": "status", "label": "X"}),
        ("PATCH", f"/field-options/{option['id']}", {"label": "X"}),
        (
            "POST",
            "/field-options/reorder",
            {"object_type": "company", "field_key": "status", "option_ids": [option["id"]]},
        ),
        ("PATCH", f"/tags/{tag_id}", {"name": "X"}),
        ("DELETE", f"/tags/{tag_id}", None),
        ("POST", f"/tags/{tag_id}/merge", {"into_tag_id": tag_id}),
    ]
    for user in (world.a.member, world.a.reader):
        await as_user(app_conn, client, user)
        for method, path, body in calls:
            response = await client.request(method, f"/api/o/{world.a.slug}{path}", json=body)
            assert response.status_code == 403, (user, method, path, response.text)


async def tag(client: httpx.AsyncClient, org: Org, name: str) -> str:
    response = await client.post(f"/api/o/{org.slug}/tags", json={"name": name})
    assert response.status_code == 201, response.text
    return str(response.json()["tag"]["id"])


async def set_tags(client: httpx.AsyncClient, org: Org, company_id: str, *tags: str) -> None:
    for tag_id in tags:
        response = await client.post(
            f"/api/o/{org.slug}/companies/{company_id}/tags", json={"tag_id": tag_id}
        )
        assert response.status_code in (200, 201, 204), response.text


async def live_links(owner: AppConnection, org: Org, company_id: str) -> list[str]:
    async with in_context(owner, org_id=org.id):
        cur = await owner.execute(
            "select t.name from company_tags l join tags t on t.id = l.tag_id"
            " where l.organization_id = %s and l.company_id = %s and l.deleted_at is null"
            " order by t.name",
            (org.id, company_id),
        )
        return [row["name"] for row in await cur.fetchall()]


async def test_tag_names_are_unique_case_insensitively(
    world: World,  # noqa: F811
    client: httpx.AsyncClient,
    app_conn: AppConnection,
) -> None:
    await as_user(app_conn, client, world.a.admin)
    await tag(client, world.a, "Grossist")
    other = await tag(client, world.a, "Återförsäljare")

    response = await client.patch(f"/api/o/{world.a.slug}/tags/{other}", json={"name": "grossist"})

    assert response.status_code == 409 and response.json()["error"]["code"] == "tag_name_taken"
    response = await client.patch(
        f"/api/o/{world.a.slug}/tags/{other}", json={"name": "Partner", "color": "blue"}
    )
    assert response.status_code == 200
    assert response.json()["tag"] == {"id": other, "name": "Partner", "color": "blue"}


async def test_merge_moves_links_with_history_and_trashes_the_old_tag(
    world: World,  # noqa: F811
    client: httpx.AsyncClient,
    app_conn: AppConnection,
    owner_conn: AppConnection,
) -> None:
    await as_user(app_conn, client, world.a.admin)
    old = await tag(client, world.a, "grossister")
    keep = await tag(client, world.a, "Grossist")
    companies = [
        (await company(client, world.a, name=f"{uuid.uuid4().hex[:10]} AB"))["id"]
        for i in range(30)
    ]
    for i, company_id in enumerate(companies):
        await set_tags(client, world.a, company_id, *((old, keep) if i % 3 == 0 else (old,)))

    usage = {
        t["id"]: t["usage"]
        for t in (await client.get(f"/api/o/{world.a.slug}/tags?usage=true")).json()["tags"]
    }
    assert usage[old] == 30 and usage[keep] == 10

    response = await client.post(
        f"/api/o/{world.a.slug}/tags/{old}/merge", json={"into_tag_id": keep}
    )

    assert response.status_code == 200 and response.json() == {"moved": 30}
    for company_id in companies:
        assert await live_links(owner_conn, world.a, company_id) == ["Grossist"]
    events = await history(owner_conn, world.a, "tag", old)
    assert events[-1]["action"] == "deleted"
    trash = (await client.get(f"/api/o/{world.a.slug}/trash")).json()
    assert old in str(trash)
    names = [t["name"] for t in (await client.get(f"/api/o/{world.a.slug}/tags")).json()["tags"]]
    assert "grossister" not in names


async def test_deleted_tag_keeps_its_links_and_comes_back_on_restore(
    world: World,  # noqa: F811
    client: httpx.AsyncClient,
    app_conn: AppConnection,
    owner_conn: AppConnection,
) -> None:
    await as_user(app_conn, client, world.a.admin)
    tag_id = await tag(client, world.a, "Kund 2026")
    created = (await company(client, world.a))["id"]
    await set_tags(client, world.a, created, tag_id)

    assert (await client.delete(f"/api/o/{world.a.slug}/tags/{tag_id}")).status_code == 204
    shown = (await client.get(f"/api/o/{world.a.slug}/companies/{created}")).json()["company"]
    assert shown["tags"] == []

    response = await client.post(
        f"/api/o/{world.a.slug}/records/tag/restore", json={"ids": [tag_id]}
    )
    assert response.status_code == 200, response.text
    shown = (await client.get(f"/api/o/{world.a.slug}/companies/{created}")).json()["company"]
    assert [t["name"] for t in shown["tags"]] == ["Kund 2026"]
