"""The record table's list endpoint (#38): isolation, sorting, search, every filter
operator, keyset paging and speed. All data is fictional (R2); phone numbers come from
PTS's series for fiction."""

import json
import time
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

import httpx
import pytest

from crm.core import clock
from crm.core.db import Database
from crm.domain.org_number import check_digit
from crm.kunder.templates import seed_kunder_defaults
from crm.records import filters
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
    a = await make_org(owner_conn, "Lista A AB")
    b = await make_org(owner_conn, "Lista B AB")
    db = Database(test_database.app_url, max_size=1)
    await db.open()
    try:
        for org in (a, b):
            async with system_tx(db, org.id) as conn:
                await seed_kunder_defaults(conn, org.id, "sales_b2b")
    finally:
        await db.close()
    yield World(a, b)


async def rows(
    client: httpx.AsyncClient, org: Org, entity: str = "company", **params: Any
) -> httpx.Response:
    if "filters" in params:
        params["filters"] = json.dumps(params["filters"])
    return await client.get(f"/api/o/{org.slug}/records/{entity}", params=params)


def names(response: httpx.Response) -> list[str]:
    assert response.status_code == 200, response.text
    return [r.get("name") or r.get("display_name") for r in response.json()["rows"]]


async def company(owner: AppConnection, org: Org, name: str, **values: Any) -> uuid.UUID:
    columns = {"organization_id": org.id, "name": name, "status": "lead", **values}
    async with in_context(owner, org_id=org.id):
        cur = await owner.execute(
            f"insert into companies ({', '.join(columns)}) values"  # noqa: S608 - test data
            f" ({', '.join(['%s'] * len(columns))}) returning id",
            list(columns.values()),
        )
        row = await cur.fetchone()
    assert row is not None
    record: uuid.UUID = row["id"]
    return record


async def test_only_the_active_orgs_rows_even_with_identical_names(
    client: httpx.AsyncClient, owner_conn: AppConnection, app_conn: AppConnection, world: World
) -> None:
    mine = await company(owner_conn, world.a, "Ängsbacka AB")
    theirs = await company(owner_conn, world.b, "Ängsbacka AB")
    await as_user(app_conn, client, world.a.member)

    listed = await rows(client, world.a)
    by_their_id = await rows(
        client,
        world.a,
        "person",
        filters=[{"field": "company_id", "op": "is", "value": str(theirs)}],
    )
    by_their_user = await rows(
        client,
        world.a,
        filters=[{"field": "owner_user_id", "op": "is", "value": str(world.b.member)}],
    )

    assert [r["id"] for r in listed.json()["rows"]] == [str(mine)]
    assert by_their_id.json()["rows"] == [] and by_their_user.json()["rows"] == []


async def test_swedish_sort_order_and_relation_sort(
    client: httpx.AsyncClient, owner_conn: AppConnection, app_conn: AppConnection, world: World
) -> None:
    for name in ("Örebro Bygg AB", "Älvsby AB", "Zeta AB", "Åkesson AB", "Alfa AB"):
        await company(owner_conn, world.a, name)
    await as_user(app_conn, client, world.a.reader)

    ascending = await rows(client, world.a, sort="name:asc")
    descending = await rows(client, world.a, sort="name:desc")

    expected = ["Alfa AB", "Zeta AB", "Åkesson AB", "Älvsby AB", "Örebro Bygg AB"]
    assert names(ascending) == expected
    assert names(descending) == expected[::-1]


