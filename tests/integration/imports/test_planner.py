"""The import planner through the API (#59): "Analysera", the "Åtgärd" overrides and the
update diff. Planning writes staging columns only: never a business table, history or the
audit log."""

import csv
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi import FastAPI

from crm.core.db import Database
from crm.imports import planner
from crm.worker.queue import get_queue
from integration.conftest import AppConnection, HarnessDatabase
from integration.imports.test_staging_api import base, batch, rows, source, stage
from integration.kunder.test_deals import _seeded
from integration.tenancy import in_context
from integration.test_members import Org, as_user, make_org

pytestmark = pytest.mark.integration

# A free-mail address, built at run time (R2: no real address in the repository).
FREE_MAIL = "@" + "gmail.com"

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures" / "import"
CONTACTS_WITH_COMPANY = {
    "version": 1,
    "columns": {
        "c0": {"entity": "company", "field": "name"},
        "c1": {"entity": "company", "field": "org_number"},
        "c2": {"entity": "contact", "field": "first_name"},
        "c3": {"entity": "contact", "field": "last_name"},
        "c4": {"entity": "contact", "field": "email"},
        "c5": {"entity": "contact", "field": "phone"},
        "c6": {"entity": "contact", "field": "job_title"},
    },
}
CONTACTS = {
    "version": 1,
    "columns": {
        "c0": {"entity": "contact", "field": "first_name"},
        "c1": {"entity": "contact", "field": "last_name"},
        "c2": {"entity": "contact", "field": "email"},
        "c3": {"entity": "contact", "field": "company_name"},
    },
}
BUSINESS_TABLES = ("companies", "people", "person_emails", "deals", "record_events", "audit_log")


@pytest.fixture
async def db(test_database: HarnessDatabase) -> AsyncIterator[Database]:
    database = Database(test_database.app_url, max_size=2)
    await database.open()
    try:
        yield database
    finally:
        await database.close()


def cells(*values: str) -> dict[str, str]:
    return {f"c{i}": v for i, v in enumerate(values) if v}


async def snapshot(owner: AppConnection, org: Org) -> dict[str, Any]:
    """Every business row of the organization, as text: equal before and after a plan."""
    found: dict[str, Any] = {}
    async with in_context(owner, org_id=org.id):
        for table in BUSINESS_TABLES:
            cur = await owner.execute(
                f"select t::text as row from {table} t where organization_id = %s"  # noqa: S608
                # Every mutating request is logged as `http.request`: not an import action.
                + (" and action <> 'http.request'" if table == "audit_log" else "")
                + " order by 1",
                (org.id,),
            )
            found[table] = [row["row"] for row in await cur.fetchall()]
    return found


async def create(client: httpx.AsyncClient, org: Org, path: str, body: dict) -> str:
    response = await client.post(f"/api/o/{org.slug}/{path}", json=body)
    assert response.status_code == 201, response.text
    return str(next(iter(v for k, v in response.json().items() if isinstance(v, dict)))["id"])


async def existing_records(client: httpx.AsyncClient, org: Org) -> dict[str, str]:
    grossisten = await create(
        client,
        org,
        "companies",
        {
            "name": "Exempel Grossisten AB",
            "org_number": "432101-2348",
            "domain": "grossisten.example",
        },
    )
    asa = await create(
        client,
        org,
        "people",
        {
            "first_name": "Åsa",
            "last_name": "Öberg",
            "company_id": grossisten,
            "emails": [{"email": "asa.oberg@grossisten.example"}],
        },
    )
    per = await create(
        client,
        org,
        "people",
        {
            "first_name": "Per",
            "last_name": "Ström",
            "emails": [{"email": "per.strom@grossisten.example"}],
        },
    )
    response = await client.delete(f"/api/o/{org.slug}/people/{per}")
    assert response.status_code in (200, 204), response.text
    return {"grossisten": grossisten, "asa": asa, "per": per}


async def analyze(client: httpx.AsyncClient, org: Org, batch_id: str) -> dict[str, Any]:
    response = await client.post(f"{base(org)}/{batch_id}/analyze")
    assert response.status_code == 200, response.text
    return response.json()


def find(staged: list[dict], number: int, entity: str) -> dict[str, Any]:
    return next(
        r for r in staged if r["source_row_number"] == number and r["entity_type"] == entity
    )


def codes(row: dict[str, Any]) -> list[str]:
    return [issue["code"] for issue in row["issues"]]


