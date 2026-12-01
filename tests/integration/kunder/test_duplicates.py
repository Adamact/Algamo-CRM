"""Duplicate detection (#42): rules, deleted candidates, acknowledgement, isolation."""

import time
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any

import httpx
import pytest

from crm.core.db import Database
from crm.domain.company_name import normalize_company_name
from crm.domain.org_number import check_digit
from integration.conftest import AppConnection, HarnessDatabase
from integration.kunder.test_deals import _seeded
from integration.tenancy import in_context
from integration.test_members import Org, as_user, make_org
from unit.test_company_name import NAMES

pytestmark = pytest.mark.integration

# A fictional organisationsnummer with its check digit computed here.
_BASE = "462000777"
ORG_NUMBER = f"{_BASE[:6]}-{_BASE[6:]}{check_digit(_BASE)}"


Seeded = Callable[[str], Awaitable[Org]]


@pytest.fixture
async def seeded(
    owner_conn: AppConnection, test_database: HarnessDatabase
) -> AsyncIterator[Seeded]:
    """Organizations with the Kunder defaults (status options and so on)."""
    db = Database(test_database.app_url, max_size=2)
    await db.open()

    async def make(name: str) -> Org:
        return await _seeded(owner_conn, db, name, "sales_b2b")

    try:
        yield make
    finally:
        await db.close()


async def check(client: httpx.AsyncClient, org: Org, entity: str, **params: Any) -> list[dict]:
    response = await client.get(f"/api/o/{org.slug}/duplicates/{entity}", params=params)
    assert response.status_code == 200, response.text
    return response.json()["candidates"]


async def company(client: httpx.AsyncClient, org: Org, **values: Any) -> httpx.Response:
    return await client.post(f"/api/o/{org.slug}/companies", json=values)


async def person(client: httpx.AsyncClient, org: Org, **values: Any) -> httpx.Response:
    return await client.post(f"/api/o/{org.slug}/people", json=values)


async def created(response: httpx.Response, key: str) -> dict[str, Any]:
    assert response.status_code == 201, response.text
    return response.json()[key]


async def test_sql_and_python_normalize_alike(owner_conn: AppConnection) -> None:
    for name in NAMES:
        cur = await owner_conn.execute("select f_normalize_company_name(%s) as n", (name,))
        row = await cur.fetchone()
        assert row is not None
        assert row["n"] == normalize_company_name(name), name


async def test_company_rules(
    client: httpx.AsyncClient,
    app_conn: AppConnection,
    owner_conn: AppConnection,
    seeded: Seeded,
) -> None:
    org = await seeded("Dubbletter AB")
    await as_user(app_conn, client, org.member)
    first = await created(
        await company(
            client, org, name="Exempel Bygg AB", org_number=ORG_NUMBER, domain="exempelbygg.test"
        ),
        "company",
    )

    by_org_number = await check(client, org, "company", org_number=ORG_NUMBER.replace("-", ""))
    by_domain = await check(client, org, "company", website_url="https://www.exempelbygg.test/om")
    by_name = await check(client, org, "company", name="Exempel-Bygg i Sverige")
    by_all = await check(
        client, org, "company", name="EXEMPEL BYGG (publ)", domain="exempelbygg.test"
    )

    assert [(c["id"], c["strength"], c["reasons"]) for c in by_org_number] == [
        (first["id"], "hard", ["org_number"])
    ]
    assert [(c["strength"], c["reasons"]) for c in by_domain] == [("strong", ["domain"])]
    assert [(c["strength"], c["reasons"]) for c in by_name] == [("soft", ["name"])]
    assert by_all[0]["strength"] == "strong" and set(by_all[0]["reasons"]) == {"domain", "name"}
    assert await check(client, org, "company", name="Helt Annat Företag") == []


async def test_free_mail_domains_never_match_companies(
    client: httpx.AsyncClient,
    app_conn: AppConnection,
    owner_conn: AppConnection,
    seeded: Seeded,
) -> None:
    org = await seeded("Gmail AB")
    await as_user(app_conn, client, org.member)
    await created(await company(client, org, name="Enskild Firma", domain="gmail.com"), "company")

    assert await check(client, org, "company", domain="gmail.com") == []


