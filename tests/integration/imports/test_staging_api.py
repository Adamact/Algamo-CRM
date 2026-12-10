"""Import staging API (#54): batches, sources, chunks, row edits, limits, roles, privacy."""

import logging
import string
from typing import Any

import httpx
import pytest

from crm.domain.org_number import luhn_valid
from crm.imports import limits
from integration.conftest import AppConnection
from integration.tenancy import add_member, create_user, in_context
from integration.test_members import Org, as_user, make_org

pytestmark = pytest.mark.integration

SENTINEL = "ZZ-SENTINEL-4711"
MAPPING = {
    "version": 1,
    "columns": {
        "c1": {"entity": "contact", "field": "full_name"},
        "c2": {"entity": "contact", "field": "phone"},
        "c3": {"entity": "contact", "field": "email"},
        "c4": {"entity": "company", "field": "name"},
        "c5": {"entity": "contact", "field": "description"},
    },
}


def personnummer(template: str = "811218-987?") -> str:
    """Luhn-valid, built at run time (R2: none is stored in the repository)."""
    for digit in string.digits:
        candidate = template.replace("?", digit)
        if luhn_valid(candidate.replace("-", "")):
            return candidate
    raise AssertionError(template)


def base(org: Org) -> str:
    return f"/api/o/{org.slug}/imports"


async def batch(client: httpx.AsyncClient, org: Org, **body: Any) -> dict[str, Any]:
    response = await client.post(base(org), json=body)
    assert response.status_code == 201, response.text
    return response.json()["batch"]


async def source(
    client: httpx.AsyncClient,
    org: Org,
    batch_id: str,
    *,
    sha: str = "c" * 64,
    shape: str = "contacts_with_company",
    mapping: dict[str, Any] | None = MAPPING,
) -> dict[str, Any]:
    response = await client.post(
        f"{base(org)}/{batch_id}/sources",
        json={
            "file_name": "kunder_2024.xlsx",
            "sheet_name": "Blad1",
            "file_size_bytes": 2048,
            "file_sha256": sha,
            "shape": shape,
        },
    )
    assert response.status_code == 201, response.text
    created = response.json()["source"]
    if mapping is not None:
        response = await client.patch(
            f"{base(org)}/{batch_id}/sources/{created['id']}", json={"column_mapping": mapping}
        )
        assert response.status_code == 200, response.text
    return created


async def stage(
    client: httpx.AsyncClient,
    org: Org,
    batch_id: str,
    source_id: str,
    rows: list[dict[str, Any]],
    chunk: int = 0,
) -> httpx.Response:
    return await client.put(
        f"{base(org)}/{batch_id}/sources/{source_id}/rows",
        params={"chunk": chunk},
        json={"rows": rows},
    )


async def rows(client: httpx.AsyncClient, org: Org, batch_id: str, **params: Any) -> list[dict]:
    response = await client.get(f"{base(org)}/{batch_id}/rows", params=params)
    assert response.status_code == 200, response.text
    return response.json()["rows"]


async def audit_actions(owner: AppConnection, org: Org) -> list[str]:
    async with in_context(owner, org_id=org.id):
        cur = await owner.execute(
            "select action from audit_log where organization_id = %s and action like 'import.%%'"
            " order by occurred_at, id",
            (org.id,),
        )
        return [row["action"] for row in await cur.fetchall()]


async def test_stage_normalize_and_restage(
    client: httpx.AsyncClient, app_conn: AppConnection, owner_conn: AppConnection
) -> None:
    org = await make_org(owner_conn, "Import AB")
    await as_user(app_conn, client, org.member)
    created = await batch(client, org)
    assert created["name"].startswith("Import 20") and created["status"] == "draft"
    src = await source(client, org, created["id"])

    response = await stage(
        client,
        org,
        created["id"],
        src["id"],
        [
            {"row": 2, "cells": {"c1": "Anna Berg", "c2": "070-174 06 05", "c4": "Ängsbacka AB"}},
            {"row": 3, "cells": {"c1": "Per Holm", "c3": "fel@"}},
        ],
    )

    assert response.status_code == 200, response.text
    assert response.json()["staged"] == 3
    staged = await rows(client, org, created["id"])
    contact = next(
        r for r in staged if r["source_row_number"] == 2 and r["entity_type"] == "contact"
    )
    assert contact["values"]["phone"] == "+46701740605" and contact["status"] == "valid"
    company = next(r for r in staged if r["entity_type"] == "company")
    assert company["group_key"] == contact["group_key"]
    broken = next(r for r in staged if r["source_row_number"] == 3)
    assert broken["status"] == "error" and broken["issues"][0]["code"] == "invalid_email"

    # Going back to mapping and staging chunk 0 again replaces the source's rows.
    response = await stage(
        client, org, created["id"], src["id"], [{"row": 2, "cells": {"c1": "Ny"}}]
    )
    assert response.json()["staged"] == 1
    assert len(await rows(client, org, created["id"])) == 1
    detail = (await client.get(f"{base(org)}/{created['id']}")).json()
    assert detail["batch"]["counts"]["source_rows"] == 1
    assert [s["id"] for s in detail["sources"]] == [src["id"]]
    assert await audit_actions(owner_conn, org) == ["import.created", "import.source_added"]