async def staged_batch(
    client: httpx.AsyncClient,
    org: Org,
    table: list[dict[str, Any]],
    *,
    shape: str = "contacts_with_company",
    mapping: dict[str, Any] = CONTACTS_WITH_COMPANY,
) -> str:
    created = await batch(client, org)
    src = await source(client, org, created["id"], shape=shape, mapping=mapping)
    response = await stage(client, org, created["id"], src["id"], table)
    assert response.status_code == 200, response.text
    return str(created["id"])


async def test_analyze_matches_links_and_writes_no_business_rows(
    db: Database, client: httpx.AsyncClient, app_conn: AppConnection, owner_conn: AppConnection
) -> None:
    org = await _seeded(owner_conn, db, "Planering AB", "sales_b2b")
    await as_user(app_conn, client, org.member)
    records = await existing_records(client, org)
    batch_id = await staged_batch(
        client,
        org,
        [
            {
                "row": 2,
                "cells": cells(
                    "Exempel Grossisten Aktiebolag",
                    "4321012348",
                    "Åsa",
                    "Öberg",
                    "ASA.OBERG@grossisten.example",
                    "070-174 06 05",
                    "Inköpschef",
                ),
            },
            {"row": 3, "cells": cells("", "", "Per", "Ström", "per.strom@grossisten.example")},
            {"row": 4, "cells": cells("Okänt Bolag AB", "", "Lisa", "Holm", "lisa" + FREE_MAIL)},
        ],
    )
    before = await snapshot(owner_conn, org)

    result = await analyze(client, org, batch_id)

    assert await snapshot(owner_conn, org) == before
    assert result["queued"] is False
    assert result["plan"]["by_action"] == {"update": 2, "restore_and_update": 1, "create": 2}
    staged = await rows(client, org, batch_id)
    company = find(staged, 2, "company")
    assert (company["planned_action"], company["match_reason"]) == ("update", "org_number")
    assert company["match_record_id"] == records["grossisten"]
    assert company["match_record"] == {
        "id": records["grossisten"],
        "name": "Exempel Grossisten AB",
        "deleted": False,
    }
    asa = find(staged, 2, "contact")
    assert (asa["planned_action"], asa["match_record_id"]) == ("update", records["asa"])
    assert asa["values"]["company_group_key"] == company["group_key"]
    per = find(staged, 3, "contact")
    assert (per["planned_action"], per["match_record_id"]) == ("restore_and_update", records["per"])
    assert per["match_record"] == {"id": records["per"], "name": "Per Ström", "deleted": True}
    # By the email's domain, to the batch's row that updates Exempel Grossisten.
    assert per["values"]["company_group_key"] == company["group_key"]
    new = find(staged, 4, "contact")
    assert new["planned_action"] == "create"
    assert new["values"]["company_group_key"] == find(staged, 4, "company")["group_key"]

    updates = await rows(client, org, batch_id, action="update")
    assert sorted(r["planned_action"] for r in updates) == [
        "restore_and_update",
        "update",
        "update",
    ]
    detail = (await client.get(f"{base(org)}/{batch_id}")).json()["batch"]
    assert detail["status"] == "planned"
    assert detail["counts"]["plan"]["by_action"]["update"] == 2

    # Without "Återställ borttagna" a record in the Papperskorg is left alone.
    response = await client.patch(
        f"{base(org)}/{batch_id}", json={"options": {"restore_deleted": False}}
    )
    assert response.status_code == 200, response.text
    await analyze(client, org, batch_id)
    per = find(await rows(client, org, batch_id), 3, "contact")
    assert (per["planned_action"], per["match_reason"]) == ("skip", "deleted")
    assert await snapshot(owner_conn, org) == before


