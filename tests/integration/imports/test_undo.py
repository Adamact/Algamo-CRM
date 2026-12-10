""" "Ångra import" (#61): the preview, the `import_undo` job, conflicts, who may undo, and
the round trip back to the data before the import."""

from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest
from fastapi import FastAPI

from crm.core.db import Database
from crm.imports import undo as undo_service
from crm.worker.jobs.import_undo import import_undo
from crm.worker.queue import get_queue
from integration.conftest import AppConnection, HarnessDatabase
from integration.imports.test_commit import WITH_NOTE, FakeQueue, detail, fetch, run_job, start
from integration.imports.test_planner import (
    CONTACTS,
    analyze,
    cells,
    create,
    existing_records,
    staged_batch,
)
from integration.imports.test_staging_api import base, batch, rows, source, stage
from integration.kunder.test_deals import _seeded
from integration.tenancy import in_context
from integration.test_members import Org, as_user, make_org

pytestmark = pytest.mark.integration


@pytest.fixture
async def db(test_database: HarnessDatabase) -> AsyncIterator[Database]:
    database = Database(test_database.app_url, max_size=4)
    await database.open()
    try:
        yield database
    finally:
        await database.close()


@pytest.fixture
async def queue(app: FastAPI) -> AsyncIterator[FakeQueue]:
    fake = FakeQueue()
    app.dependency_overrides[get_queue] = lambda: fake
    try:
        yield fake
    finally:
        app.dependency_overrides.pop(get_queue, None)


# The business data a user sees: live rows and the values that matter, no timestamps.
ACTIVE = {
    "companies": "select id, name, org_number, domain, website_url, phone, status, city"
    " from companies where organization_id = %s and deleted_at is null order by id",
    "people": "select id, first_name, last_name, job_title, phone, company_id, data_source,"
    " data_source_detail from people where organization_id = %s and deleted_at is null"
    " order by id",
    # The addresses of live contacts: a contact in the Papperskorg keeps its own.
    "person_emails": "select e.person_id, e.email, e.is_primary from person_emails e"
    " join people p on p.organization_id = e.organization_id and p.id = e.person_id"
    " and p.deleted_at is null where e.organization_id = %s and e.deleted_at is null"
    " order by e.person_id, e.email",
    "notes": "select id, title from notes where organization_id = %s and deleted_at is null"
    " order by id",
    "deals": "select id, name from deals where organization_id = %s and deleted_at is null"
    " order by id",
}


async def active(owner: AppConnection, org: Org) -> dict[str, list[dict[str, Any]]]:
    return {table: await fetch(owner, org, query, org.id) for table, query in ACTIVE.items()}


async def undo_job(db: Database, org: Org, batch_id: str) -> dict[str, Any]:
    return await import_undo({"db": db, "job_try": 1}, org_id=str(org.id), batch_id=batch_id)


async def preview(client: httpx.AsyncClient, org: Org, batch_id: str) -> httpx.Response:
    return await client.get(f"{base(org)}/{batch_id}/undo-preview")


async def undo(client: httpx.AsyncClient, org: Org, batch_id: str, **body: Any) -> httpx.Response:
    return await client.post(f"{base(org)}/{batch_id}/undo", json=body)


async def imported(
    db: Database, client: httpx.AsyncClient, org: Org, table: list[dict[str, Any]], **kw: Any
) -> str:
    batch_id = await staged_batch(client, org, table, **kw)
    await analyze(client, org, batch_id)
    response = await start(client, org, batch_id, confirm_updates=True)
    assert response.status_code == 202, response.text
    await run_job(db, org, batch_id)
    return batch_id


GROSSISTEN_ROWS = [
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
    {"row": 3, "cells": cells("", "", "Per", "Ström", "per.strom@grossisten.example")},
    {
        "row": 4,
        "cells": cells(
            "Nybolaget AB",
            "",
            "Lisa",
            "Holm",
            "lisa.holm@nybolaget.example",
            "",
            "",
            "Träffades på mässan",
        ),
    },
]


