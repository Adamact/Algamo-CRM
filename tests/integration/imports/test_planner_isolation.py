"""The import planner across organizations, and at size (#59). Organization B's
records, email addresses and ignored domains never reach a plan in organization A."""

import time
from collections.abc import AsyncIterator

import httpx
import pytest

from crm.core.db import Database
from crm.domain.org_number import check_digit
from crm.imports import planner
from crm.tenant.tx import system_tx
from integration.conftest import AppConnection, HarnessDatabase
from integration.imports.test_planner import (
    CONTACTS_WITH_COMPANY,
    analyze,
    cells,
    create,
    find,
    staged_batch,
)
from integration.imports.test_staging_api import base, batch, rows, source, stage
from integration.kunder.test_deals import _seeded
from integration.tenancy import in_context
from integration.test_members import as_user

pytestmark = pytest.mark.integration


@pytest.fixture
async def db(test_database: HarnessDatabase) -> AsyncIterator[Database]:
    database = Database(test_database.app_url, max_size=2)
    await database.open()
    try:
        yield database
    finally:
        await database.close()


async def test_another_organizations_records_and_settings_never_match(
    db: Database, client: httpx.AsyncClient, app_conn: AppConnection, owner_conn: AppConnection
) -> None:
    a = await _seeded(owner_conn, db, "Isolering A AB", "sales_b2b")
    b = await _seeded(owner_conn, db, "Isolering B AB", "sales_b2b")

    # B: the same company, the same contact, and grossisten.example as an ignored domain.
    await as_user(app_conn, client, b.admin)
    grossisten = await create(
        client,
        b,
        "companies",
        {
            "name": "Exempel Grossisten AB",
            "org_number": "432101-2348",
            "domain": "grossisten.example",
        },
    )
    asa = await create(
        client,
        b,
        "people",
        {
            "first_name": "Åsa",
            "last_name": "Öberg",
            "emails": [{"email": "asa.oberg@grossisten.example"}],
        },
    )
    response = await client.patch(
        f"/api/o/{b.slug}/settings/sections/dedupe",
        json={"ignored_domains": ["https://Grossisten.example/"]},
    )
    assert response.status_code == 200, response.text
    assert response.json() == {"ignored_domains": ["grossisten.example"]}
    async with in_context(owner_conn, org_id=b.id):
        cur = await owner_conn.execute(
            "select metadata from audit_log where organization_id = %s"
            " and action = 'org.settings_updated'",
            (b.id,),
        )
        assert [row["metadata"]["section"] for row in await cur.fetchall()] == ["dedupe"]

    # A plans the same rows: nothing of B's is found, and B's ignored domain still links
    # A's rows by domain.
    await as_user(app_conn, client, a.member)
    assert (await client.get(f"/api/o/{a.slug}/settings/sections/dedupe")).json() == {
        "ignored_domains": []
    }
    batch_id = await staged_batch(
        client,
        a,
        [
            {
                "row": 2,
                "cells": cells(
                    "Exempel Grossisten AB",
                    "432101-2348",
                    "Åsa",
                    "Öberg",
                    "asa.oberg@grossisten.example",
                ),
            },
            {
                "row": 3,
                "cells": cells("Grossisten Lager", "", "Per", "Ström", "per@grossisten.example"),
            },
        ],
    )
    await analyze(client, a, batch_id)
    staged = await rows(client, a, batch_id)
    assert not [r for r in staged if r["match_record_id"] in (grossisten, asa)]
    assert not [r for r in staged if "company_id" in r["values"]]
    assert find(staged, 2, "company")["planned_action"] == "create"
    assert find(staged, 2, "contact")["planned_action"] == "create"
    lager = find(staged, 3, "company")
    assert (lager["planned_action"], lager["match_reason"]) == ("skip", "in_batch")

    # The rows of A's batch are not B's to plan or override.
    await as_user(app_conn, client, b.member)
    assert (await client.post(f"{base(a)}/{batch_id}/analyze")).status_code == 404
    row = find(staged, 2, "contact")
    response = await client.patch(
        f"{base(b)}/{batch_id}/rows/{row['id']}/action", json={"action": "skip"}
    )
    assert response.status_code == 404
    response = await client.get(f"{base(b)}/{batch_id}/rows/{row['id']}/diff")
    assert response.status_code == 404


async def test_ten_thousand_rows_against_ten_thousand_records(
    db: Database, client: httpx.AsyncClient, app_conn: AppConnection, owner_conn: AppConnection
) -> None:
    """The acceptance target: under 20 s on the CI Postgres container."""
    org = await _seeded(owner_conn, db, "Volym AB", "sales_b2b")
    stems = [f"{55_000_000 + n:09d}" for n in range(10_000)]
    numbers = [stem + check_digit(stem) for stem in stems]
    async with in_context(owner_conn, org_id=org.id), owner_conn.cursor() as cur:
        await cur.executemany(
            "insert into companies (organization_id, name, status, org_number, domain)"
            " values (%s, %s, 'lead', %s, %s)",
            [
                (org.id, f"Volymbolag {n} AB", number, f"volym{n}.example")
                for n, number in enumerate(numbers)
            ],
        )
    await as_user(app_conn, client, org.member)
    created = await batch(client, org)
    src = await source(
        client,
        org,
        created["id"],
        shape="contacts_with_company",
        mapping=CONTACTS_WITH_COMPANY,
    )
    # Half the rows name an existing company by org.nr, half are new companies.
    table = [
        {
            "row": n + 2,
            "cells": cells(
                f"Volymbolag {n} AB",
                numbers[n] if n % 2 == 0 else "",
                "Anna",
                f"Test{n}",
                f"anna.test{n}@{'volym' if n % 2 == 0 else 'ny'}{n}.example",
            ),
        }
        for n in range(10_000)
    ]
    for chunk, start in enumerate(range(0, len(table), 500)):
        response = await stage(
            client, org, created["id"], src["id"], table[start : start + 500], chunk=chunk
        )
        assert response.status_code == 200, response.text

    started = time.perf_counter()
    async with system_tx(db, org.id, source="import") as conn:
        summary = await planner.plan(conn, org.id, created["id"])
    elapsed = time.perf_counter() - started

    assert elapsed < 20, f"{elapsed:.1f} s"
    assert summary["blocked"] == 0
    # Even rows update by org.nr; odd rows' company has no org.nr but the same name as an
    # existing record (weak) and a new domain: created with a warning.
    assert summary["by_action"] == {"update": 5_000, "create": 15_000}
