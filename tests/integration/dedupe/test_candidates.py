"""The Dubbletter page's pairs (#63): reasons, exclusions, dismissals, isolation and the
person name key's parity with Python. All data is fictional (R2)."""

import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any

import httpx
import pytest

from crm.core.db import Database
from crm.kunder.templates import seed_kunder_defaults
from crm.normalize.names import person_name_key
from crm.tenant.tx import system_tx
from integration.conftest import AppConnection, HarnessDatabase
from integration.tenancy import in_context
from integration.test_members import Org, as_user, make_org

pytestmark = pytest.mark.integration


@dataclass(frozen=True)
class World:
    a: Org
    b: Org


@pytest.fixture
async def world(owner_conn: AppConnection, test_database: HarnessDatabase) -> AsyncIterator[World]:
    a = await make_org(owner_conn, "Dubbletter A AB")
    b = await make_org(owner_conn, "Dubbletter B AB")
    db = Database(test_database.app_url, max_size=1)
    await db.open()
    try:
        for org in (a, b):
            async with system_tx(db, org.id) as conn:
                await seed_kunder_defaults(conn, org.id, "sales_b2b")
    finally:
        await db.close()
    yield World(a, b)


async def insert(owner: AppConnection, org: Org, table: str, **values: Any) -> uuid.UUID:
    columns = {"organization_id": org.id, **values}
    async with in_context(owner, org_id=org.id):
        cur = await owner.execute(
            f"insert into {table} ({', '.join(columns)}) values"  # noqa: S608 - test data
            f" ({', '.join(['%s'] * len(columns))}) returning id",
            list(columns.values()),
        )
        row = await cur.fetchone()
    assert row is not None
    record: uuid.UUID = row["id"]
    return record


async def company(owner: AppConnection, org: Org, name: str, **values: Any) -> uuid.UUID:
    return await insert(owner, org, "companies", name=name, **{"status": "lead", **values})


async def person(
    owner: AppConnection, org: Org, first: str, last: str, *emails: str, **values: Any
) -> uuid.UUID:
    pid = await insert(
        owner,
        org,
        "people",
        first_name=first,
        last_name=last,
        **{"outreach_status": "not_contacted", **values},
    )
    for i, email in enumerate(emails):
        await insert(owner, org, "person_emails", person_id=pid, email=email, is_primary=i == 0)
    return pid


def by_pair(body: dict[str, Any]) -> dict[frozenset[str], dict[str, Any]]:
    return {frozenset((p["a"]["id"], p["b"]["id"])): p for p in body["pairs"]}


def kinds(pair: dict[str, Any]) -> list[str]:
    return sorted(r["kind"] for r in pair["reasons"])


async def pairs(client: httpx.AsyncClient, org: Org, entity: str = "company") -> dict[str, Any]:
    response = await client.get(
        f"/api/o/{org.slug}/duplicate-pairs", params={"entity_type": entity}
    )
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


async def test_company_pairs_have_the_right_reasons(
    client: httpx.AsyncClient, owner_conn: AppConnection, app_conn: AppConnection, world: World
) -> None:
    same_li = await company(
        owner_conn, world.a, "Norrlands Virke AB", linkedin_url="https://linkedin.example/c/virke"
    )
    same_li_2 = await company(
        owner_conn, world.a, "Virkesbolaget", linkedin_url="https://LinkedIn.example/c/virke"
    )
    grossist = await company(
        owner_conn, world.a, "Exempel Grossisten AB", domain="grossist.example"
    )
    grossist_malmo = await company(
        owner_conn, world.a, "Exempel Grossisten i Malmö AB", domain="grossist.example"
    )
    # Same domain but different org.nr: two companies, not a strong pair.
    await company(
        owner_conn, world.a, "Alfa Konsult", domain="konsult.example", org_number="5560000001"
    )
    await company(
        owner_conn, world.a, "Beta Rådgivning", domain="konsult.example", org_number="5560000019"
    )
    # A free-mail domain never pairs companies.
    await company(owner_conn, world.a, "Kalles Cykel", domain="gmail.com")
    await company(owner_conn, world.a, "Fiskeboden", domain="gmail.com")
    # Deleted and merged records never pair.
    await company(owner_conn, world.a, "Norrlands Virke", deleted_at="2026-12-01T00:00:00Z")
    await as_user(app_conn, client, world.a.member)

    body = await pairs(client, world.a)
    found = by_pair(body)
    li_pair = found[frozenset((str(same_li), str(same_li_2)))]
    assert kinds(li_pair) == ["linkedin_url"]
    assert li_pair["strength"] == "strong"
    grossist_pair = found[frozenset((str(grossist), str(grossist_malmo)))]
    assert kinds(grossist_pair) == ["domain", "name"]
    name_reason = next(r for r in grossist_pair["reasons"] if r["kind"] == "name")
    assert 0.55 <= name_reason["score"] <= 1
    names = {frozenset((p["a"]["name"], p["b"]["name"])) for p in body["pairs"]}
    assert frozenset(("Alfa Konsult", "Beta Rådgivning")) not in names
    assert frozenset(("Kalles Cykel", "Fiskeboden")) not in names
    assert all("deleted" not in kinds(p) for p in body["pairs"])
    assert not any(p["a"]["deleted"] or p["b"]["deleted"] for p in body["pairs"])
    # Strong first.
    strengths = [p["strength"] for p in body["pairs"]]
    assert strengths == sorted(strengths, key=lambda s: s != "strong")
    assert body["total"] == len(body["pairs"])

    counts = await client.get(f"/api/o/{world.a.slug}/duplicate-pairs/counts")
    assert counts.json()["counts"]["company"] == body["total"]