async def test_undo_returns_the_data_to_before_the_import(
    db: Database,
    client: httpx.AsyncClient,
    app_conn: AppConnection,
    owner_conn: AppConnection,
    queue: FakeQueue,
) -> None:
    org = await _seeded(owner_conn, db, "Ångra AB", "sales_b2b")
    await as_user(app_conn, client, org.member)
    existing = await existing_records(client, org)
    before = await active(owner_conn, org)
    events_before = await fetch(
        owner_conn,
        org,
        "select count(*) as n from record_events where organization_id = %s",
        org.id,
    )

    batch_id = await imported(db, client, org, GROSSISTEN_ROWS, mapping=WITH_NOTE)
    assert await active(owner_conn, org) != before

    response = await preview(client, org, batch_id)
    assert response.status_code == 200, response.text
    shown = response.json()
    assert shown["created"] == {"company": 1, "contact": 1}
    # Grossisten's row changed nothing: nothing to revert there.
    assert shown["updated"] == {"contact": 1}
    assert shown["restored"] == {"contact": 1}
    assert (shown["conflict_count"], shown["fields_kept_count"]) == (0, 0)

    first = await undo(client, org, batch_id)
    second = await undo(client, org, batch_id)
    assert (first.status_code, second.status_code) == (202, 202)
    assert first.json()["batch"]["status"] == "undoing"
    assert (first.json()["enqueued"], second.json()["enqueued"]) == (True, False)
    await undo_job(db, org, batch_id)
    # A second worker or a retry finds nothing left to do.
    assert await undo_job(db, org, batch_id) == {"chunks": 0, "rows": 0}

    assert await active(owner_conn, org) == before
    batch = await detail(client, org, batch_id)
    assert batch["status"] == "undone" and batch["undone_at"] is not None
    assert batch["undone_by"] == {
        "id": str(org.member),
        "name": batch["created_by"]["name"],
        "former": False,
    }
    assert batch["counts"]["undo"]["deleted"] == {"company": 1, "contact": 2}
    assert batch["counts"]["undo"]["reverted"] == {"contact": 1}

    # Importhistorik's "Post" column: the created records are in the Papperskorg.
    created = [r for r in await rows(client, org, batch_id) if r["planned_action"] == "create"]
    assert {(r["result_record"]["name"], r["result_record"]["deleted"]) for r in created} == {
        ("Nybolaget AB", True),
        ("Lisa Holm", True),
    }

    # Nothing in history is deleted or rewritten: the undo only adds events.
    events = await fetch(
        owner_conn,
        org,
        "select count(*) as n from record_events where organization_id = %s",
        org.id,
    )
    assert events[0]["n"] > events_before[0]["n"]
    undo_events = await fetch(
        owner_conn,
        org,
        "select distinct source, source_ref, actor_type from record_events"
        " where organization_id = %s and source = 'import_undo'",
        org.id,
    )
    assert undo_events == [{"source": "import_undo", "source_ref": batch_id, "actor_type": "user"}]
    per_events = await fetch(
        owner_conn,
        org,
        "select action, source from record_events where organization_id = %s"
        " and entity_id = %s and action in ('restored', 'deleted') order by occurred_at, id",
        org.id,
        existing["per"],
    )
    assert per_events[-2:] == [
        {"action": "restored", "source": "import"},
        {"action": "deleted", "source": "import_undo"},
    ]
    assert (
        await fetch(
            owner_conn,
            org,
            "select action from audit_log where organization_id = %s and action = 'import.undone'",
            org.id,
        )
    ) == [{"action": "import.undone"}]

    # Undone: no second undo.
    response = await undo(client, org, batch_id)
    assert response.status_code == 409, response.text
    assert response.json()["error"]["code"] == "import_not_undoable"


