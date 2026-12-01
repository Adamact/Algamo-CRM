"""Per-organization custom fields and field templates (#47)."""

import json
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any

import httpx
import pytest

from crm.core.db import Database
from crm.kunder.field_templates import (
    SystemContext,
    apply_field_template,
    unregister_field_template,
)
from crm.kunder.templates import seed_kunder_defaults
from crm.tenant.tx import system_tx
from fixtures import field_template_example
from integration.conftest import AppConnection, HarnessDatabase
from integration.isolation.allowlist import ALLOWLIST
from integration.isolation.schema_checks import table_violations
from integration.tenancy import in_context
from integration.test_members import Org, as_user, make_org

pytestmark = pytest.mark.integration


@dataclass(frozen=True)
class World:
    a: Org
    b: Org
    db: Database


@pytest.fixture
async def world(owner_conn: AppConnection, test_database: HarnessDatabase) -> AsyncIterator[World]:
    a = await make_org(owner_conn, "Fält A AB")
    b = await make_org(owner_conn, "Fält B AB")
    db = Database(test_database.app_url, max_size=2)
    await db.open()
    try:
        for org in (a, b):
            async with system_tx(db, org.id) as conn:
                await seed_kunder_defaults(conn, org.id, "sales_b2b")
        yield World(a, b, db)
    finally:
        await db.close()


def url(org: Org, path: str) -> str:
    return f"/api/o/{org.slug}/{path}"


async def ok(response: httpx.Response) -> Any:
    assert response.status_code in (200, 201, 204), response.text
    return response.json() if response.status_code != 204 else None


async def define(client: httpx.AsyncClient, org: Org, **body: Any) -> dict[str, Any]:
    payload = {"object_type": "company", **body}
    return (await ok(await client.post(url(org, "custom-fields"), json=payload)))["field"]


async def company(client: httpx.AsyncClient, org: Org, name: str, **extra: Any) -> dict[str, Any]:
    response = await client.post(url(org, "companies"), json={"name": name, **extra})
    if response.status_code == 409 and response.json()["error"]["code"] == "duplicate_candidates":
        seen = [c["id"] for c in response.json()["error"]["candidates"]]
        response = await client.post(
            url(org, "companies"),
            json={"name": name, **extra, "acknowledged_duplicate_ids": seen},
        )
    return (await ok(response))["company"]


async def edit(
    client: httpx.AsyncClient, org: Org, record: dict[str, Any], field: str, value: Any
) -> httpx.Response:
    return await client.patch(
        url(org, f"companies/{record['id']}"),
        json={"changes": [{"field": field, "expected": record.get(field), "value": value}]},
    )


async def listed(client: httpx.AsyncClient, org: Org, **params: Any) -> list[dict[str, Any]]:
    response = await client.get(url(org, "records/company"), params=params)
    return (await ok(response))["rows"]


async def test_table_passes_the_isolation_schema_checks(owner_conn: AppConnection) -> None:
    found = await table_violations(owner_conn, "public", "custom_field_definitions")
    assert [v for v in found if (v.table, v.check) not in ALLOWLIST] == []


