"""Saved column mappings (#66): save, suggest, rename, delete and restore, with history,
audit, permissions and organization isolation."""

from typing import Any

import httpx
import pytest

from integration.conftest import AppConnection
from integration.tenancy import in_context
from integration.test_members import Org, as_user, make_org

pytestmark = pytest.mark.integration

HEADERS = ["Förnamn", "Efternamn", "E-post", "Telefon", "Företag"]


def base(org: Org) -> str:
    return f"/api/o/{org.slug}/import-mappings"


def mapping(headers: list[str]) -> dict[str, Any]:
    return {
        "version": 1,
        "columns": [{"header": header, "target": {"kind": "ignore"}} for header in headers],
        "values": {},
        "owners": {},
    }


async def create(
    client: httpx.AsyncClient, org: Org, name: str, headers: list[str] = HEADERS
) -> dict[str, Any]:
    response = await client.post(
        base(org),
        json={"name": name, "shape": "contacts", "headers": headers, "mapping": mapping(headers)},
    )
    assert response.status_code == 201, response.text
    return response.json()["template"]


async def suggest(
    client: httpx.AsyncClient, org: Org, headers: list[str], shape: str = "contacts"
) -> dict[str, Any] | None:
    response = await client.get(
        f"{base(org)}/suggest", params=[("shape", shape), *(("headers", h) for h in headers)]
    )
    assert response.status_code == 200, response.text
    return response.json()["template"]


async def fetch(owner: AppConnection, org: Org, query: str, *params: Any) -> list[dict[str, Any]]:
    async with in_context(owner, org_id=org.id):
        cur = await owner.execute(query, params)
        return [dict(row) for row in await cur.fetchall()]


async def test_saved_mapping_is_suggested_for_the_same_or_a_similar_file(
    client: httpx.AsyncClient, app_conn: AppConnection, owner_conn: AppConnection
) -> None:
    org = await make_org(owner_conn, "Mässa AB")
    await as_user(app_conn, client, org.member)
    saved = await create(client, org, "Mässlista")
    assert saved["mapping"]["columns"][0] == {"header": "Förnamn", "target": {"kind": "ignore"}}

    # The same headers in another order and spelling: the fingerprint matches.
    exact = await suggest(client, org, ["FORNAMN", "telefon", "Efternamn", "E-post", "Företag"])
    assert exact is not None
    assert (exact["id"], exact["exact"], exact["coverage"]) == (saved["id"], True, 1.0)
    assert exact["mapping"] == saved["mapping"]

    # One column renamed, one added: 4 of the template's 5 headers present (80 %).
    similar = await suggest(
        client, org, ["Förnamn", "Efternamn", "E-postadress", "Telefon", "Företag", "Ny"]
    )
    assert similar is not None
    assert (similar["id"], similar["exact"], similar["coverage"]) == (saved["id"], False, 0.8)

    # Under 80 %, or another kind of file: nothing.
    assert await suggest(client, org, ["Förnamn", "Efternamn", "Mobil"]) is None
    assert await suggest(client, org, HEADERS, shape="companies") is None

    listed = (await client.get(base(org))).json()["templates"]
    assert [(t["name"], t["shape"], t["headers"]) for t in listed] == [
        ("Mässlista", "contacts", HEADERS)
    ]
    assert "mapping" not in listed[0]