async def test_later_edits_are_kept(
    db: Database,
    client: httpx.AsyncClient,
    app_conn: AppConnection,
    owner_conn: AppConnection,
    queue: FakeQueue,
) -> None:
    org = await _seeded(owner_conn, db, "Senare AB", "sales_b2b")
    await as_user(app_conn, client, org.member)
    existing = await existing_records(client, org)
    batch_id = await imported(db, client, org, GROSSISTEN_ROWS, mapping=WITH_NOTE)
    lisa = (
        await fetch(
            owner_conn,
            org,
            "select id from people where organization_id = %s and first_name = 'Lisa'",
            org.id,
        )
    )[0]["id"]
    # After the import: a colleague changes Åsa's phone and writes a note on Lisa.
    response = await client.patch(
        f"/api/o/{org.slug}/people/{existing['asa']}",
        json={"changes": [{"field": "phone", "expected": "+46701740605", "value": "0701740699"}]},
    )
    assert response.status_code == 200, response.text
    await create(
        client,
        org,
        "notes",
        {
            "title": "Samtal",
            "body": {"type": "doc", "content": []},
            "links": [{"entity_type": "person", "id": str(lisa)}],
        },
    )

    shown = (await preview(client, org, batch_id)).json()
    assert shown["conflicts"] == [
        {"entity_type": "contact", "record_id": str(lisa), "name": "Lisa Holm", "reason": "related"}
    ]
    assert shown["fields_kept"] == [
        {
            "entity_type": "contact",
            "record_id": existing["asa"],
            "name": "Åsa Öberg",
            "field": "phone",
        }
    ]
    assert (await undo(client, org, batch_id)).status_code == 202
    await undo_job(db, org, batch_id)

    people = {
        p["first_name"]: p
        for p in await fetch(
            owner_conn,
            org,
            "select first_name, phone, job_title, deleted_at from people"
            " where organization_id = %s",
            org.id,
        )
    }
    assert people["Lisa"]["deleted_at"] is None  # kept: changed after the import
    assert people["Åsa"]["phone"] == "+46701740699"  # the colleague's value stays
    assert people["Åsa"]["job_title"] is None  # the import's value is reverted
    result = (await detail(client, org, batch_id))["counts"]["undo"]
    assert (result["kept_count"], result["fields_kept_count"]) == (1, 1)


async def test_conflicts_can_be_removed_too(
    db: Database,
    client: httpx.AsyncClient,
    app_conn: AppConnection,
    owner_conn: AppConnection,
    queue: FakeQueue,
) -> None:
    org = await _seeded(owner_conn, db, "Alla AB", "sales_b2b")
    await as_user(app_conn, client, org.member)
    batch_id = await imported(
        db, client, org, [{"row": 2, "cells": cells("Ändrat AB", "", "Ida", "Ek")}]
    )
    company = (
        await fetch(owner_conn, org, "select id from companies where organization_id = %s", org.id)
    )[0]["id"]
    response = await client.patch(
        f"/api/o/{org.slug}/companies/{company}",
        json={"changes": [{"field": "city", "expected": None, "value": "Umeå"}]},
    )
    assert response.status_code == 200, response.text
    assert (await preview(client, org, batch_id)).json()["conflict_count"] == 1
    assert (await undo(client, org, batch_id, include_conflicts=True)).status_code == 202
    await undo_job(db, org, batch_id)
    left = await fetch(
        owner_conn,
        org,
        "select count(*) as n from companies where organization_id = %s and deleted_at is null",
        org.id,
    )
    assert left == [{"n": 0}]