async def test_row_edits_are_validated_again(
    client: httpx.AsyncClient, app_conn: AppConnection, owner_conn: AppConnection
) -> None:
    org = await make_org(owner_conn, "Rader AB")
    await as_user(app_conn, client, org.member)
    created = await batch(client, org)
    src = await source(client, org, created["id"], shape="contacts")
    await stage(
        client,
        org,
        created["id"],
        src["id"],
        [{"row": 2, "cells": {"c1": "Per Holm", "c3": "fel@"}}],
    )
    [row] = await rows(client, org, created["id"])
    url = f"{base(org)}/{created['id']}/rows/{row['id']}"

    response = await client.patch(url, json={"values": {"phone": "070-174 06 06"}})
    assert response.json()["row"]["status"] == "error"  # the bad email is still there
    response = await client.patch(url, json={"values": {"email": "också fel"}})
    assert response.json()["row"]["status"] == "error"
    assert response.json()["row"]["issues"][0]["code"] == "invalid_email"

    response = await client.patch(url, json={"values": {"email": "per.holm@example.com"}})
    edited = response.json()["row"]
    assert edited["status"] == "valid"
    assert edited["values"]["email"] == "per.holm@example.com"
    assert edited["values"]["phone"] == "+46701740606"

    response = await client.patch(url, json={"excluded": True})
    assert response.json()["row"]["status"] == "excluded"
    response = await client.patch(url, json={"excluded": False})
    assert response.json()["row"]["status"] == "valid"


async def test_bulk_actions(
    client: httpx.AsyncClient, app_conn: AppConnection, owner_conn: AppConnection
) -> None:
    org = await make_org(owner_conn, "Bulk AB")
    await as_user(app_conn, client, org.member)
    created = await batch(client, org)
    src = await source(client, org, created["id"], shape="contacts")
    await stage(
        client,
        org,
        created["id"],
        src["id"],
        [
            {"row": 2, "cells": {"c1": "Anna Berg", "c3": "fel@"}},
            {"row": 3, "cells": {"c3": "fel@"}},  # nothing else: required_missing stays
        ],
    )
    url = f"{base(org)}/{created['id']}/rows/bulk"

    response = await client.post(url, json={"action": "clear_invalid_optional"})
    assert response.json()["changed"] == 2
    by_number = {r["source_row_number"]: r for r in await rows(client, org, created["id"])}
    assert by_number[2]["status"] == "valid" and by_number[3]["status"] == "error"

    response = await client.post(url, json={"action": "exclude_errors"})
    assert response.json()["changed"] == 1
    assert [r["status"] for r in await rows(client, org, created["id"], status="excluded")] == [
        "excluded"
    ]


async def test_personal_id_column_needs_acknowledgement(
    client: httpx.AsyncClient, app_conn: AppConnection, owner_conn: AppConnection
) -> None:
    org = await make_org(owner_conn, "Pnr AB")
    await as_user(app_conn, client, org.member)
    created = await batch(client, org)
    src = await source(client, org, created["id"], shape="contacts")
    cells = [
        {"row": i + 2, "cells": {"c1": f"Person {i}", "c5": personnummer() if i < 3 else "Kund"}}
        for i in range(10)
    ]

    response = await stage(client, org, created["id"], src["id"], cells)
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "personal_id_column"
    assert response.json()["error"]["column_key"] == "c5"
    assert await rows(client, org, created["id"]) == []

    acknowledge = {
        "options": {
            "personal_id_columns_acknowledged": [{"source_id": src["id"], "column_key": "c5"}]
        }
    }
    # "Importera ändå" is an org admin's decision (#57), not the importing member's.
    response = await client.patch(f"{base(org)}/{created['id']}", json=acknowledge)
    assert response.status_code == 403
    assert "import.personal_id_column_acknowledged" not in await audit_actions(owner_conn, org)

    await as_user(app_conn, client, org.admin)
    response = await client.patch(f"{base(org)}/{created['id']}", json=acknowledge)
    assert response.status_code == 200, response.text
    await as_user(app_conn, client, org.member)
    assert (await stage(client, org, created["id"], src["id"], cells)).status_code == 200
    assert "import.personal_id_column_acknowledged" in await audit_actions(owner_conn, org)