async def test_overrides_survive_analysis_and_the_diff_follows_the_policy(
    db: Database, client: httpx.AsyncClient, app_conn: AppConnection, owner_conn: AppConnection
) -> None:
    org = await _seeded(owner_conn, db, "Åtgärd AB", "sales_b2b")
    other = await _seeded(owner_conn, db, "Annan AB", "sales_b2b")
    await as_user(app_conn, client, other.member)
    foreign = await create(client, other, "people", {"first_name": "Främling"})
    await as_user(app_conn, client, org.member)
    records = await existing_records(client, org)
    batch_id = await staged_batch(
        client,
        org,
        [
            {
                "row": 2,
                "cells": cells(
                    "Exempel Grossisten AB",
                    "432101-2348",
                    "Åsa",
                    "Öberg",
                    "asa.oberg@grossisten.example",
                    "070-174 06 05",
                    "Inköpschef",
                ),
            },
        ],
    )
    await analyze(client, org, batch_id)
    asa = find(await rows(client, org, batch_id), 2, "contact")
    url = f"{base(org)}/{batch_id}/rows/{asa['id']}"

    # The diff: "Fyll endast tomma fält" adds the phone and the title; nothing is cleared.
    diff = (await client.get(f"{url}/diff")).json()
    assert diff["policy"] == "fill_empty" and diff["record_id"] == records["asa"]
    assert {c["field"]: c["new"] for c in diff["changes"]} == {
        "phone": "+46701740605",
        "job_title": "Inköpschef",
    }
    assert all(c["current"] is None for c in diff["changes"])

    # "Skapa ny": kept by the next run; the batch is a draft until analysed again.
    response = await client.patch(f"{url}/action", json={"action": "create"})
    assert response.status_code == 200, response.text
    assert response.json()["row"]["action_overridden"] is True
    detail = (await client.get(f"{base(org)}/{batch_id}")).json()["batch"]
    assert detail["status"] == "draft" and "plan" not in detail["counts"]
    await analyze(client, org, batch_id)
    asa = find(await rows(client, org, batch_id), 2, "contact")
    assert (asa["planned_action"], asa["match_reason"]) == ("create", "user")
    assert (await client.get(f"{url}/diff")).json()["changes"] == []

    # Another organization's record is never found; a missing record_id is refused.
    response = await client.patch(f"{url}/action", json={"action": "update", "record_id": foreign})
    assert response.status_code == 404
    response = await client.patch(f"{url}/action", json={"action": "update"})
    assert response.status_code == 422

    # "Uppdatera befintlig…" with Per, who is in the Papperskorg: restore and update.
    response = await client.patch(
        f"{url}/action", json={"action": "update", "record_id": records["per"]}
    )
    assert response.status_code == 200, response.text
    await analyze(client, org, batch_id)
    asa = find(await rows(client, org, batch_id), 2, "contact")
    assert (asa["planned_action"], asa["match_record_id"]) == ("restore_and_update", records["per"])

    # Back to the planner's choice; "Skriv över" shows replaced values too.
    response = await client.patch(f"{url}/action", json={"action": "auto"})
    assert response.json()["row"]["action_overridden"] is False
    response = await client.patch(
        f"{base(org)}/{batch_id}", json={"options": {"update_policy": "overwrite"}}
    )
    assert response.status_code == 200, response.text
    await analyze(client, org, batch_id)
    company = find(await rows(client, org, batch_id), 2, "company")
    diff = (await client.get(f"{base(org)}/{batch_id}/rows/{company['id']}/diff")).json()
    assert diff["policy"] == "overwrite"
    assert [c["field"] for c in diff["changes"]] == []  # same name, same org.nr


async def test_dubbletter_fixture(
    client: httpx.AsyncClient, app_conn: AppConnection, owner_conn: AppConnection
) -> None:
    org = await make_org(owner_conn, "Dubbletter AB")
    await as_user(app_conn, client, org.member)
    with (FIXTURES / "dubbletter.csv").open(encoding="utf-8-sig", newline="") as handle:
        table = list(csv.reader(handle, delimiter=";"))
    batch_id = await staged_batch(
        client,
        org,
        [{"row": n, "cells": cells(*values)} for n, values in enumerate(table[1:], start=2)],
    )
    await analyze(client, org, batch_id)
    staged = await rows(client, org, batch_id)
    primary = find(staged, 2, "company")
    for number in (3, 4, 5):
        duplicate = find(staged, number, "company")
        assert (duplicate["planned_action"], duplicate["match_reason"]) == ("skip", "in_batch")
        assert duplicate["match_record_id"] == primary["id"]
        assert duplicate["status"] == "valid"  # in_batch_duplicate is information
    conflict = find(staged, 3, "contact")
    assert conflict["status"] == "error" and "in_batch_conflict" in codes(conflict)
    group = find(staged, 7, "company")
    assert group["planned_action"] == "create" and "possible_duplicate" in codes(group)

    # Excluding the conflicting row lets the rest of the batch through.
    response = await client.patch(
        f"{base(org)}/{batch_id}/rows/{conflict['id']}", json={"excluded": True}
    )
    assert response.status_code == 200, response.text
    await analyze(client, org, batch_id)
    conflict = find(await rows(client, org, batch_id), 3, "contact")
    assert conflict["status"] == "excluded" and conflict["planned_action"] is None