async def test_person_rules(
    client: httpx.AsyncClient,
    app_conn: AppConnection,
    owner_conn: AppConnection,
    seeded: Seeded,
) -> None:
    org = await seeded("Kontakter AB")
    await as_user(app_conn, client, org.member)
    workplace = await created(await company(client, org, name="Växeln AB"), "company")
    anna = await created(
        await person(
            client,
            org,
            first_name="Anna",
            last_name="Berg",
            company_id=workplace["id"],
            phone="08-465 004 00",
            mobile_phone="070-174 06 05",
            emails=[{"email": "anna.berg@exempel.test"}, {"email": "anna@privat.test"}],
        ),
        "person",
    )

    by_email = await check(client, org, "person", email=["ANNA@privat.test"])
    by_mobile = await check(client, org, "person", mobile_phone="+46701740605")
    by_switchboard = await check(client, org, "person", phone="08-46500400")
    by_name = await check(
        client, org, "person", first_name="ånna", last_name="BERG", company_id=workplace["id"]
    )
    by_full_name = await check(client, org, "person", name="Anna Berg")
    other_company = await created(await company(client, org, name="Annat Ställe AB"), "company")
    elsewhere = await check(client, org, "person", name="Anna Berg", company_id=other_company["id"])

    assert [(c["id"], c["strength"]) for c in by_email] == [(anna["id"], "hard")]
    assert [c["strength"] for c in by_mobile] == ["strong"]
    assert [c["strength"] for c in by_switchboard] == ["soft"]
    assert [c["strength"] for c in by_name] == ["soft"]
    assert by_name[0]["company"] == {"id": workplace["id"], "name": "Växeln AB"}
    assert [c["strength"] for c in by_full_name] == ["soft"]
    assert elsewhere == []


async def test_two_contacts_on_one_switchboard_is_only_a_soft_warning(
    client: httpx.AsyncClient,
    app_conn: AppConnection,
    owner_conn: AppConnection,
    seeded: Seeded,
) -> None:
    org = await seeded("Växel AB")
    await as_user(app_conn, client, org.member)
    first = await created(
        await person(client, org, first_name="Per", last_name="Holm", phone="08-465 004 00"),
        "person",
    )

    response = await person(client, org, first_name="Eva", last_name="Lund", phone="08-465 004 00")

    assert response.status_code == 409
    [candidate] = response.json()["error"]["candidates"]
    assert candidate["id"] == first["id"] and candidate["strength"] == "soft"
    response = await person(
        client,
        org,
        first_name="Eva",
        last_name="Lund",
        phone="08-465 004 00",
        acknowledged_duplicate_ids=[first["id"]],
    )
    assert response.status_code == 201


async def test_create_anyway_needs_acknowledgement_and_is_audited(
    client: httpx.AsyncClient,
    app_conn: AppConnection,
    owner_conn: AppConnection,
    seeded: Seeded,
) -> None:
    org = await seeded("Skapa Ändå AB")
    await as_user(app_conn, client, org.member)
    first = await created(
        await company(client, org, name="Ängsbacka Trä AB", domain="angsbacka.test"), "company"
    )

    strong = await company(client, org, name="Ängsbacka Snickeri", domain="angsbacka.test")
    soft = await company(client, org, name="Ängsbacka Trä")
    assert strong.status_code == 409 and soft.status_code == 409
    assert strong.json()["error"]["code"] == "duplicate_candidates"
    assert strong.json()["error"]["candidates"][0]["strength"] == "strong"

    second = await created(
        await company(client, org, name="Ängsbacka Trä", acknowledged_duplicate_ids=[first["id"]]),
        "company",
    )
    async with in_context(owner_conn, org_id=org.id):
        cur = await owner_conn.execute(
            "select target_id, metadata from audit_log where organization_id = %s"
            " and action = 'records.created_despite_duplicate'",
            (org.id,),
        )
        [entry] = await cur.fetchall()
    assert str(entry["target_id"]) == second["id"]
    assert entry["metadata"]["candidate_ids"] == [first["id"]]


async def test_a_deleted_companys_org_number_offers_restore(
    client: httpx.AsyncClient,
    app_conn: AppConnection,
    owner_conn: AppConnection,
    seeded: Seeded,
) -> None:
    org = await seeded("Återställ AB")
    await as_user(app_conn, client, org.member)
    original = await created(
        await company(client, org, name="Gamla Bolaget AB", org_number=ORG_NUMBER), "company"
    )
    url = f"/api/o/{org.slug}/companies/{original['id']}"
    assert (await client.delete(url)).status_code == 204

    response = await company(client, org, name="Nytt Namn AB", org_number=ORG_NUMBER)

    assert response.status_code == 409
    error = response.json()["error"]
    assert error["code"] == "org_number_deleted"
    assert error["restore_candidate_id"] == original["id"]
    [candidate] = error["candidates"]
    assert candidate["deleted"] and candidate["deleted_at"] and candidate["strength"] == "hard"

    # "Återställ och öppna": the original comes back with its history; nothing new.
    assert (await client.post(f"{url}/restore")).status_code == 200
    async with in_context(owner_conn, org_id=org.id):
        cur = await owner_conn.execute(
            "select count(*) as n from companies where organization_id = %s", (org.id,)
        )
        count = await cur.fetchone()
        cur = await owner_conn.execute(
            "select action from record_events where entity_id = %s order by occurred_at, id",
            (original["id"],),
        )
        actions = [row["action"] for row in await cur.fetchall()]
    assert count is not None and count["n"] == 1
    assert "deleted" in actions and actions[-1] == "restored"