async def test_contact_pairs_by_phone_and_alike_name(
    client: httpx.AsyncClient, owner_conn: AppConnection, app_conn: AppConnection, world: World
) -> None:
    anna = await person(
        owner_conn, world.a, "Anna", "Berg", "anna.berg@example.com", mobile_phone="+46701740605"
    )
    anna_2 = await person(
        owner_conn, world.a, "Annika", "Sjö", "info@example.org", phone="+46701740605"
    )
    asa = await person(owner_conn, world.a, "Åsa", "Öberg")
    asa_2 = await person(owner_conn, world.a, "Asa", "Oberg-Lind")
    await person(owner_conn, world.a, "Erik", "Lund")
    await as_user(app_conn, client, world.a.member)

    found = by_pair(await pairs(client, world.a, "person"))
    assert kinds(found[frozenset((str(anna), str(anna_2)))]) == ["phone"]
    assert "name" in kinds(found[frozenset((str(asa), str(asa_2)))])
    assert all("Erik Lund" not in (p["a"]["name"], p["b"]["name"]) for p in found.values())


async def test_dismissing_hides_a_pair_for_everyone_and_ångra_brings_it_back(
    client: httpx.AsyncClient, owner_conn: AppConnection, app_conn: AppConnection, world: World
) -> None:
    x = await company(owner_conn, world.a, "Exempel Grossisten AB")
    y = await company(owner_conn, world.a, "Exempel Grossisten i Malmö AB")
    key = frozenset((str(x), str(y)))
    # The same pair in org B stays untouched.
    bx = await company(owner_conn, world.b, "Exempel Grossisten AB")
    by = await company(owner_conn, world.b, "Exempel Grossisten i Malmö AB")
    await as_user(app_conn, client, world.a.member)

    response = await client.post(
        f"/api/o/{world.a.slug}/duplicate-pairs/dismissals",
        json={"entity_type": "company", "record_a_id": str(y), "record_b_id": str(x)},
    )
    assert response.status_code == 200, response.text
    dismissal = response.json()["dismissal"]
    again = await client.post(
        f"/api/o/{world.a.slug}/duplicate-pairs/dismissals",
        json={"entity_type": "company", "record_a_id": str(x), "record_b_id": str(y)},
    )
    assert again.json()["dismissal"]["id"] == dismissal["id"]

    await as_user(app_conn, client, world.a.admin)
    assert key not in by_pair(await pairs(client, world.a))
    listed = await client.get(
        f"/api/o/{world.a.slug}/duplicate-pairs/dismissals", params={"entity_type": "company"}
    )
    [shown] = listed.json()["dismissals"]
    assert {shown["a"]["name"], shown["b"]["name"]} == {
        "Exempel Grossisten AB",
        "Exempel Grossisten i Malmö AB",
    }

    revoked = await client.post(
        f"/api/o/{world.a.slug}/duplicate-pairs/dismissals/{dismissal['id']}/revoke"
    )
    assert revoked.status_code == 200
    assert revoked.json()["dismissal"]["revoked_at"] is not None
    assert key in by_pair(await pairs(client, world.a))
    twice = await client.post(
        f"/api/o/{world.a.slug}/duplicate-pairs/dismissals/{dismissal['id']}/revoke"
    )
    assert twice.status_code == 409

    async with in_context(owner_conn, org_id=world.a.id):
        cur = await owner_conn.execute(
            "select action from audit_log where organization_id = %s"
            " and action like 'duplicates.%%' order by occurred_at",
            (world.a.id,),
        )
        actions = [r["action"] for r in await cur.fetchall()]
        cur = await owner_conn.execute(
            "select count(*) as n from duplicate_dismissals where organization_id = %s",
            (world.a.id,),
        )
        row = await cur.fetchone()
    assert actions == ["duplicates.dismissed", "duplicates.dismissal_revoked"]
    assert row is not None and row["n"] == 1  # revoked, never deleted

    await as_user(app_conn, client, world.b.member)
    assert frozenset((str(bx), str(by))) in by_pair(await pairs(client, world.b))