async def test_a_boolean_field_is_editable_filterable_and_historized(
    client: httpx.AsyncClient, owner_conn: AppConnection, app_conn: AppConnection, world: World
) -> None:
    org = world.a
    await as_user(app_conn, client, org.admin)
    field = await define(client, org, label="Alumn i företaget", type="boolean")
    assert field["key"] == "alumn_i_foretaget" and field["field_name"] == "cf_alumn_i_foretaget"

    meta = await ok(await client.get(url(org, "meta/company")))
    spec = next(f for f in meta["fields"] if f["name"] == "cf_alumn_i_foretaget")
    assert spec["label"] == "Alumn i företaget" and spec["editable"] and spec["filterable"]
    assert spec["group_key"] == "recordPage.customFields" and spec["filter_kind"] == "boolean"

    await as_user(app_conn, client, org.member)
    alumni = await company(client, org, "Exempel Alumn AB")
    other = await company(client, org, "Annat Exempel AB")
    saved = (await ok(await edit(client, org, alumni, "cf_alumn_i_foretaget", True)))["company"]
    assert saved["cf_alumn_i_foretaget"] is True

    rows = await listed(
        client,
        org,
        filters=json.dumps([{"field": "cf_alumn_i_foretaget", "op": "true"}]),
    )
    assert [r["id"] for r in rows] == [alumni["id"]]
    assert other["id"] not in [r["id"] for r in rows]

    async with in_context(owner_conn, org_id=org.id):
        cur = await owner_conn.execute(
            "select field, old_value, new_value from record_events where entity_id = %s"
            " and action = 'updated'",
            (alumni["id"],),
        )
        changes = [(r["field"], r["old_value"], r["new_value"]) for r in await cur.fetchall()]
    assert changes == [("custom_fields.alumn_i_foretaget", None, True)]

    entities = (await ok(await client.get(url(org, "meta/entities"))))["entities"]
    company_meta = next(e for e in entities if e["entity_type"] == "company")
    assert company_meta["fields"]["custom_fields"]["custom"]["alumn_i_foretaget"] == {
        "label": "Alumn i företaget",
        "type": "boolean",
    }


async def test_rules_deactivation_limit_type_and_numbers(
    client: httpx.AsyncClient, app_conn: AppConnection, world: World
) -> None:
    org = world.a
    await as_user(app_conn, client, org.admin)
    years = await define(client, org, label="Sponsorår", type="number")
    note = await define(client, org, label="Kommentar", type="text")

    first = await company(client, org, "Nio AB")
    second = await company(client, org, "Tio AB")
    await ok(await edit(client, org, first, "cf_sponsorar", 9))
    await ok(await edit(client, org, second, "cf_sponsorar", 10))
    ordered = await listed(client, org, sort="cf_sponsorar:desc")
    assert [r["name"] for r in ordered[:2]] == ["Tio AB", "Nio AB"]

    # Two members editing different custom fields of one record: both stay.
    stale = {**first, "cf_kommentar": None}
    await ok(await edit(client, org, stale, "cf_kommentar", "Ringde"))
    current = (await ok(await client.get(url(org, f"companies/{first['id']}"))))["company"]
    assert current["cf_sponsorar"] == 9 and current["cf_kommentar"] == "Ringde"
    # The same field with a stale value is a conflict.
    conflict = await edit(client, org, {**first, "cf_kommentar": "Annat"}, "cf_kommentar", "X")
    assert conflict.status_code == 409

    # Deactivating hides the field; its values stay through other edits.
    await ok(
        await client.patch(url(org, f"custom-fields/{years['id']}"), json={"is_active": False})
    )
    hidden = (await ok(await client.get(url(org, f"companies/{first['id']}"))))["company"]
    assert "cf_sponsorar" not in hidden and hidden["custom_fields"]["sponsorar"] == 9
    assert (await edit(client, org, first, "cf_sponsorar", 3)).status_code == 422
    await ok(
        await edit(client, org, {**first, "cf_kommentar": "Ringde"}, "cf_kommentar", "Mejlade")
    )
    await ok(await client.patch(url(org, f"custom-fields/{years['id']}"), json={"is_active": True}))
    back = (await ok(await client.get(url(org, f"companies/{first['id']}"))))["company"]
    assert back["cf_sponsorar"] == 9 and back["cf_kommentar"] == "Mejlade"

    # The type never changes; a rename keeps the key.
    changed = await client.patch(url(org, f"custom-fields/{note['id']}"), json={"type": "number"})
    assert changed.status_code == 422
    renamed = await ok(
        await client.patch(url(org, f"custom-fields/{note['id']}"), json={"label": "Anteckning"})
    )
    assert renamed["field"]["key"] == "kommentar"

    # At most 30 active fields per object.
    for n in range(28):
        await define(client, org, label=f"Fält {n}", type="text")
    too_many = await client.post(
        url(org, "custom-fields"),
        json={"object_type": "company", "label": "En till", "type": "text"},
    )
    assert (
        too_many.status_code == 409 and too_many.json()["error"]["code"] == "too_many_custom_fields"
    )

    # Medlem cannot change definitions.
    await as_user(app_conn, client, org.member)
    assert (
        await client.post(
            url(org, "custom-fields"), json={"object_type": "deal", "label": "X", "type": "text"}
        )
    ).status_code == 403