async def test_search_accents_org_numbers_phones_and_literal_wildcards(
    client: httpx.AsyncClient, owner_conn: AppConnection, app_conn: AppConnection, world: World
) -> None:
    nine = "462000123"
    org_number = nine + check_digit(nine)
    await company(owner_conn, world.a, "Örebro Bygg AB", org_number=org_number)
    await company(owner_conn, world.a, "100% Rabatt_AB")
    await company(owner_conn, world.a, "O'Brien Handel AB")
    await company(owner_conn, world.a, "Annat AB")
    async with in_context(owner_conn, org_id=world.a.id):
        await owner_conn.execute(
            "insert into people (organization_id, first_name, outreach_status, mobile_phone)"
            " values (%s, 'Mobil', 'not_contacted', '+46701740642')",
            (world.a.id,),
        )
    await as_user(app_conn, client, world.a.member)

    assert names(await rows(client, world.a, search="orebro")) == ["Örebro Bygg AB"]
    dashed = f"{org_number[:6]}-{org_number[6:]}"
    assert names(await rows(client, world.a, search=dashed)) == ["Örebro Bygg AB"]
    assert names(await rows(client, world.a, search=org_number)) == ["Örebro Bygg AB"]
    assert names(await rows(client, world.a, "person", search="070 174 06")) == ["Mobil"]
    assert names(await rows(client, world.a, search="100%")) == ["100% Rabatt_AB"]
    assert names(await rows(client, world.a, search="t_a")) == ["100% Rabatt_AB"]
    assert names(await rows(client, world.a, search="o'brien")) == ["O'Brien Handel AB"]
    assert names(
        await rows(client, world.a, filters=[{"field": "name", "op": "contains", "value": "%"}])
    ) == ["100% Rabatt_AB"]


@pytest.mark.parametrize(
    ("params", "reason"),
    [
        ({"sort": "hemligt:asc"}, "invalid_sort"),
        ({"sort": "name:upp"}, "invalid_sort"),
        ({"sort": "description:asc"}, "invalid_sort"),
        ({"filters": [{"field": "hemligt", "op": "is", "value": "x"}]}, "invalid_filter"),
        ({"filters": [{"field": "name", "op": "gt", "value": 3}]}, "invalid_filter"),
        ({"filters": [{"field": "status", "op": "any_of", "value": "lead"}]}, "invalid_filter"),
        ({"filters": [{"field": "created_at", "op": "is", "value": "igår"}]}, "invalid_filter"),
        ({"filters": [{"field": "name", "op": "empty", "value": "x"}]}, "invalid_filter"),
        ({"filters": "inte json"}, "invalid_filter"),
        ({"cursor": "trasig"}, "invalid_cursor"),
    ],
)
async def test_unknown_fields_and_mismatches_are_400(
    client: httpx.AsyncClient, app_conn: AppConnection, world: World, params: dict, reason: str
) -> None:
    await as_user(app_conn, client, world.a.member)
    if params.get("filters") == "inte json":
        response = await client.get(f"/api/o/{world.a.slug}/records/company?filters=inte%20json")
    else:
        response = await rows(client, world.a, **params)

    assert (response.status_code, response.json()["error"]["code"]) == (400, reason)