async def test_stub_companies_are_made_once_per_run(
    client: httpx.AsyncClient, app_conn: AppConnection, owner_conn: AppConnection
) -> None:
    org = await make_org(owner_conn, "Stubbar AB")
    await as_user(app_conn, client, org.member)
    batch_id = await staged_batch(
        client,
        org,
        [
            {"row": 2, "cells": cells("Lisa", "Holm", "lisa@okant.example", "Okänt Företag AB")},
            {"row": 3, "cells": cells("Omar", "Ali", "omar" + FREE_MAIL, "Okänt företag")},
        ],
        shape="contacts",
        mapping=CONTACTS,
    )
    for _ in range(2):
        result = await analyze(client, org, batch_id)
        staged = await rows(client, org, batch_id)
        stubs = [r for r in staged if r["group_key"].startswith("stub:")]
        assert len(stubs) == 1
        (stub,) = stubs
        assert stub["values"]["name"] == "Okänt Företag AB"
        assert (stub["planned_action"], stub["match_reason"]) == ("create", "stub")
        assert result["plan"]["stubs"] == 1
        for number in (2, 3):
            assert (
                find(staged, number, "contact")["values"]["company_group_key"] == stub["group_key"]
            )

    # An excluded stub stays excluded; it cannot be overridden.
    response = await client.patch(
        f"{base(org)}/{batch_id}/rows/{stub['id']}", json={"excluded": True}
    )
    assert response.status_code == 200, response.text
    response = await client.patch(
        f"{base(org)}/{batch_id}/rows/{stub['id']}/action", json={"action": "skip"}
    )
    assert response.status_code == 422
    await analyze(client, org, batch_id)
    (stub,) = [r for r in await rows(client, org, batch_id) if r["group_key"].startswith("stub:")]
    assert stub["status"] == "excluded"

    # Without "Skapa saknade företag" there is no stub, only a warning.
    response = await client.patch(
        f"{base(org)}/{batch_id}", json={"options": {"create_missing_companies": False}}
    )
    assert response.status_code == 200, response.text
    await analyze(client, org, batch_id)
    staged = await rows(client, org, batch_id)
    assert not [r for r in staged if r["group_key"].startswith("stub:")]
    assert codes(find(staged, 2, "contact")) == ["company_not_found"]


async def test_a_large_batch_is_planned_by_the_worker(
    app: FastAPI,
    client: httpx.AsyncClient,
    app_conn: AppConnection,
    owner_conn: AppConnection,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    jobs: list[dict[str, Any]] = []

    class Queue:
        async def enqueue(self, job_name: str, **kwargs: Any) -> str:
            jobs.append({"job": job_name, **kwargs})
            return job_name

    app.dependency_overrides[get_queue] = Queue
    monkeypatch.setattr(planner, "SYNC_LIMIT", 1)
    try:
        org = await make_org(owner_conn, "Stort AB")
        await as_user(app_conn, client, org.member)
        batch_id = await staged_batch(
            client,
            org,
            [{"row": n, "cells": cells(f"Bolag {n} AB")} for n in range(2, 5)],
        )
        response = await client.post(f"{base(org)}/{batch_id}/analyze")
        assert response.status_code == 202, response.text
        assert response.json() == {"queued": True}
        assert jobs == [{"job": "analyze_import_batch", "org_id": org.id, "batch_id": batch_id}]
        detail = (await client.get(f"{base(org)}/{batch_id}")).json()["batch"]
        assert detail["status"] == "draft" and detail["progress"] == {"analyze": "queued"}
    finally:
        app.dependency_overrides.pop(get_queue, None)


async def test_readers_cannot_analyze(
    client: httpx.AsyncClient, app_conn: AppConnection, owner_conn: AppConnection
) -> None:
    org = await make_org(owner_conn, "Läsare AB")
    await as_user(app_conn, client, org.member)
    batch_id = await staged_batch(client, org, [{"row": 2, "cells": cells("Bolag AB")}])
    await as_user(app_conn, client, org.reader)
    response = await client.post(f"{base(org)}/{batch_id}/analyze")
    assert response.status_code in (403, 404)