async def test_rename_delete_restore_write_history_and_audit(
    client: httpx.AsyncClient, app_conn: AppConnection, owner_conn: AppConnection
) -> None:
    org = await make_org(owner_conn, "Sponsor AB")
    await as_user(app_conn, client, org.admin)
    saved = await create(client, org, "Mässlista")
    url = f"{base(org)}/{saved['id']}"

    # The name is unique among live templates, whatever the case.
    response = await client.post(
        base(org),
        json={
            "name": "mässlista",
            "shape": "contacts",
            "headers": HEADERS,
            "mapping": mapping(HEADERS),
        },
    )
    assert response.status_code == 409, response.text
    assert response.json()["error"]["code"] == "mapping_name_taken"

    response = await client.patch(url, json={"name": "Sponsorlista"})
    assert response.status_code == 200, response.text
    assert response.json()["template"]["name"] == "Sponsorlista"

    assert (await client.delete(url)).status_code == 204
    assert (await client.get(base(org))).json()["templates"] == []
    assert await suggest(client, org, HEADERS) is None
    deleted = (await client.get(base(org), params={"include_deleted": "true"})).json()
    assert [(t["name"], t["deleted_at"] is not None) for t in deleted["templates"]] == [
        ("Sponsorlista", True)
    ]
    assert (await client.get(url)).status_code == 404

    response = await client.post(f"{url}/restore")
    assert response.status_code == 200, response.text
    assert (await suggest(client, org, HEADERS)) is not None

    events = await fetch(
        owner_conn,
        org,
        "select action, field, old_value, new_value, actor_user_id from record_events"
        " where organization_id = %s and entity_type = 'import_mapping' and entity_id = %s"
        " order by occurred_at, id",
        org.id,
        saved["id"],
    )
    assert [(e["action"], e["field"]) for e in events if e["action"] != "created"] == [
        ("updated", "name"),
        ("deleted", None),
        ("restored", None),
    ]
    renamed = next(e for e in events if e["field"] == "name" and e["action"] == "updated")
    assert (renamed["old_value"], renamed["new_value"]) == ("Mässlista", "Sponsorlista")
    assert {e["actor_user_id"] for e in events} == {org.admin}
    # The mapping and headers (values from the user's file) stay out of history.
    assert not [e for e in events if e["field"] in ("mapping", "headers")]

    audit = await fetch(
        owner_conn,
        org,
        "select action, actor_user_id, metadata from audit_log where organization_id = %s"
        " and action like 'import_mapping.%%' order by occurred_at, id",
        org.id,
    )
    assert [(a["action"], a["actor_user_id"]) for a in audit] == [
        ("import_mapping.created", org.admin),
        ("import_mapping.renamed", org.admin),
        ("import_mapping.deleted", org.admin),
        ("import_mapping.restored", org.admin),
    ]
    assert audit[1]["metadata"]["old"] == "Mässlista"
    assert audit[1]["metadata"]["new"] == "Sponsorlista"

    history = await client.get(f"{url}/history")
    assert history.status_code == 200, history.text


async def test_restore_refuses_a_name_now_in_use(
    client: httpx.AsyncClient, app_conn: AppConnection, owner_conn: AppConnection
) -> None:
    org = await make_org(owner_conn, "Namn AB")
    await as_user(app_conn, client, org.member)
    first = await create(client, org, "Mässlista")
    assert (await client.delete(f"{base(org)}/{first['id']}")).status_code == 204
    await create(client, org, "Mässlista")
    response = await client.post(f"{base(org)}/{first['id']}/restore")
    assert response.status_code == 409, response.text
    assert response.json()["error"]["code"] == "restore_conflict"


async def test_a_mapping_must_match_its_headers(
    client: httpx.AsyncClient, app_conn: AppConnection, owner_conn: AppConnection
) -> None:
    org = await make_org(owner_conn, "Fel AB")
    await as_user(app_conn, client, org.member)
    for body in (
        {"name": "A", "shape": "contacts", "headers": HEADERS, "mapping": mapping(HEADERS[:2])},
        {"name": "A", "shape": "contacts", "headers": HEADERS, "mapping": {"version": 2}},
        {"name": " ", "shape": "contacts", "headers": HEADERS, "mapping": mapping(HEADERS)},
    ):
        response = await client.post(base(org), json=body)
        assert response.status_code == 422, response.text


async def test_readers_may_not_manage_templates(
    client: httpx.AsyncClient, app_conn: AppConnection, owner_conn: AppConnection
) -> None:
    org = await make_org(owner_conn, "Läsare AB")
    await as_user(app_conn, client, org.member)
    saved = await create(client, org, "Mässlista")
    url = f"{base(org)}/{saved['id']}"

    await as_user(app_conn, client, org.reader)
    body = {"name": "B", "shape": "contacts", "headers": HEADERS, "mapping": mapping(HEADERS)}
    assert (await client.post(base(org), json=body)).status_code == 403
    assert (await client.patch(url, json={"name": "Ny"})).status_code == 403
    assert (await client.delete(url)).status_code == 403
    assert (await client.get(base(org))).status_code == 403


async def test_another_organizations_templates_are_not_found(
    client: httpx.AsyncClient, app_conn: AppConnection, owner_conn: AppConnection
) -> None:
    a = await make_org(owner_conn, "Org A")
    b = await make_org(owner_conn, "Org B")
    await as_user(app_conn, client, a.member)
    saved = await create(client, a, "Mässlista")

    await as_user(app_conn, client, b.admin)
    other = f"{base(b)}/{saved['id']}"
    assert (await client.get(other)).status_code == 404
    assert (await client.patch(other, json={"name": "Stulen"})).status_code == 404
    assert (await client.delete(other)).status_code == 404
    assert (await client.post(f"{other}/restore")).status_code == 404
    assert (await client.get(f"{other}/history")).status_code == 404
    assert (await client.get(base(b), params={"include_deleted": "true"})).json() == {
        "templates": []
    }
    assert await suggest(client, b, HEADERS) is None

    # And A's template is unchanged.
    await as_user(app_conn, client, a.member)
    assert (await client.get(f"{base(a)}/{saved['id']}")).json()["template"]["name"] == (
        "Mässlista"
    )