async def test_every_operator_for_every_type(
    client: httpx.AsyncClient, owner_conn: AppConnection, app_conn: AppConnection, world: World
) -> None:
    org = world.a
    one = await company(
        owner_conn, org, "Ett AB", industry="wholesale", city="Malmö", owner_user_id=org.member,
        created_at=datetime(2026, 11, 20, 10, tzinfo=UTC),
    )  # fmt: skip
    two = await company(
        owner_conn, org, "Två AB", industry="construction", owner_user_id=org.reader,
        created_at=datetime(2026, 11, 30, 10, tzinfo=UTC),
    )  # fmt: skip
    await company(owner_conn, org, "Tre AB", created_at=datetime(2026, 12, 5, tzinfo=UTC))
    async with in_context(owner_conn, org_id=org.id):
        cur = await owner_conn.execute(
            "insert into tags (organization_id, name) values (%s, 'Grossist') returning id",
            (org.id,),
        )
        tag = (await cur.fetchone() or {})["id"]
        await owner_conn.execute(
            "insert into company_tags (organization_id, company_id, tag_id) values (%s, %s, %s)",
            (org.id, one, tag),
        )
        cur = await owner_conn.execute(
            "select p.id as pipeline, s.id as stage from pipelines p join pipeline_stages s"
            " on s.pipeline_id = p.id where p.organization_id = %s and s.key = 'new_lead'",
            (org.id,),
        )
        ids = await cur.fetchone()
        assert ids is not None
        for name, amount, probability, company_id in (
            ("Stor", 1_000_000, 80, one),
            ("Liten", 99_000, None, two),
            ("Tom", None, 10, None),
        ):
            await owner_conn.execute(
                "insert into deals (organization_id, name, pipeline_id, stage_id, currency,"
                " position, amount_minor, probability, company_id)"
                " values (%s, %s, %s, %s, 'SEK', %s, %s, %s, %s)",
                (org.id, name, ids["pipeline"], ids["stage"], f"a{len(name)}", amount,
                 probability, company_id),
            )  # fmt: skip
    await as_user(app_conn, client, org.member)

    async def check(
        field: str, op: str, value: Any, expected: set[str], entity: str = "company"
    ) -> None:
        response = await rows(
            client, org, entity, filters=[{"field": field, "op": op, "value": value}]
        )
        assert set(names(response)) == expected, (field, op, value)

    frozen = datetime(2026, 12, 1, 12, tzinfo=UTC)
    with clock.freeze(frozen):
        # text
        await check("city", "contains", "MALMO", {"Ett AB"})
        await check("city", "not_contains", "malmö", {"Två AB", "Tre AB"})
        await check("name", "is", "två ab", {"Två AB"})
        await check("city", "empty", None, {"Två AB", "Tre AB"})
        await check("city", "not_empty", None, {"Ett AB"})
        # select
        await check("industry", "any_of", ["wholesale", "construction"], {"Ett AB", "Två AB"})
        await check("industry", "none_of", ["wholesale"], {"Två AB", "Tre AB"})
        await check("industry", "empty", None, {"Tre AB"})
        await check("industry", "not_empty", None, {"Ett AB", "Två AB"})
        # tags
        await check("tags", "any_of", [str(tag)], {"Ett AB"})
        await check("tags", "none_of", [str(tag)], {"Två AB", "Tre AB"})
        await check("tags", "empty", None, {"Två AB", "Tre AB"})
        await check("tags", "not_empty", None, {"Ett AB"})
        # number (öre and percent)
        await check("amount_minor", "eq", 99_000, {"Liten"}, "deal")
        await check("amount_minor", "ne", 99_000, {"Stor", "Tom"}, "deal")
        await check("amount_minor", "gt", 99_000, {"Stor"}, "deal")
        await check("amount_minor", "gte", 99_000, {"Stor", "Liten"}, "deal")
        await check("amount_minor", "lt", 1_000_000, {"Liten"}, "deal")
        await check("amount_minor", "lte", 1_000_000, {"Stor", "Liten"}, "deal")
        await check("amount_minor", "empty", None, {"Tom"}, "deal")
        await check("probability", "gte", 50, {"Stor"}, "deal")
        # date (created_at in Stockholm days; today is 2026-12-01)
        await check("created_at", "is", "2026-11-30", {"Två AB"})
        await check("created_at", "before", "2026-11-30", {"Ett AB"})
        await check("created_at", "after", "2026-11-30", {"Tre AB"})
        await check("created_at", "today", None, set())
        await check("created_at", "last_days", 7, {"Två AB"})
        await check("created_at", "next_days", 7, {"Tre AB"})
        await check("updated_at", "empty", None, set())
        # user
        await check("owner_user_id", "is", str(org.member), {"Ett AB"})
        await check("owner_user_id", "me", None, {"Ett AB"})
        await check("owner_user_id", "empty", None, {"Tre AB"})
        await check("owner_user_id", "inactive", None, {"Två AB"})  # the Läsare
        # relation
        await check("company_id", "is", str(one), {"Stor"}, "deal")
        await check("company_id", "empty", None, {"Tom"}, "deal")