async def test_a_new_mapping_replaces_the_staged_rows(
    client: httpx.AsyncClient, app_conn: AppConnection, owner_conn: AppConnection
) -> None:
    """Going back to "Mappa kolumner" and staging again (#57) replaces the source's rows."""
    org = await make_org(owner_conn, "Ommappning AB")
    await as_user(app_conn, client, org.member)
    created = await batch(client, org)
    src = await source(client, org, created["id"], shape="contacts")
    other = await source(client, org, created["id"], shape="contacts", sha="d" * 64)
    cells = [
        {"row": i + 2, "cells": {"c1": f"Person {i}", "c3": f"p{i}@example.com"}} for i in range(4)
    ]
    assert (await stage(client, org, created["id"], src["id"], cells)).status_code == 200
    assert (await stage(client, org, created["id"], other["id"], cells[:1])).status_code == 200

    remapped = {"version": 1, "columns": {"c1": {"entity": "contact", "field": "full_name"}}}
    response = await client.patch(
        f"{base(org)}/{created['id']}/sources/{src['id']}", json={"column_mapping": remapped}
    )
    assert response.status_code == 200, response.text
    response = await stage(
        client,
        org,
        created["id"],
        src["id"],
        [{"row": r["row"], "cells": {"c1": r["cells"]["c1"]}} for r in cells[:2]],
    )
    assert response.status_code == 200, response.text

    staged = await rows(client, org, created["id"])
    mine = [r for r in staged if r["source_id"] == src["id"]]
    assert sorted(r["source_row_number"] for r in mine) == [2, 3]
    assert all("email" not in r["values"] for r in mine)
    # The other source keeps its row.
    assert [r["source_row_number"] for r in staged if r["source_id"] == other["id"]] == [2]


async def test_limits(
    client: httpx.AsyncClient, app_conn: AppConnection, owner_conn: AppConnection
) -> None:
    org = await make_org(owner_conn, "Gränser AB")
    await as_user(app_conn, client, org.member)
    created = await batch(client, org)
    src = await source(client, org, created["id"], shape="contacts")

    too_many = [
        {"row": i + 2, "cells": {"c1": "A"}} for i in range(limits.MAX_ROWS_PER_REQUEST + 1)
    ]
    response = await stage(client, org, created["id"], src["id"], too_many)
    assert response.status_code == 413
    assert response.json()["error"]["code"] == "import_chunk_too_large"

    big = [{"row": 2, "cells": {"c1": "x" * (limits.MAX_REQUEST_BYTES + 10)}}]
    response = await stage(client, org, created["id"], src["id"], big)
    assert response.status_code == 413
    assert SENTINEL not in response.text

    response = await client.post(
        f"{base(org)}/{created['id']}/sources",
        json={
            "file_name": "a.csv",
            "file_size_bytes": 1,
            "file_sha256": "d" * 64,
            "shape": "companies",
            "row_count": limits.MAX_ROWS_PER_SOURCE + 1,
        },
    )
    assert response.json()["error"]["code"] == "import_source_too_many_rows"

    # The same file and sheet twice.
    response = await client.post(
        f"{base(org)}/{created['id']}/sources",
        json={"file_name": "b.xlsx", "sheet_name": "Blad1", "file_size_bytes": 1,
              "file_sha256": "c" * 64, "shape": "companies"},
    )  # fmt: skip
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "import_source_duplicate"

    for i in range(limits.MAX_SOURCES_PER_BATCH - 1):
        await source(client, org, created["id"], sha=f"{i:064x}", mapping=None)
    response = await client.post(
        f"{base(org)}/{created['id']}/sources",
        json={"file_name": "c.csv", "file_size_bytes": 1, "file_sha256": "e" * 64,
              "shape": "companies"},
    )  # fmt: skip
    assert response.json()["error"]["code"] == "import_too_many_sources"


