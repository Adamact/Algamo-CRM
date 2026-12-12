"""The commit of a planned import (#60): "Starta import", the `import_commit` job, the
history it leaves and what happens when the database changed since the plan."""

import asyncio
import json
import logging
import time
from collections.abc import AsyncIterator
from typing import Any
from uuid import UUID

import httpx
import pytest
from fastapi import FastAPI

from crm.core.db import Database
from crm.imports import commit, planner
from crm.tenant.tx import system_tx
from crm.worker.jobs.import_commit import import_commit
from crm.worker.queue import get_queue
from integration.conftest import AppConnection, HarnessDatabase
from integration.imports.test_planner import (
    CONTACTS_WITH_COMPANY,
    FREE_MAIL,
    analyze,
    cells,
    create,
    existing_records,
    find,
    snapshot,
    staged_batch,
)
from integration.imports.test_staging_api import audit_actions, base, batch, rows, source, stage
from integration.kunder.test_deals import _seeded
from integration.privacy.test_contactability import suppress
from integration.tenancy import in_context
from integration.test_members import Org, as_user, make_org

pytestmark = pytest.mark.integration

WITH_NOTE = {
    "version": 1,
    "columns": {
        **CONTACTS_WITH_COMPANY["columns"],
        "c7": {"entity": "contact", "field": "import_note"},
    },
}


@pytest.fixture
async def db(test_database: HarnessDatabase) -> AsyncIterator[Database]:
    database = Database(test_database.app_url, max_size=4)
    await database.open()
    try:
        yield database
    finally:
        await database.close()


class FakeQueue:
    """arq's behaviour that matters here: one job per `_job_id`."""

    def __init__(self) -> None:
        self.jobs: list[dict[str, Any]] = []

    async def enqueue(self, job_name: str, *, _job_id: str | None = None, **kwargs: Any) -> Any:
        if _job_id is not None and any(j["_job_id"] == _job_id for j in self.jobs):
            return None
        self.jobs.append({"job": job_name, "_job_id": _job_id, **kwargs})
        return _job_id or job_name


@pytest.fixture
async def queue(app: FastAPI) -> AsyncIterator[FakeQueue]:
    fake = FakeQueue()
    app.dependency_overrides[get_queue] = lambda: fake
    try:
        yield fake
    finally:
        app.dependency_overrides.pop(get_queue, None)


async def start(client: httpx.AsyncClient, org: Org, batch_id: str, **body: Any) -> httpx.Response:
    return await client.post(f"{base(org)}/{batch_id}/commit", json=body)


async def run_job(db: Database, org: Org, batch_id: str) -> dict[str, Any]:
    return await import_commit({"db": db, "job_try": 1}, org_id=str(org.id), batch_id=batch_id)


async def fetch(owner: AppConnection, org: Org, query: str, *params: Any) -> list[dict[str, Any]]:
    async with in_context(owner, org_id=org.id):
        cur = await owner.execute(query, params)
        return [dict(r) for r in await cur.fetchall()]


async def detail(client: httpx.AsyncClient, org: Org, batch_id: str) -> dict[str, Any]:
    response = await client.get(f"{base(org)}/{batch_id}")
    assert response.status_code == 200, response.text
    return response.json()["batch"]


async def records(
    client: httpx.AsyncClient, org: Org, entity_type: str, batch_id: str
) -> list[dict[str, Any]]:
    response = await client.get(
        f"/api/o/{org.slug}/records/{entity_type}",
        params={"filters": json.dumps([{"field": "import_batch", "op": "is", "value": batch_id}])},
    )
    assert response.status_code == 200, response.text
    return response.json()["rows"]


