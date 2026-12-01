"""Merging companies and contacts and undoing it (#62)."""

from typing import Any

import httpx
import pytest

from crm.domain.org_number import check_digit
from crm.merge import registry
from integration.conftest import AppConnection
from integration.kunder.test_duplicates import Seeded, seeded  # noqa: F401 - fixture
from integration.kunder.test_notes import doc
from integration.tenancy import in_context
from integration.test_members import Org, as_user

pytestmark = pytest.mark.integration


def _org_number(base: str) -> str:
    return f"{base[:6]}-{base[6:]}{check_digit(base)}"


ORG_A = _org_number("462000881")
ORG_B = _org_number("462000882")


async def _company(client: httpx.AsyncClient, org: Org, **values: Any) -> dict[str, Any]:
    response = await client.post(f"/api/o/{org.slug}/companies", json=values)
    if response.status_code == 409 and response.json()["error"]["code"] == "duplicate_candidates":
        seen = [c["id"] for c in response.json()["error"]["candidates"]]
        response = await client.post(
            f"/api/o/{org.slug}/companies", json={**values, "acknowledged_duplicate_ids": seen}
        )
    assert response.status_code == 201, response.text
    return response.json()["company"]


async def _person(client: httpx.AsyncClient, org: Org, **values: Any) -> dict[str, Any]:
    response = await client.post(f"/api/o/{org.slug}/people", json=values)
    if response.status_code == 409 and response.json()["error"]["code"] == "duplicate_candidates":
        seen = [c["id"] for c in response.json()["error"]["candidates"]]
        response = await client.post(
            f"/api/o/{org.slug}/people", json={**values, "acknowledged_duplicate_ids": seen}
        )
    assert response.status_code == 201, response.text
    return response.json()["person"]


async def _get(client: httpx.AsyncClient, org: Org, path: str) -> dict[str, Any]:
    response = await client.get(f"/api/o/{org.slug}/{path}")
    assert response.status_code == 200, response.text
    return response.json()


async def _merge(
    client: httpx.AsyncClient,
    org: Org,
    entity_type: str,
    survivor: dict[str, Any],
    merged: dict[str, Any],
    **extra: Any,
) -> httpx.Response:
    return await client.post(
        f"/api/o/{org.slug}/merge",
        json={
            "entity_type": entity_type,
            "survivor_id": survivor["id"],
            "merged_id": merged["id"],
            "expected_updated_at": {
                survivor["id"]: survivor["updated_at"],
                merged["id"]: merged["updated_at"],
            },
            **extra,
        },
    )