async def test_errors_and_logs_never_contain_cell_values(
    client: httpx.AsyncClient,
    app_conn: AppConnection,
    owner_conn: AppConnection,
    caplog: pytest.LogCaptureFixture,
) -> None:
    org = await make_org(owner_conn, "Integritet AB")
    await as_user(app_conn, client, org.member)
    created = await batch(client, org)
    src = await source(client, org, created["id"], shape="contacts")
    caplog.set_level(logging.DEBUG)

    # A 422 from validation (row number not an int) next to the sentinel.
    response = await stage(
        client, org, created["id"], src["id"], [{"row": "två", "cells": {"c1": SENTINEL}}]
    )
    assert response.status_code == 422
    assert SENTINEL not in response.text
    response = await stage(
        client,
        org,
        created["id"],
        src["id"],
        [{"row": 2, "cells": {"c1": SENTINEL, "c3": SENTINEL}}],
    )
    assert response.status_code == 200
    [row] = await rows(client, org, created["id"])
    response = await client.patch(
        f"{base(org)}/{created['id']}/rows/{row['id']}", json={"values": {"email": SENTINEL}}
    )
    assert response.status_code == 200
    assert SENTINEL not in caplog.text


async def test_roles_creator_admin_and_reader(
    client: httpx.AsyncClient, app_conn: AppConnection, owner_conn: AppConnection
) -> None:
    org = await make_org(owner_conn, "Roller AB")
    await as_user(app_conn, client, org.member)
    created = await batch(client, org)
    url = f"{base(org)}/{created['id']}"

    other = await make_org(owner_conn, "Annan AB")

    # Another member reads, but may not change the draft.
    colleague = await create_user(owner_conn)
    await add_member(owner_conn, org.id, colleague, role="member")
    await as_user(app_conn, client, colleague)
    assert (await client.get(url)).status_code == 200
    assert (await client.patch(url, json={"name": "Min"})).status_code == 403
    assert (await client.post(f"{url}/cancel")).status_code == 403

    # An org admin may.
    await as_user(app_conn, client, org.admin)
    assert (await client.patch(url, json={"name": "Adminens"})).status_code == 200

    # read_only has no import permission at all.
    await as_user(app_conn, client, org.reader)
    assert (await client.get(base(org))).status_code == 403
    assert (await client.get(url)).status_code == 403
    assert (await client.post(base(org), json={})).status_code == 403

    # And nobody sees another organization's batches.
    await as_user(app_conn, client, other.admin)
    assert (await client.get(f"/api/o/{other.slug}/imports/{created['id']}")).status_code == 404
    assert (await client.get(f"/api/o/{other.slug}/imports")).json()["batches"] == []


async def test_cancel_removes_rows_and_locks_the_batch(
    client: httpx.AsyncClient, app_conn: AppConnection, owner_conn: AppConnection
) -> None:
    org = await make_org(owner_conn, "Avbryt AB")
    await as_user(app_conn, client, org.member)
    created = await batch(client, org)
    src = await source(client, org, created["id"], shape="contacts")
    await stage(client, org, created["id"], src["id"], [{"row": 2, "cells": {"c1": "Anna"}}])

    response = await client.post(f"{base(org)}/{created['id']}/cancel")

    assert response.status_code == 200 and response.json()["batch"]["status"] == "cancelled"
    assert await rows(client, org, created["id"]) == []
    assert "import.cancelled" in await audit_actions(owner_conn, org)
    response = await client.patch(f"{base(org)}/{created['id']}", json={"name": "Igen"})
    assert response.status_code == 409 and response.json()["error"]["code"] == "import_not_editable"


async def test_list_is_newest_first_and_paged(
    client: httpx.AsyncClient, app_conn: AppConnection, owner_conn: AppConnection
) -> None:
    org = await make_org(owner_conn, "Lista AB")
    await as_user(app_conn, client, org.member)
    names = [(await batch(client, org, name=f"Import {i}"))["name"] for i in range(3)]

    first = (await client.get(base(org), params={"limit": 2})).json()
    second = (await client.get(base(org), params={"limit": 2, "before": first["next"]})).json()

    assert [b["name"] for b in first["batches"] + second["batches"]] == list(reversed(names))
    assert second["next"] is None


async def test_removing_a_source_removes_its_rows(
    client: httpx.AsyncClient, app_conn: AppConnection, owner_conn: AppConnection
) -> None:
    org = await make_org(owner_conn, "Källor AB")
    await as_user(app_conn, client, org.member)
    created = await batch(client, org)
    src = await source(client, org, created["id"], shape="contacts")
    await stage(client, org, created["id"], src["id"], [{"row": 2, "cells": {"c1": "Anna"}}])

    response = await client.delete(f"{base(org)}/{created['id']}/sources/{src['id']}")

    assert response.status_code == 204
    detail = (await client.get(f"{base(org)}/{created['id']}")).json()
    assert detail["sources"] == [] and detail["batch"]["counts"]["rows"] == 0