async def test_me_depends_on_the_viewer(
    client: httpx.AsyncClient, owner_conn: AppConnection, app_conn: AppConnection, world: World
) -> None:
    await company(owner_conn, world.a, "Medlemmens AB", owner_user_id=world.a.member)
    await company(owner_conn, world.a, "Adminens AB", owner_user_id=world.a.admin)
    url_filters = [{"field": "owner_user_id", "op": "me"}]

    await as_user(app_conn, client, world.a.member)
    member_sees = names(await rows(client, world.a, filters=url_filters))
    await as_user(app_conn, client, world.a.admin)
    admin_sees = names(await rows(client, world.a, filters=url_filters))

    assert (member_sees, admin_sees) == (["Medlemmens AB"], ["Adminens AB"])


def _utc(*parts: int) -> datetime:
    return datetime(*parts, tzinfo=UTC)  # type: ignore[misc]


@pytest.mark.parametrize(
    ("now", "created", "matches"),
    [
        # 00:30 in Stockholm on the DST night is still 2027-03-27 in UTC.
        (_utc(2027, 3, 27, 23, 30), _utc(2027, 3, 27, 23, 15), True),
        (_utc(2027, 3, 27, 23, 30), _utc(2027, 3, 27, 22, 50), False),
        # After the clocks go forward (02:00 -> 03:00) Stockholm is UTC+2.
        (_utc(2027, 3, 28, 22, 30), _utc(2027, 3, 28, 21, 59), False),
        (_utc(2027, 3, 28, 21, 30), _utc(2027, 3, 28, 21, 59), True),
    ],
)
async def test_today_is_the_stockholm_date(
    client: httpx.AsyncClient,
    owner_conn: AppConnection,
    app_conn: AppConnection,
    world: World,
    now: datetime,
    created: datetime,
    matches: bool,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await company(owner_conn, world.a, "Midnatt AB", created_at=created)
    await as_user(app_conn, client, world.a.member)
    # Only the filter's "now" moves (freezing the whole clock would expire the session);
    # the date is taken in the org's zone exactly as crm.core.clock.today does.
    monkeypatch.setattr(
        filters, "clock", SimpleNamespace(today=lambda zone: now.astimezone(zone).date())
    )

    found = names(await rows(client, world.a, filters=[{"field": "created_at", "op": "today"}]))

    assert found == (["Midnatt AB"] if matches else [])


async def test_keyset_pages_have_no_duplicates_or_gaps(
    client: httpx.AsyncClient, owner_conn: AppConnection, app_conn: AppConnection, world: World
) -> None:
    async with in_context(owner_conn, org_id=world.a.id):
        await owner_conn.execute(
            "insert into companies (organization_id, name, status, city)"
            " select %s, 'Exempel AB', 'lead', case when g %% 3 = 0 then null else 'Umeå' end"
            " from generate_series(1, 120) g",
            (world.a.id,),
        )
    await as_user(app_conn, client, world.a.member)

    for sort in ("name:asc", "city:desc,name:asc", "created_at:asc"):
        seen: list[str] = []
        cursor = None
        while True:
            response = await rows(
                client, world.a, sort=sort, limit=50, **({"cursor": cursor} if cursor else {})
            )
            body = response.json()
            seen += [r["id"] for r in body["rows"]]
            cursor = body["next_cursor"]
            if cursor is None:
                break
        assert body["total_count"] == 120
        assert len(seen) == len(set(seen)) == 120, sort


async def test_the_first_page_of_5000_companies_is_fast(
    client: httpx.AsyncClient, owner_conn: AppConnection, app_conn: AppConnection, world: World
) -> None:
    async with in_context(owner_conn, org_id=world.a.id):
        await owner_conn.execute(
            "insert into companies (organization_id, name, status, city)"
            " select %s, 'Exempelbolag ' || g || ' AB', 'lead', 'Västerås'"
            " from generate_series(1, 5000) g",
            (world.a.id,),
        )
        await owner_conn.execute("analyze companies")
    await as_user(app_conn, client, world.a.member)
    await rows(client, world.a)  # warm up

    # The best of five: the suite runs in parallel, so a single timing is noisy.
    timings = []
    for _ in range(5):
        started = time.perf_counter()
        response = await rows(client, world.a, sort="name:asc", search="exempelbolag 4")
        timings.append(time.perf_counter() - started)

    assert response.json()["total_count"] > 0
    assert min(timings) < 0.5, timings