async def test_company_merge_moves_everything_and_undo_restores_it(
    client: httpx.AsyncClient,
    app_conn: AppConnection,
    seeded: Seeded,  # noqa: F811
) -> None:
    org = await seeded("Sammanslagning AB")
    await as_user(app_conn, client, org.member)
    survivor = await _company(client, org, name="Exempel Grossisten AB", org_number=ORG_A)
    merged = await _company(
        client, org, name="Exempel Grossisten i Malmö AB", phone="070-174 06 10", city="Malmö"
    )
    contact = await _person(client, org, first_name="Johan", last_name="Exempelsson",
                            company_id=merged["id"])  # fmt: skip
    both = await client.post(
        f"/api/o/{org.slug}/notes",
        json={"body": doc("Båda"), "links": [{"entity_type": "company", "id": merged["id"]},
                                            {"entity_type": "company", "id": survivor["id"]}]},
    )  # fmt: skip
    only = await client.post(
        f"/api/o/{org.slug}/notes",
        json={"body": doc("Bara Malmö"), "links": [{"entity_type": "company", "id": merged["id"]}]},
    )
    assert both.status_code == 201 and only.status_code == 201, (both.text, only.text)
    favorite = await client.post(
        f"/api/o/{org.slug}/favorites", json={"target_type": "company", "target_id": merged["id"]}
    )
    assert favorite.status_code in (200, 201), favorite.text

    preview = await client.get(
        f"/api/o/{org.slug}/merge/preview/company/{survivor['id']}/{merged['id']}"
    )
    assert preview.status_code == 200, preview.text
    body = preview.json()
    assert body["default_survivor_id"] == merged["id"]  # more relations
    assert body["impact"][merged["id"]]["people.company_id"] == 1
    assert body["impact"][merged["id"]]["note_links.company_id"] == 2
    assert {"name", "phone", "city", "org_number"} <= set(body["differing_fields"])

    response = await _merge(client, org, "company", survivor, merged, field_choices={})
    assert response.status_code == 200, response.text
    operation_id = response.json()["operation_id"]

    after = (await _get(client, org, f"companies/{survivor['id']}"))["company"]
    assert after["name"] == "Exempel Grossisten AB"
    assert after["org_number"] == survivor["org_number"]
    # Empty on the survivor: taken from the merged record.
    assert (after["phone"], after["city"]) == (merged["phone"], "Malmö")
    gone = await _get(client, org, f"companies/{merged['id']}")
    assert gone["redirect_to"] == survivor["id"]
    assert (await _get(client, org, f"people/{contact['id']}"))["person"]["company_id"] == (
        survivor["id"]
    )
    notes = (await _get(client, org, f"notes?company_id={survivor['id']}"))["notes"]
    assert len(notes) == 2
    favorites = (await _get(client, org, "favorites"))["favorites"]
    assert [f["target_id"] for f in favorites if f["target_type"] == "company"] == [survivor["id"]]
    timeline = await _get(client, org, f"timeline/company/{survivor['id']}?kinds=history")
    assert any(
        i["payload"].get("merged_from", {}).get("id") == merged["id"] for i in timeline["items"]
    )
    # In the Papperskorg as merged; it comes back by undoing the merge, not by restore.
    trash = (await _get(client, org, "trash"))["items"]
    [row] = [i for i in trash if i["id"] == merged["id"]]
    assert row["merged_into_id"] == survivor["id"]
    restore = await client.post(
        f"/api/o/{org.slug}/records/company/restore", json={"ids": [merged["id"]]}
    )
    assert (restore.status_code, restore.json()["error"]["code"]) == (409, "merged")
    # Not offered as a duplicate any more.
    candidates = await _get(client, org, "duplicates/company?name=Exempel+Grossisten+i+Malmö+AB")
    assert merged["id"] not in [c["id"] for c in candidates["candidates"]]

    # A change after the merge stays; a contact added after the merge stays on the survivor.
    later = await _person(client, org, first_name="Ny", last_name="Kontakt",
                          company_id=survivor["id"])  # fmt: skip

    plan = await _get(client, org, f"merge/{operation_id}/undo-preview")
    assert plan["relations_back"]["people"] == 1
    undo = await client.post(f"/api/o/{org.slug}/merge/{operation_id}/undo")
    assert undo.status_code == 200, undo.text

    back = await _get(client, org, f"companies/{merged['id']}")
    assert "redirect_to" not in back
    assert back["company"]["deleted_at"] is None
    assert back["company"]["phone"] == merged["phone"]
    reverted = (await _get(client, org, f"companies/{survivor['id']}"))["company"]
    assert (reverted["phone"], reverted["city"]) == (None, None)
    assert (await _get(client, org, f"people/{contact['id']}"))["person"]["company_id"] == (
        merged["id"]
    )
    assert (await _get(client, org, f"people/{later['id']}"))["person"]["company_id"] == (
        survivor["id"]
    )
    assert len((await _get(client, org, f"notes?company_id={merged['id']}"))["notes"]) == 2
    assert len((await _get(client, org, f"notes?company_id={survivor['id']}"))["notes"]) == 1
    favorites = (await _get(client, org, "favorites"))["favorites"]
    assert [f["target_id"] for f in favorites if f["target_type"] == "company"] == [merged["id"]]

    again = await client.post(f"/api/o/{org.slug}/merge/{operation_id}/undo")
    assert (again.status_code, again.json()["error"]["code"]) == (409, "merge_already_undone")


async def test_company_merge_refusals(
    client: httpx.AsyncClient,
    app_conn: AppConnection,
    seeded: Seeded,  # noqa: F811
) -> None:
    org = await seeded("Vägrade AB")
    await as_user(app_conn, client, org.member)
    one = await _company(client, org, name="Exempel Ett AB", org_number=ORG_A)
    two = await _company(client, org, name="Exempel Två AB", org_number=ORG_B)
    three = await _company(client, org, name="Exempel Tre AB")

    same = await _merge(client, org, "company", one, one)
    assert same.status_code == 422
    stale = await _merge(client, org, "company", one, {**two, "updated_at": one["updated_at"]})
    assert (stale.status_code, stale.json()["error"]["code"]) == (409, "stale_write")
    different = await _merge(client, org, "company", one, two)
    assert (different.status_code, different.json()["error"]["code"]) == (
        409,
        "different_org_numbers",
    )
    bad_field = await _merge(client, org, "company", one, three, field_choices={"id": "merged"})
    assert bad_field.status_code == 422

    await as_user(app_conn, client, org.reader)
    assert (await _merge(client, org, "company", one, three)).status_code == 403
    await as_user(app_conn, client, org.member)

    ok = await _merge(
        client, org, "company", one, two, confirm_different_org_numbers=True,
        field_choices={"org_number": "merged"},
    )  # fmt: skip
    assert ok.status_code == 200, ok.text
    first_op = ok.json()["operation_id"]
    assert (await _get(client, org, f"companies/{one['id']}"))["company"]["org_number"] == (
        two["org_number"]
    )
    # The merged record can't be merged again, and a later merge blocks the earlier undo.
    fresh_one = (await _get(client, org, f"companies/{one['id']}"))["company"]
    gone = await _merge(client, org, "company", three, {**two, "updated_at": two["updated_at"]})
    assert gone.status_code == 404
    later = await _merge(client, org, "company", three, fresh_one)
    assert later.status_code == 200, later.text
    blocked = await client.post(f"/api/o/{org.slug}/merge/{first_op}/undo")
    assert (blocked.status_code, blocked.json()["error"]["code"]) == (409, "survivor_merged_later")
    # Chains resolve to the end.
    assert (await _get(client, org, f"companies/{two['id']}"))["redirect_to"] == three["id"]
    undo_later = await client.post(f"/api/o/{org.slug}/merge/{later.json()['operation_id']}/undo")
    assert undo_later.status_code == 200, undo_later.text
    undo_first = await client.post(f"/api/o/{org.slug}/merge/{first_op}/undo")
    assert undo_first.status_code == 200, undo_first.text
    restored = await _get(client, org, f"companies/{two['id']}")
    assert restored["company"]["org_number"] == two["org_number"]
    assert (await _get(client, org, f"companies/{one['id']}"))["company"]["org_number"] == (
        one["org_number"]
    )