async def test_commit_writes_through_the_services_with_import_history(
    db: Database,
    client: httpx.AsyncClient,
    app_conn: AppConnection,
    owner_conn: AppConnection,
    queue: FakeQueue,
    caplog: pytest.LogCaptureFixture,
) -> None:
    org = await _seeded(owner_conn, db, "Import AB", "sales_b2b")
    await as_user(app_conn, client, org.member)
    existing = await existing_records(client, org)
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
        ],
        mapping=WITH_NOTE,
    )
    plan = (await analyze(client, org, batch_id))["plan"]

    # Updates need "Jag förstår att befintliga poster uppdateras".
    response = await start(client, org, batch_id)
    assert response.status_code == 422, response.text
    assert response.json()["error"]["code"] == "confirm_updates_required"
    assert (await detail(client, org, batch_id))["status"] == "planned"

    # Two tabs: one job.
    first = await start(client, org, batch_id, confirm_updates=True)
    second = await start(client, org, batch_id, confirm_updates=True)
    assert (first.status_code, second.status_code) == (202, 202)
    assert first.json()["batch"]["status"] == "committing"
    assert (first.json()["enqueued"], second.json()["enqueued"]) == (True, False)
    assert queue.jobs == [
        {
            "job": "import_commit",
            "_job_id": f"import-commit:{batch_id}",
            "org_id": org.id,
            "batch_id": batch_id,
        }
    ]

    with caplog.at_level(logging.DEBUG):
        result = await run_job(db, org, batch_id)
    assert result == {"chunks": 1, "committed": 5, "failed": 0}
    for record in caplog.records:
        text = record.getMessage() + json.dumps(record.__dict__, default=str)
        for value in ("Öberg", "Holm", "nybolaget", "mässan", "174 06 05"):
            assert value not in text

    batch = await detail(client, org, batch_id)
    assert batch["status"] == "committed"
    assert batch["committed_at"] is not None and batch["undo_expires_at"] is not None
    assert batch["progress"]["commit"] == {"done": 5, "total": 5, "failed": 0}
    # The dry run's counts are what happened.
    assert plan["by_action"] == {"update": 2, "restore_and_update": 1, "create": 2}
    assert plan["by_entity"] == {
        "company": {"update": 1, "create": 1},
        "contact": {"update": 1, "restore_and_update": 1, "create": 1},
    }
    assert batch["counts"]["result"]["committed"] == {
        "company": {"update": 1, "create": 1},
        "contact": {"update": 1, "restore_and_update": 1, "create": 1},
    }
    staged = await rows(client, org, batch_id)
    assert {r["status"] for r in staged} == {"committed"}

    # Åsa: field diffs only, kept for undo (#61).
    asa_row = find(staged, 2, "contact")
    assert asa_row["result_record_id"] == existing["asa"]
    people = await fetch(
        owner_conn,
        org,
        "select id, first_name, phone, job_title, company_id, deleted_at, data_source,"
        " data_source_detail from people where organization_id = %s",
        org.id,
    )
    by_name = {p["first_name"]: p for p in people}
    assert by_name["Åsa"]["job_title"] == "Inköpschef"
    assert by_name["Åsa"]["phone"] == "+46701740605"
    assert by_name["Per"]["deleted_at"] is None
    lisa, nybolaget = by_name["Lisa"], find(staged, 4, "company")["result_record_id"]
    assert str(lisa["company_id"]) == nybolaget
    assert (lisa["data_source"], lisa["data_source_detail"]) == (
        "import",
        "kunder_2024.xlsx (rad 4)",
    )

    events = await fetch(
        owner_conn,
        org,
        "select entity_type, entity_id, action, field, actor_type, actor_user_id, source,"
        " source_ref, source_detail from record_events where organization_id = %s"
        " and source_ref is not null order by occurred_at, id",
        org.id,
    )
    assert {e["source_ref"] for e in events} == {batch_id}
    assert {(e["actor_type"], e["actor_user_id"], e["source"]) for e in events} == {
        ("import", org.member, "import")
    }
    lisa_events = [
        e for e in events if e["entity_type"] == "person" and str(e["entity_id"]) == str(lisa["id"])
    ]
    # A create is one `created` event holding the values, nothing else on the person.
    assert [e["action"] for e in lisa_events] == ["created"]
    created = lisa_events
    assert created[0]["source_detail"] == {
        "file_name": "kunder_2024.xlsx",
        "sheet_name": "Blad1",
        "row_number": 4,
    }
    asa_fields = {
        e["field"]
        for e in events
        if str(e["entity_id"]) == existing["asa"] and e["action"] == "updated"
    }
    assert {"job_title", "phone"} <= asa_fields
    assert ("restored", existing["per"]) in {(e["action"], str(e["entity_id"])) for e in events}

    # "Importerade uppgifter": one note on Lisa.
    notes = await fetch(
        owner_conn,
        org,
        "select n.title, n.body_text from notes n join note_links l on l.note_id = n.id"
        " where n.organization_id = %s and l.person_id = %s",
        org.id,
        lisa["id"],
    )
    assert notes == [{"title": "Importerade uppgifter", "body_text": "Träffades på mässan"}]

    # The timeline says where it came from.
    response = await client.get(f"/api/o/{org.slug}/timeline/person/{lisa['id']}")
    assert response.status_code == 200, response.text
    history = [i for i in response.json()["items"] if i["kind"] == "history"]
    assert [i["payload"]["action"] for i in history] == ["created"]
    assert history[-1]["payload"]["source_ref"] == batch_id
    assert history[-1]["payload"]["source_detail"]["row_number"] == 4

    # "Visa importerade kontaktpersoner".
    imported = await records(client, org, "person", batch_id)
    assert sorted(r["id"] for r in imported) == sorted(
        [existing["asa"], existing["per"], str(lisa["id"])]
    )
    assert len(await records(client, org, "company", batch_id)) == 2

    assert (await audit_actions(owner_conn, org))[-2:] == ["import.started", "import.committed"]

    # Done: a second "Starta import" is refused, nothing is enqueued.
    response = await start(client, org, batch_id, confirm_updates=True)
    assert response.status_code == 409, response.text
    assert response.json()["error"]["code"] == "import_not_committable"


