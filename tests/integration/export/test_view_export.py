"""Exporting a list view (#64): exactly the table's rows, order and columns, in every
format, org-scoped, audited and never cached. All data is fictional (R2)."""

import csv
import io
import json
import zipfile
from typing import Any
from xml.etree import ElementTree as ET

import httpx
import pytest

from crm.export import view_export
from integration.conftest import AppConnection
from integration.export.conftest import World, audit_rows, company
from integration.test_members import Org, as_user

pytestmark = pytest.mark.integration

NS = {"x": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
COLUMNS = [
    {"name": "name", "header": "Namn"},
    {"name": "city", "header": "Ort"},
    {"name": "status", "header": "Status"},
]
VIEW = {
    "filters": [{"field": "status", "op": "any_of", "value": ["lead", "customer"]}],
    "sort": "city:desc,name:asc",
}


def body(**overrides: Any) -> dict[str, Any]:
    return {
        "entity_type": "company",
        "format": "csv_utf8",
        "columns": COLUMNS,
        "options": {"status": {"lead": "Lead", "customer": "Kund"}},
        "title": "Företag",
        "view_name": "Mina kunder",
        **VIEW,
        **overrides,
    }


async def export(client: httpx.AsyncClient, org: Org, **overrides: Any) -> httpx.Response:
    return await client.post(f"/api/o/{org.slug}/export/view", json=body(**overrides))


def csv_rows(response: httpx.Response) -> list[list[str]]:
    assert response.status_code == 200, response.text
    text = response.content.decode("utf-8")
    delimiter = ";" if text.startswith("﻿") else ","
    return list(csv.reader(io.StringIO(text.lstrip("﻿")), delimiter=delimiter))


async def seed(owner: AppConnection, org: Org) -> None:
    await company(owner, org, "Älvdalens Trä AB", city="Älvdalen", status="customer")
    await company(owner, org, "Bergs Bygg AB", city="Umeå")
    await company(owner, org, "Cederträ AB", city="Umeå")
    await company(owner, org, "Duvans Café", city="Örebro", status="churned")
    await company(owner, org, '=HYPERLINK("http://x.invalid")', city="Göteborg")


async def test_exports_exactly_the_tables_rows_order_and_columns(
    client: httpx.AsyncClient, owner_conn: AppConnection, app_conn: AppConnection, world: World
) -> None:
    await seed(owner_conn, world.a)
    await as_user(app_conn, client, world.a.member)
    table = await client.get(
        f"/api/o/{world.a.slug}/records/company",
        params={"filters": json.dumps(VIEW["filters"]), "sort": VIEW["sort"], "limit": 200},
    )
    assert table.status_code == 200, table.text
    expected = [[r["name"], r["city"] or "", r["status"]] for r in table.json()["rows"]]

    response = await export(client, world.a)
    rows = csv_rows(response)
    assert rows[0] == ["Namn", "Ort", "Status"]
    labels = {"lead": "Lead", "customer": "Kund"}
    assert [[r[0].removeprefix("'"), r[1], r[2]] for r in rows[1:]] == [
        [name, city, labels[status]] for name, city, status in expected
    ]
    assert len(rows) - 1 == 4  # "Duvans Café" (churned) is filtered out
    assert ['\'=HYPERLINK("http://x.invalid")', "Göteborg", "Lead"] in rows
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["x-accel-buffering"] == "no"
    assert response.headers["x-crm-export-rows"] == "4"
    assert 'filename="foretag_mina-kunder_' in response.headers["content-disposition"]

    # Unsaved changes count: another sort and a search the saved view does not have.
    searched = csv_rows(await export(client, world.a, search="trä", sort="name:desc"))
    assert [r[0] for r in searched[1:]] == ["Älvdalens Trä AB", "Cederträ AB"]

    [audit] = [
        a
        for a in await audit_rows(owner_conn, world.a, "records.exported")
        if a["metadata"]["row_count"] == 4
    ]
    assert audit["metadata"] == {
        "row_count": 4,
        "format": "csv_utf8",
        "entity_type": "company",
        "selected_only": False,
    }


async def test_selected_rows_hidden_columns_and_excel_csv(
    client: httpx.AsyncClient, owner_conn: AppConnection, app_conn: AppConnection, world: World
) -> None:
    first = await company(owner_conn, world.a, "Ängsbacka AB", city="Mora", phone="+46701740605")
    await company(owner_conn, world.a, "Övriga AB", city="Mora")
    await as_user(app_conn, client, world.a.member)

    rows = csv_rows(
        await export(
            client,
            world.a,
            format="csv_excel",
            ids=[str(first)],
            columns=[*COLUMNS, {"name": "phone", "header": "Telefon"}],
        )
    )
    assert rows == [
        ["Namn", "Ort", "Status", "Telefon"],
        ["Ängsbacka AB", "Mora", "Lead", "070-174 06 05"],
    ]


async def test_xlsx_keeps_formulas_inert_without_a_prefix(
    client: httpx.AsyncClient, owner_conn: AppConnection, app_conn: AppConnection, world: World
) -> None:
    await company(owner_conn, world.a, '=HYPERLINK("http://x.invalid")', city="Lund")
    await as_user(app_conn, client, world.a.member)

    response = await export(client, world.a, format="xlsx", filters=[], view_name=None)
    assert response.status_code == 200, response.text
    assert response.headers["content-type"].startswith(
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )
    assert response.headers["content-disposition"].endswith('.xlsx"')
    sheet = zipfile.ZipFile(io.BytesIO(response.content)).read("xl/worksheets/sheet1.xml")
    root = ET.fromstring(sheet)  # noqa: S314 - the API's own output
    texts = [t.text for t in root.iter(f"{{{NS['x']}}}t")]
    assert '=HYPERLINK("http://x.invalid")' in texts
    assert '\'=HYPERLINK("http://x.invalid")' not in texts
    assert root.find(".//x:f", NS) is None


async def test_another_orgs_ids_never_match(
    client: httpx.AsyncClient, owner_conn: AppConnection, app_conn: AppConnection, world: World
) -> None:
    await company(owner_conn, world.a, "Egen AB")
    theirs = await company(owner_conn, world.b, "Främmande AB")
    await as_user(app_conn, client, world.a.admin)

    by_id = csv_rows(await export(client, world.a, ids=[str(theirs)], filters=[]))
    assert by_id == [["Namn", "Ort", "Status"]]
    by_name = csv_rows(await export(client, world.a, filters=[], search="Främmande"))
    assert by_name == [["Namn", "Ort", "Status"]]
    everything = csv_rows(await export(client, world.a, filters=[]))
    assert [r[0] for r in everything[1:]] == ["Egen AB"]


async def test_read_only_members_may_not_export(
    client: httpx.AsyncClient, app_conn: AppConnection, world: World
) -> None:
    await as_user(app_conn, client, world.a.reader)
    response = await export(client, world.a)
    assert response.status_code == 403


async def test_unknown_columns_and_too_many_rows_are_refused(
    client: httpx.AsyncClient,
    owner_conn: AppConnection,
    app_conn: AppConnection,
    world: World,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for name in ("Ett AB", "Två AB", "Tre AB"):
        await company(owner_conn, world.a, name)
    await as_user(app_conn, client, world.a.member)

    unknown = await export(client, world.a, columns=[{"name": "password_hash", "header": "x"}])
    assert unknown.status_code == 422
    assert unknown.json()["error"]["code"] == "invalid_export_column"

    monkeypatch.setattr(view_export, "MAX_ROWS", 2)
    too_many = await export(client, world.a, filters=[])
    assert too_many.status_code == 422
    assert too_many.json()["error"]["code"] == "export_too_many_rows"