async def test_required_select_and_visible_when(
    client: httpx.AsyncClient, app_conn: AppConnection, world: World
) -> None:
    org = world.a
    await as_user(app_conn, client, org.admin)
    await define(
        client, org, object_type="deal", label="Nivå", type="select", is_required=True,
        options=["Bas", "Plus"],
    )  # fmt: skip
    bad_rule = await client.post(
        url(org, "custom-fields"),
        json={"object_type": "deal", "label": "Plusdetalj", "type": "text",
              "visible_when": {"field_key": "finns_inte", "equals": "x"}},
    )  # fmt: skip
    assert bad_rule.status_code == 422
    rule = await define(
        client, org, object_type="deal", label="Plusdetalj", type="text",
        visible_when={"field_key": "cf_niva", "equals": "plus"},
    )  # fmt: skip
    assert rule["visible_when"] == {"field_key": "cf_niva", "equals": "plus"}

    missing = await client.post(url(org, "deals"), json={"name": "Utan nivå"})
    assert missing.status_code == 422 and missing.json()["error"]["reason"] == "required"
    unknown = await client.post(
        url(org, "deals"), json={"name": "Fel", "custom_fields": {"niva": "guld"}}
    )
    assert unknown.status_code == 422
    deal = (
        await ok(
            await client.post(
                url(org, "deals"), json={"name": "Med nivå", "custom_fields": {"niva": "plus"}}
            )
        )
    )["deal"]
    assert deal["cf_niva"] == "plus"


async def test_other_organizations_fields_never_apply(
    client: httpx.AsyncClient, app_conn: AppConnection, world: World
) -> None:
    await as_user(app_conn, client, world.a.admin)
    await define(client, world.a, label="Alumn i företaget", type="boolean")

    await as_user(app_conn, client, world.b.admin)
    meta = await ok(await client.get(url(world.b, "meta/company")))
    assert not [f for f in meta["fields"] if f["name"].startswith("cf_")]
    theirs = await company(client, world.b, "B Företag AB")
    refused = await edit(client, world.b, theirs, "cf_alumn_i_foretaget", True)
    assert refused.status_code == 422
    assert (await ok(await client.get(url(world.b, "custom-fields"))))["fields"] == []
    bad_filter = await client.get(
        url(world.b, "records/company"),
        params={"filters": json.dumps([{"field": "cf_alumn_i_foretaget", "op": "true"}])},
    )
    assert bad_filter.status_code == 400


async def test_field_template_is_idempotent_and_org_scoped(
    client: httpx.AsyncClient, app_conn: AppConnection, world: World
) -> None:
    field_template_example.register()
    try:
        for _ in range(2):
            async with system_tx(world.db, world.a.id) as conn:
                result = await apply_field_template(
                    conn,
                    SystemContext.for_org(world.a.id),  # type: ignore[arg-type]
                    "example",
                )
        assert result == {"created": 0, "existing": 3}
    finally:
        unregister_field_template("example")
    await as_user(app_conn, client, world.a.admin)
    fields = (await ok(await client.get(url(world.a, "custom-fields"))))["fields"]
    assert sorted(f["key"] for f in fields) == ["alumn_i_foretaget", "niva", "sponsorar"]
    assert {f["source_template"] for f in fields} == {"example"}
    options = await ok(
        await client.get(url(world.a, "field-options"), params={"object_type": "company"})
    )
    assert [o["label"] for o in options["fields"]["custom.niva"]] == ["Bas", "Plus"]

    await as_user(app_conn, client, world.b.admin)
    assert (await ok(await client.get(url(world.b, "custom-fields"))))["fields"] == []