async def test_pairs_never_cross_organizations(
    client: httpx.AsyncClient, owner_conn: AppConnection, app_conn: AppConnection, world: World
) -> None:
    mine = await company(owner_conn, world.a, "Tvillingen AB", domain="tvilling.example")
    theirs = await company(owner_conn, world.b, "Tvillingen AB", domain="tvilling.example")
    await as_user(app_conn, client, world.a.admin)

    body = await pairs(client, world.a)
    ids = {r["id"] for p in body["pairs"] for r in (p["a"], p["b"])}
    assert str(theirs) not in ids
    forged = await client.post(
        f"/api/o/{world.a.slug}/duplicate-pairs/dismissals",
        json={"entity_type": "company", "record_a_id": str(mine), "record_b_id": str(theirs)},
    )
    assert forged.status_code == 404


async def test_readers_see_pairs_but_may_not_dismiss(
    client: httpx.AsyncClient, owner_conn: AppConnection, app_conn: AppConnection, world: World
) -> None:
    x = await company(owner_conn, world.a, "Läsbara AB", domain="lasbara.example")
    y = await company(owner_conn, world.a, "Läsbara Två AB", domain="lasbara.example")
    await as_user(app_conn, client, world.a.reader)
    assert len((await pairs(client, world.a))["pairs"]) == 1
    response = await client.post(
        f"/api/o/{world.a.slug}/duplicate-pairs/dismissals",
        json={"entity_type": "company", "record_a_id": str(x), "record_b_id": str(y)},
    )
    assert response.status_code == 403


async def test_merge_operations_into_a_record(
    client: httpx.AsyncClient, owner_conn: AppConnection, app_conn: AppConnection, world: World
) -> None:
    survivor = await company(owner_conn, world.a, "Huvudposten AB")
    merged = await company(owner_conn, world.a, "Huvudposten i Lund AB")
    await as_user(app_conn, client, world.a.member)
    preview = await client.get(f"/api/o/{world.a.slug}/merge/preview/company/{survivor}/{merged}")
    assert preview.status_code == 200, preview.text
    done = await client.post(
        f"/api/o/{world.a.slug}/merge",
        json={
            "entity_type": "company",
            "survivor_id": str(survivor),
            "merged_id": str(merged),
            "field_choices": {},
            "expected_updated_at": preview.json()["updated_at"],
        },
    )
    assert done.status_code == 200, done.text

    listed = await client.get(f"/api/o/{world.a.slug}/merge/operations/company/{survivor}")
    [operation] = listed.json()["operations"]
    assert operation["merged_name"] == "Huvudposten i Lund AB"
    assert operation["may_undo"] is True
    # Another member may not undo it; the merged record is gone from the pairs.
    await as_user(app_conn, client, world.a.admin)
    listed = await client.get(f"/api/o/{world.a.slug}/merge/operations/company/{survivor}")
    assert listed.json()["operations"][0]["may_undo"] is False
    assert (await pairs(client, world.a))["pairs"] == []


@pytest.mark.parametrize(
    ("first", "last"),
    [
        ("Åsa", "Öberg"),
        ("  åsa ", " ÖBERG-lind "),
        ("Anna-Karin", "Ek"),
        ("José", "Núñez"),
        ("O'Brien", None),
        (None, "Strömqvist"),
        ("Märta", "von Ärlig"),
        ("Zoë", "Ångström"),
        ("", ""),
    ],
)
async def test_the_sql_person_name_key_matches_python(
    owner_conn: AppConnection, first: str | None, last: str | None
) -> None:
    cur = await owner_conn.execute("select f_normalize_person_name(%s, %s) as key", (first, last))
    row = await cur.fetchone()
    assert row is not None
    assert row["key"] == person_name_key(first, last)