async def test_person_merge_unions_addresses_and_keeps_the_opt_out(
    client: httpx.AsyncClient,
    app_conn: AppConnection,
    owner_conn: AppConnection,
    seeded: Seeded,  # noqa: F811
) -> None:
    org = await seeded("Kontakter AB")
    await as_user(app_conn, client, org.member)
    survivor = await _person(client, org, first_name="Johan", last_name="Andersson",
                             emails=[{"email": "johan@example.com"}])  # fmt: skip
    merged = await _person(client, org, first_name="Johan", last_name="Andersson",
                           emails=[{"email": "johan.andersson@example.org"}])  # fmt: skip
    async with in_context(owner_conn, org_id=org.id):
        await owner_conn.execute(
            "update people set do_not_contact = true, objected_at = now() where id = %s",
            (merged["id"],),
        )
    merged = (await _get(client, org, f"people/{merged['id']}"))["person"]

    response = await _merge(client, org, "person", survivor, merged)
    assert response.status_code == 200, response.text
    person = (await _get(client, org, f"people/{survivor['id']}"))["person"]
    addresses = {e["email"]: e["is_primary"] for e in person["emails"]}
    assert addresses == {"johan@example.com": True, "johan.andersson@example.org": False}
    async with in_context(owner_conn, org_id=org.id):
        cur = await owner_conn.execute(
            "select do_not_contact from people where id = %s", (survivor["id"],)
        )
        row = await cur.fetchone()
    assert row is not None and row["do_not_contact"] is True

    undo = await client.post(f"/api/o/{org.slug}/merge/{response.json()['operation_id']}/undo")
    assert undo.status_code == 200, undo.text
    person = (await _get(client, org, f"people/{survivor['id']}"))["person"]
    assert [e["email"] for e in person["emails"]] == ["johan@example.com"]
    back = (await _get(client, org, f"people/{merged['id']}"))["person"]
    assert [(e["email"], e["is_primary"]) for e in back["emails"]] == [
        ("johan.andersson@example.org", True)
    ]


async def test_registry_covers_every_reference(owner_conn: AppConnection) -> None:
    """Every FK to companies/people and every target_type/target_id pair is registered
    (or listed in KEPT), so a later epic cannot add a relation a merge would orphan."""
    cur = await owner_conn.execute(
        """
        select c.conrelid::regclass::text as tbl, a.attname as col,
               c.confrelid::regclass::text as target
        from pg_constraint c
        join lateral unnest(c.conkey) k(n) on true
        join pg_attribute a on a.attrelid = c.conrelid and a.attnum = k.n
        where c.contype = 'f' and c.confrelid in ('companies'::regclass, 'people'::regclass)
          and a.attname <> 'organization_id'
        """
    )
    targets = {"companies": "company", "people": "person"}
    registered = {(r.table, r.column, r.target) for r in registry.all_relations()}
    missing = [
        (row["tbl"], row["col"])
        for row in await cur.fetchall()
        if (row["tbl"], row["col"]) not in registry.KEPT
        and (row["tbl"], row["col"], targets[row["target"]]) not in registered
    ]
    assert missing == [], f"add these to crm.merge.registry: {missing}"

    cur = await owner_conn.execute(
        """
        select t.table_name as tbl, t.column_name as col
        from information_schema.columns t
        where t.table_schema = 'public' and t.column_name like '%%target_type'
        """
    )
    polymorphic = {(r.table, r.type_column) for r in registry.all_relations() if r.type_column}
    unregistered = [
        (row["tbl"], row["col"])
        for row in await cur.fetchall()
        if (row["tbl"], row["col"]) not in polymorphic and (row["tbl"], row["col"]) not in
        registry.KEPT
    ]  # fmt: skip
    assert unregistered == [], f"add these to crm.merge.registry: {unregistered}"


def test_hooks_come_in_pairs() -> None:
    for relation in registry.all_relations():
        assert (relation.on_merge is None) == (relation.on_unmerge is None), relation
    with pytest.raises(registry.RegistryError):

        async def hook(*_: Any) -> list[dict[str, Any]]:
            return []

        registry.register_relation(registry.Relation("x", "y", "company", on_merge=hook))