async def test_a_multi_source_import_is_undone_in_full(
    db: Database,
    client: httpx.AsyncClient,
    app_conn: AppConnection,
    owner_conn: AppConnection,
    queue: FakeQueue,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # One row per chunk: the cursor carries the undo across transactions.
    monkeypatch.setattr(undo_service, "CHUNK_SIZE", 1)
    org = await _seeded(owner_conn, db, "Två filer AB", "sales_b2b")
    await as_user(app_conn, client, org.member)
    before = await active(owner_conn, org)
    created = await batch(client, org)
    companies_source = await source(
        client,
        org,
        created["id"],
        sha="d" * 64,
        shape="companies",
        mapping={"version": 1, "columns": {"c0": {"entity": "company", "field": "name"}}},
    )
    contacts_source = await source(
        client, org, created["id"], sha="e" * 64, shape="contacts", mapping=CONTACTS
    )
    for src, table in (
        (companies_source, [{"row": 2, "cells": cells("Filbolaget AB")}]),
        (
            contacts_source,
            [{"row": 2, "cells": cells("Kim", "Berg", "kim@filbolaget.example", "Filbolaget AB")}],
        ),
    ):
        response = await stage(client, org, created["id"], src["id"], table)
        assert response.status_code == 200, response.text
    batch_id = str(created["id"])
    await analyze(client, org, batch_id)
    assert (await start(client, org, batch_id)).status_code == 202
    await run_job(db, org, batch_id)
    linked = await fetch(
        owner_conn,
        org,
        "select p.first_name, c.name from people p join companies c on c.id = p.company_id"
        " where p.organization_id = %s",
        org.id,
    )
    assert linked == [{"first_name": "Kim", "name": "Filbolaget AB"}]

    assert (await undo(client, org, batch_id)).status_code == 202
    assert await undo_job(db, org, batch_id) == {"chunks": 2, "rows": 2}
    assert await active(owner_conn, org) == before


async def test_who_may_undo_and_resume(
    db: Database,
    client: httpx.AsyncClient,
    app_conn: AppConnection,
    owner_conn: AppConnection,
    queue: FakeQueue,
) -> None:
    org = await _seeded(owner_conn, db, "Behörighet AB", "sales_b2b")
    other = await make_org(owner_conn, "Främmande AB")
    await as_user(app_conn, client, org.member)
    batch_id = await imported(
        db, client, org, [{"row": 2, "cells": cells("Behörigbolaget AB", "", "Bo", "Ek")}]
    )

    # Another member sees the history, but may not undo or resume.
    await as_user(app_conn, client, org.owner)
    colleague_view = await client.get(base(org))
    assert colleague_view.status_code == 200
    async with in_context(owner_conn, org_id=org.id):
        await owner_conn.execute(
            "update memberships set role = 'member' where organization_id = %s and user_id = %s",
            (org.id, org.owner),
        )
    response = await undo(client, org, batch_id)
    assert response.status_code == 403, response.text
    assert (await start(client, org, batch_id)).status_code == 403
    async with in_context(owner_conn, org_id=org.id):
        await owner_conn.execute(
            "update memberships set role = 'owner' where organization_id = %s and user_id = %s",
            (org.id, org.owner),
        )

    # The importer leaves: the list says "Tidigare medlem" and an admin may undo.
    async with in_context(owner_conn, org_id=org.id):
        await owner_conn.execute(
            "update memberships set status = 'deactivated' where organization_id = %s"
            " and user_id = %s",
            (org.id, org.member),
        )
    await as_user(app_conn, client, org.admin)
    listed = (await client.get(base(org))).json()["batches"]
    assert [(b["id"], b["created_by"]["former"]) for b in listed] == [(batch_id, True)]
    assert listed[0]["files"] == [{"file_name": "kunder_2024.xlsx", "sheet_name": "Blad1"}]
    assert (await undo(client, org, batch_id)).status_code == 202
    await undo_job(db, org, batch_id)
    assert (await detail(client, org, batch_id))["status"] == "undone"

    # Another organization sees nothing of it.
    await as_user(app_conn, client, other.admin)
    other_base = f"/api/o/{other.slug}/imports"
    assert (await client.get(f"{other_base}/{batch_id}")).status_code == 404
    assert (await client.get(f"{other_base}/{batch_id}/undo-preview")).status_code == 404
    assert (await client.post(f"{other_base}/{batch_id}/undo", json={})).status_code == 404
    assert (await client.get(other_base)).json()["batches"] == []


async def test_undo_ends_after_thirty_days(
    db: Database,
    client: httpx.AsyncClient,
    app_conn: AppConnection,
    owner_conn: AppConnection,
    queue: FakeQueue,
) -> None:
    org = await _seeded(owner_conn, db, "Utgånget AB", "sales_b2b")
    await as_user(app_conn, client, org.member)
    batch_id = await imported(
        db, client, org, [{"row": 2, "cells": cells("Gammalt AB", "", "Eva", "Lund")}]
    )
    async with in_context(owner_conn, org_id=org.id):
        await owner_conn.execute(
            "update import_batches set undo_expires_at = now() - interval '1 minute'"
            " where organization_id = %s and id = %s",
            (org.id, batch_id),
        )
    for response in (await preview(client, org, batch_id), await undo(client, org, batch_id)):
        assert response.status_code == 409, response.text
        assert response.json()["error"]["code"] == "import_undo_expired"
    assert queue.jobs[-1]["job"] == "import_commit"