async def test_a_deleted_persons_email_offers_restore(
    client: httpx.AsyncClient,
    app_conn: AppConnection,
    owner_conn: AppConnection,
    seeded: Seeded,
) -> None:
    org = await seeded("Epost AB")
    await as_user(app_conn, client, org.member)
    original = await created(
        await person(client, org, first_name="Lisa", emails=[{"email": "lisa@exempel.test"}]),
        "person",
    )
    await client.delete(f"/api/o/{org.slug}/people/{original['id']}")

    response = await person(client, org, first_name="L", emails=[{"email": "LISA@exempel.test"}])

    error = response.json()["error"]
    assert response.status_code == 409 and error["code"] == "email_taken_deleted"
    assert error["candidates"][0]["id"] == original["id"]
    assert error["candidates"][0]["deleted"]


async def test_candidates_never_cross_organizations(
    client: httpx.AsyncClient,
    app_conn: AppConnection,
    owner_conn: AppConnection,
    seeded: Seeded,
) -> None:
    a = await seeded("Isolering A AB")
    b = await seeded("Isolering B AB")
    for org in (a, b):
        await as_user(app_conn, client, org.member)
        await created(
            await company(
                client, org, name="Ängsbacka AB", org_number=ORG_NUMBER, domain="angsbacka.test"
            ),
            "company",
        )
        await created(
            await person(
                client, org, first_name="Åsa", last_name="Öberg",
                mobile_phone="070-174 06 07", emails=[{"email": "asa@angsbacka.test"}],
            ),
            "person",
        )  # fmt: skip

    await as_user(app_conn, client, a.member)
    companies = await check(
        client, a, "company", name="Ängsbacka", org_number=ORG_NUMBER, domain="angsbacka.test"
    )
    people = await check(
        client, a, "person", name="Åsa Öberg", email=["asa@angsbacka.test"],
        mobile_phone="070-174 06 07",
    )  # fmt: skip

    async with in_context(owner_conn, org_id=b.id):
        cur = await owner_conn.execute(
            "select id from companies where organization_id = %s union all"
            " select id from people where organization_id = %s",
            (b.id, b.id),
        )
        b_ids = {str(row["id"]) for row in await cur.fetchall()}
    assert len(companies) == 1 and len(people) == 1
    assert not {c["id"] for c in companies + people} & b_ids


async def test_the_name_query_uses_the_trigram_index_on_10000_companies(
    client: httpx.AsyncClient, app_conn: AppConnection, owner_conn: AppConnection
) -> None:
    org = await make_org(owner_conn, "Volym AB")
    async with in_context(owner_conn, org_id=org.id):
        await owner_conn.execute(
            "insert into companies (organization_id, name, status, owner_user_id)"
            " select %s, 'Företag ' || md5(g::text) || ' AB', 'lead', null"
            " from generate_series(1, 10000) as g",
            (org.id,),
        )
        await owner_conn.execute("analyze company_name_keys")
        # The query of crm_company_name_candidates, as the owner it runs as and with its
        # settings.
        await owner_conn.execute("set local pg_trgm.similarity_threshold = 0.55")
        await owner_conn.execute("set local enable_seqscan = off")
        cur = await owner_conn.execute(
            "explain select company_id from company_name_keys"
            " where organization_id::text = %s::text and name_key %% %s",
            (org.id, "exempel bygg"),
        )
        plan = "\n".join(row["QUERY PLAN"] for row in await cur.fetchall())
    assert "company_name_keys_name_trgm_idx" in plan, plan

    await as_user(app_conn, client, org.member)
    await check(client, org, "company", name="Företag")  # warm up
    started = time.perf_counter()
    await check(client, org, "company", name="Exempel Bygg AB", domain="exempelbygg.test")
    assert time.perf_counter() - started < 0.5  # the whole request; the query is far below
    async with in_context(owner_conn, org_id=org.id):
        started = time.perf_counter()
        await owner_conn.execute(
            "select * from crm_company_name_candidates('exempel bygg', 0.55, 20)"
        )
        assert time.perf_counter() - started < 0.1