async def test_a_match_that_appeared_since_the_plan_fails_the_row(
    db: Database,
    client: httpx.AsyncClient,
    app_conn: AppConnection,
    owner_conn: AppConnection,
    queue: FakeQueue,
) -> None:
    org = await _seeded(owner_conn, db, "Samtidigt AB", "sales_b2b")
    await as_user(app_conn, client, org.member)
    batch_id = await staged_batch(
        client,
        org,
        [
            {"row": 2, "cells": cells("", "", "Lisa", "Holm", "lisa" + FREE_MAIL)},
            {"row": 3, "cells": cells("", "", "Nils", "Berg", "nils.berg@berg.example")},
        ],
    )
    await analyze(client, org, batch_id)
    # A colleague creates Lisa between "Analysera" and "Starta import".
    await create(
        client,
        org,
        "people",
        {"first_name": "Lisa", "emails": [{"email": "lisa" + FREE_MAIL}]},
    )
    response = await start(client, org, batch_id)
    assert response.status_code == 202, response.text
    await run_job(db, org, batch_id)

    staged = await rows(client, org, batch_id)
    lisa = find(staged, 2, "contact")
    assert (lisa["status"], lisa["error_code"]) == ("failed", "changed_since_review")
    assert find(staged, 3, "contact")["status"] == "committed"
    found = await fetch(
        owner_conn,
        org,
        "select count(*) as n from person_emails where organization_id = %s and email = %s",
        org.id,
        "lisa" + FREE_MAIL,
    )
    assert found == [{"n": 1}]
    batch = await detail(client, org, batch_id)
    assert batch["status"] == "partially_committed"
    assert batch["counts"]["result"]["failed"] == 1


async def test_chunks_resume_and_never_apply_a_row_twice(
    db: Database,
    client: httpx.AsyncClient,
    app_conn: AppConnection,
    owner_conn: AppConnection,
    queue: FakeQueue,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    org = await _seeded(owner_conn, db, "Bitar AB", "sales_b2b")
    await as_user(app_conn, client, org.member)
    contacts = [
        {"row": n, "cells": cells("Bitbolaget AB", "", f"Person{n}", "Test", f"p{n}@bit.example")}
        for n in range(2, 14)
    ]
    batch_id = await staged_batch(client, org, contacts)
    await analyze(client, org, batch_id)
    assert (await start(client, org, batch_id)).status_code == 202
    monkeypatch.setattr(commit, "CHUNK_SIZE", 3)

    # Chunk 1, then the worker dies: a fresh job continues after it.
    uuid_batch = UUID(batch_id)
    first = await commit.run_chunk(db, org.id, uuid_batch)
    assert (first.more, first.committed) == (True, 3)
    # Two workers at once: the advisory lock serializes them, SKIP LOCKED splits rows.
    results = await asyncio.gather(
        commit.run_chunk(db, org.id, uuid_batch), commit.run_chunk(db, org.id, uuid_batch)
    )
    assert sum(r.committed for r in results) == 6
    await run_job(db, org, batch_id)

    staged = await rows(client, org, batch_id)
    # One company, named on every row: the first row creates it, the others are its
    # in-batch duplicates.
    assert sorted((r["entity_type"], r["status"]) for r in staged) == sorted(
        [("contact", "committed")] * 12 + [("company", "committed")] + [("company", "skipped")] * 11
    )
    people = await fetch(
        owner_conn,
        org,
        "select count(*) as n from people where organization_id = %s",
        org.id,
    )
    companies = await fetch(
        owner_conn,
        org,
        "select id from companies where organization_id = %s",
        org.id,
    )
    assert people == [{"n": 12}]
    assert len(companies) == 1
    linked = await fetch(
        owner_conn,
        org,
        "select count(*) as n from people where organization_id = %s and company_id = %s",
        org.id,
        companies[0]["id"],
    )
    assert linked == [{"n": 12}]
    assert (await detail(client, org, batch_id))["progress"]["commit"]["done"] == 13


async def test_a_stalled_import_is_enqueued_again(
    db: Database,
    client: httpx.AsyncClient,
    app_conn: AppConnection,
    owner_conn: AppConnection,
    queue: FakeQueue,
) -> None:
    org = await _seeded(owner_conn, db, "Pausad AB", "sales_b2b")
    await as_user(app_conn, client, org.member)
    batch_id = await staged_batch(
        client, org, [{"row": 2, "cells": cells("Pausbolaget AB", "", "Ida", "Ek")}]
    )
    await analyze(client, org, batch_id)
    assert (await start(client, org, batch_id)).json()["enqueued"] is True
    # Still running: "Starta import" again is a no-op.
    assert (await start(client, org, batch_id)).json()["enqueued"] is False
    async with in_context(owner_conn, org_id=org.id):
        await owner_conn.execute(
            "update import_batches set last_activity_at = now() - interval '3 minutes'"
            " where organization_id = %s and id = %s",
            (org.id, batch_id),
        )
    resumed = await start(client, org, batch_id)
    assert resumed.json()["enqueued"] is True
    assert len(queue.jobs) == 2
    assert queue.jobs[1]["_job_id"].startswith(f"import-commit:{batch_id}:")
    await run_job(db, org, batch_id)
    assert (await detail(client, org, batch_id))["status"] == "committed"


async def test_history_without_a_cause_has_no_source_ref(
    db: Database, client: httpx.AsyncClient, app_conn: AppConnection, owner_conn: AppConnection
) -> None:
    org = await _seeded(owner_conn, db, "Vanlig AB", "sales_b2b")
    await as_user(app_conn, client, org.member)
    company = await create(client, org, "companies", {"name": "Manuellt AB"})
    events = await fetch(
        owner_conn,
        org,
        "select source, source_ref, source_detail from record_events"
        " where organization_id = %s and entity_id = %s",
        org.id,
        company,
    )
    assert events == [{"source": "ui", "source_ref": None, "source_detail": None}]


async def test_rows_left_out_in_granska_are_not_counted_as_errors(
    db: Database,
    client: httpx.AsyncClient,
    app_conn: AppConnection,
    owner_conn: AppConnection,
    queue: FakeQueue,
) -> None:
    org = await _seeded(owner_conn, db, "Uteslutna AB", "sales_b2b")
    await as_user(app_conn, client, org.member)
    batch_id = await staged_batch(
        client,
        org,
        [
            {"row": 2, "cells": cells("Kvar AB", "", "Eva", "Lund")},
            {"row": 3, "cells": cells("Utesluten AB", "", "Per", "Holm")},
        ],
    )
    await analyze(client, org, batch_id)
    left_out = find(await rows(client, org, batch_id), 3, "contact")
    response = await client.patch(
        f"{base(org)}/{batch_id}/rows/{left_out['id']}", json={"excluded": True}
    )
    assert response.status_code == 200, response.text
    await analyze(client, org, batch_id)
    assert (await start(client, org, batch_id, confirm_updates=True)).status_code == 202
    await run_job(db, org, batch_id)

    result = (await detail(client, org, batch_id))["counts"]["result"]
    assert (result["excluded"], result["not_imported"], result["failed"]) == (1, 0, 0)


async def test_a_row_with_an_erased_persons_address_is_skipped(
    db: Database,
    client: httpx.AsyncClient,
    app_conn: AppConnection,
    owner_conn: AppConnection,
    queue: FakeQueue,
) -> None:
    """#112: an old spreadsheet must not bring an erased person back. The row is skipped,
    not failed, whatever the case of the address in the file."""
    org = await _seeded(owner_conn, db, "Spärrad AB", "sales_b2b")
    other = await _seeded(owner_conn, db, "Annan AB", "sales_b2b")
    await suppress(owner_conn, org, "asa.berg@exempel.example")
    await suppress(owner_conn, other, "nils.berg@berg.example")
    await as_user(app_conn, client, org.member)
    batch_id = await staged_batch(
        client,
        org,
        [
            {
                "row": 2,
                "cells": cells("Berg AB", "", "Åsa", "Berg", " ASA.Berg@Exempel.EXAMPLE "),
            },
            {"row": 3, "cells": cells("Berg AB", "", "Nils", "Berg", "nils.berg@berg.example")},
        ],
    )
    await analyze(client, org, batch_id)
    assert (await start(client, org, batch_id, confirm_updates=True)).status_code == 202
    await run_job(db, org, batch_id)

    staged = await rows(client, org, batch_id)
    asa = find(staged, 2, "contact")
    assert (asa["status"], asa["error_code"], asa["result_record_id"]) == (
        "skipped",
        "email_suppressed",
        None,
    )
    # Organization B's suppression of Nils does not reach organization A.
    assert find(staged, 3, "contact")["status"] == "committed"
    people = await fetch(
        owner_conn,
        org,
        "select first_name from people where organization_id = %s order by first_name",
        org.id,
    )
    assert [p["first_name"] for p in people if p["first_name"] in ("Åsa", "Nils")] == ["Nils"]
    batch = await detail(client, org, batch_id)
    assert batch["status"] == "committed"
    result = batch["counts"]["result"]
    assert (result["suppressed"], result["failed"]) == (1, 0)


async def test_another_orgs_batch_is_not_found(
    db: Database,
    client: httpx.AsyncClient,
    app_conn: AppConnection,
    owner_conn: AppConnection,
    queue: FakeQueue,
) -> None:
    org = await make_org(owner_conn, "Ägare AB")
    other = await make_org(owner_conn, "Främling AB")
    await as_user(app_conn, client, org.member)
    batch_id = await staged_batch(
        client, org, [{"row": 2, "cells": cells("Egen AB", "", "Eva", "Lund")}]
    )
    await analyze(client, org, batch_id)
    await as_user(app_conn, client, other.member)
    response = await client.post(
        f"/api/o/{other.slug}/imports/{batch_id}/commit", json={"confirm_updates": True}
    )
    assert response.status_code == 404, response.text
    assert queue.jobs == []
    # Another organization's batch in the record filter matches nothing.
    assert await records(client, other, "company", batch_id) == []
    before = await snapshot(owner_conn, org)
    assert before["companies"] == []


async def test_five_thousand_rows_commit_in_under_two_minutes(
    db: Database,
    client: httpx.AsyncClient,
    app_conn: AppConnection,
    owner_conn: AppConnection,
    queue: FakeQueue,
) -> None:
    """The acceptance target (#60): 5 000 rows through the KUN services in under 2 min."""
    org = await _seeded(owner_conn, db, "Volymimport AB", "sales_b2b")
    await as_user(app_conn, client, org.member)
    created = await batch(client, org)
    src = await source(
        client, org, created["id"], shape="contacts_with_company", mapping=CONTACTS_WITH_COMPANY
    )
    table = [
        {
            "row": n + 2,
            "cells": cells(
                f"Volymkund {n} AB", "", "Anna", f"Test{n}", f"anna.test{n}@volym{n}.example"
            ),
        }
        for n in range(2_500)
    ]
    for chunk, first in enumerate(range(0, len(table), 500)):
        response = await stage(
            client, org, created["id"], src["id"], table[first : first + 500], chunk=chunk
        )
        assert response.status_code == 200, response.text
    batch_id = str(created["id"])
    async with system_tx(db, org.id, source="import") as conn:
        await planner.plan(conn, org.id, created["id"])
    assert (await start(client, org, batch_id)).status_code == 202

    began = time.perf_counter()
    result = await run_job(db, org, batch_id)
    elapsed = time.perf_counter() - began

    assert result["committed"] == 5_000 and result["failed"] == 0
    assert elapsed < 120, f"{elapsed:.1f} s"


async def test_new_companies_get_the_batch_lead_source(
    db: Database,
    client: httpx.AsyncClient,
    app_conn: AppConnection,
    owner_conn: AppConnection,
    queue: FakeQueue,
) -> None:
    """ "Leadkälla för nya företag" (#274): e.g. OpenOutreach's lead lists, which carry no
    Källa column, still count under their source in the funnel widgets (#98)."""
    org = await _seeded(owner_conn, db, "Leadkälla AB", "sales_b2b")
    await as_user(app_conn, client, org.admin)
    response = await client.post(
        f"/api/o/{org.slug}/field-options",
        json={"object_type": "company", "field_key": "lead_source", "label": "OpenOutreach"},
    )
    assert response.status_code == 201, response.text
    option = response.json()["option"]["value"]

    await as_user(app_conn, client, org.member)
    batch_id = await staged_batch(
        client, org, [{"row": 2, "cells": cells("Ny Lead AB", "", "Eva", "Lund")}]
    )
    url = f"{base(org)}/{batch_id}"
    refused = await client.patch(url, json={"options": {"new_company_lead_source": "finns-ej"}})
    assert refused.status_code == 422, refused.text
    response = await client.patch(url, json={"options": {"new_company_lead_source": option}})
    assert response.status_code == 200, response.text
    assert response.json()["batch"]["options"]["new_company_lead_source"] == option

    await analyze(client, org, batch_id)
    assert (await start(client, org, batch_id, confirm_updates=True)).status_code == 202
    await run_job(db, org, batch_id)
    [company] = await fetch(
        owner_conn, org, "select lead_source from companies where name = 'Ny Lead AB'"
    )
    assert company["lead_source"] == option

    # "" clears it again.
    other = await staged_batch(
        client, org, [{"row": 2, "cells": cells("Utan Källa AB", "", "Per", "Holm")}]
    )
    response = await client.patch(
        f"{base(org)}/{other}", json={"options": {"new_company_lead_source": option}}
    )
    response = await client.patch(
        f"{base(org)}/{other}", json={"options": {"new_company_lead_source": ""}}
    )
    assert response.json()["batch"]["options"]["new_company_lead_source"] is None
