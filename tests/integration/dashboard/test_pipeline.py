"""Översikt (#97): the KPI tiles and Pipeline per steg against reference SQL, the Ansvarig
and period filters, other currencies, soft-deleted deals, isolation between organizations
and the response time with 5,000 deals."""

import os
import statistics
import time
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest

from crm.core import clock
from crm.core.db import Database
from crm.kunder.templates import seed_kunder_defaults
from crm.seed import runner
from crm.tenant.tx import system_tx
from integration.conftest import AppConnection, HarnessDatabase
from integration.tenancy import in_context, sign_in
from integration.test_members import Org, make_org

pytestmark = pytest.mark.integration

# Monday 2 February 2026, 10:00 in Stockholm: the seed's closed deals (closed on its base
# date, 1 January 2026) are within the board's 90 days.
SEED_NOW = datetime(2026, 2, 2, 9, 0, tzinfo=UTC)
# Tuesday 8 December 2026, 10:00 in Stockholm.
NOW = datetime(2026, 12, 8, 9, 0, tzinfo=UTC)

ANNUALIZED = (
    "case when d.amount_interval = 'monthly' then d.amount_minor * 12 else d.amount_minor end"
)


@pytest.fixture
def frozen() -> Iterator[None]:
    with clock.freeze(NOW):
        yield


async def get(client: httpx.AsyncClient, slug: str, what: str, **params: Any) -> dict[str, Any]:
    response = await client.get(f"/api/o/{slug}/dashboard/{what}", params=params)
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


def by_key(pipeline: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {stage["key"]: stage for stage in pipeline["stages"]}


# --- the fictional seed against reference SQL --------------------------------------------


async def reference_stages(
    owner: AppConnection, org_id: uuid.UUID, owner_user: uuid.UUID | None, now: datetime
) -> dict[str, tuple[int, int, int]]:
    """Per stage of the default pipeline: count, value and weighted value, written out
    independently of crm.dashboard.queries."""
    async with in_context(owner, org_id=org_id):
        cur = await owner.execute(
            f"""
            select s.id, count(d.id) as n,
                   coalesce(sum({ANNUALIZED}) filter (where d.currency = p.currency), 0) as v,
                   coalesce(round(sum({ANNUALIZED} * coalesce(d.probability, s.probability, 0))
                       filter (where d.currency = p.currency) / 100.0), 0) as w
              from pipelines p
              join pipeline_stages s on s.pipeline_id = p.id and s.deleted_at is null
              left join deals d on d.stage_id = s.id and d.deleted_at is null
                   and (%(owner)s::uuid is null or d.owner_user_id = %(owner)s::uuid)
                   and (d.closed_at is null or d.closed_at >= %(since)s)
             where p.organization_id = %(org)s and p.is_default and p.deleted_at is null
             group by s.id
            """,  # noqa: S608 - a constant expression, no input
            {"org": org_id, "owner": owner_user, "since": now - timedelta(days=90)},
        )
        return {str(r["id"]): (int(r["n"]), int(r["v"]), int(r["w"])) for r in await cur.fetchall()}


async def reference_kpis(
    owner: AppConnection,
    org_id: uuid.UUID,
    owner_user: uuid.UUID | None,
    won_from: datetime,
    won_until: datetime,
) -> dict[str, int]:
    async with in_context(owner, org_id=org_id):
        cur = await owner.execute(
            f"""
            select count(*) filter (where s.category = 'open') as open_count,
                   coalesce(sum({ANNUALIZED}) filter (where s.category = 'open'
                       and d.currency = p.currency), 0) as open_value,
                   count(*) filter (where s.category = 'won' and d.closed_at >= %(f)s
                       and d.closed_at < %(u)s) as won_count,
                   coalesce(sum({ANNUALIZED}) filter (where s.category = 'won'
                       and d.closed_at >= %(f)s and d.closed_at < %(u)s
                       and d.currency = p.currency), 0) as won_value
              from deals d
              join pipelines p on p.id = d.pipeline_id
              join pipeline_stages s on s.id = d.stage_id
             where d.organization_id = %(org)s and p.is_default and d.deleted_at is null
               and (%(owner)s::uuid is null or d.owner_user_id = %(owner)s::uuid)
            """,  # noqa: S608 - a constant expression, no input
            {"org": org_id, "owner": owner_user, "f": won_from, "u": won_until},
        )
        row = await cur.fetchone()
    assert row is not None
    return {key: int(value) for key, value in row.items()}


@pytest.fixture
async def seeded(test_database: HarnessDatabase, owner_conn: AppConnection) -> dict[str, Any]:
    """The fictional dev seed (it empties this worker's database first), with one deal moved
    to the Papperskorg and one in euros."""
    target = runner.SeedTarget(conninfo=test_database.owner_url, password=runner.DEV_SEED_PASSWORD)
    await runner.run_seed(target, reset=True)
    cur = await owner_conn.execute(
        "select id, slug from organizations where name = 'Demo Programvara AB'"
    )
    org = await cur.fetchone()
    assert org is not None
    async with in_context(owner_conn, org_id=org["id"]):
        cur = await owner_conn.execute(
            "select d.id, d.owner_user_id from deals d join pipeline_stages s on s.id = d.stage_id"
            " where d.organization_id = %s and s.category = 'open' and d.owner_user_id is not null"
            " order by d.id",
            (org["id"],),
        )
        open_deals = await cur.fetchall()
        assert len(open_deals) >= 3, "the seed should give the sales org open deals"
        await owner_conn.execute(
            "update deals set deleted_at = now() where id = %s", (open_deals[0]["id"],)
        )
        await owner_conn.execute(
            "update deals set currency = 'EUR' where id = %s", (open_deals[1]["id"],)
        )
        cur = await owner_conn.execute(
            "select user_id from memberships where organization_id = %s and role = 'owner'",
            (org["id"],),
        )
        me = await cur.fetchone()
    assert me is not None
    return {
        "org_id": org["id"],
        "slug": org["slug"],
        "user": me["user_id"],
        "deal_owner": open_deals[2]["owner_user_id"],
    }


async def test_seeded_stages_and_tiles_match_reference_sql_for_every_ansvarig(
    client: httpx.AsyncClient,
    owner_conn: AppConnection,
    app_conn: AppConnection,
    seeded: dict[str, Any],
) -> None:
    slug, org_id = seeded["slug"], seeded["org_id"]
    with clock.freeze(SEED_NOW):
        await sign_in(app_conn, client, seeded["user"])
        # January 2026 in Stockholm: the seed closed its won deals on 1 January.
        january = {"period": "custom", "from": "2026-01-01", "to": "2026-01-31"}
        jan_from = datetime(2025, 12, 31, 23, 0, tzinfo=UTC)
        jan_until = datetime(2026, 1, 31, 23, 0, tzinfo=UTC)
        filters: list[tuple[str, uuid.UUID | None]] = [
            ("all", None),
            ("me", seeded["user"]),
            (str(seeded["deal_owner"]), seeded["deal_owner"]),
        ]
        for owner_param, owner_user in filters:
            pipeline = await get(client, slug, "pipeline", owner=owner_param, **january)
            expected = await reference_stages(owner_conn, org_id, owner_user, SEED_NOW)
            got = {
                s["id"]: (s["count"], s["value_minor"], s["weighted_minor"])
                for s in pipeline["stages"]
            }
            assert got == expected, owner_param
            kpis = await get(client, slug, "kpis", owner=owner_param, **january)
            reference = await reference_kpis(owner_conn, org_id, owner_user, jan_from, jan_until)
            assert {
                "open_count": kpis["open_count"],
                "open_value": kpis["open_value_minor"],
                "won_count": kpis["won_count"],
                "won_value": kpis["won_value_minor"],
            } == reference, owner_param
            # Tiles and chart agree: the open stages add up to Öppen pipeline.
            open_stages = [s for s in pipeline["stages"] if s["category"] == "open"]
            assert sum(s["count"] for s in open_stages) == kpis["open_count"]
            assert sum(s["value_minor"] for s in open_stages) == kpis["open_value_minor"]

        everybody = await get(client, slug, "kpis", **january)
        assert everybody["won_count"] > 0, "the seed should have won deals in January"
        # The euro deal is counted, left out of the sum and listed.
        assert everybody["open_other_currency"] == [{"currency": "EUR", "count": 1}]
        assert everybody["pipeline"]["currency"] == "SEK"


async def test_the_period_changes_only_vunnet_i_perioden(
    client: httpx.AsyncClient, app_conn: AppConnection, seeded: dict[str, Any]
) -> None:
    slug = seeded["slug"]
    with clock.freeze(SEED_NOW):
        await sign_in(app_conn, client, seeded["user"])
        january = {"period": "custom", "from": "2026-01-01", "to": "2026-01-31"}
        in_january = await get(client, slug, "kpis", **january)
        this_month = await get(client, slug, "kpis", period="this_month")  # February
        assert this_month["period"] == {
            "key": "this_month",
            "start": "2026-02-01",
            "end": "2026-02-28",
        }
        assert in_january["won_count"] > 0 and this_month["won_count"] == 0
        assert this_month["won_value_minor"] == 0
        for key in ("open_count", "open_value_minor", "follow_ups_overdue", "follow_ups_today"):
            assert this_month[key] == in_january[key], key
        assert await get(client, slug, "pipeline", **january) == await get(
            client, slug, "pipeline", period="last_12_months"
        )


# --- a world of our own -----------------------------------------------------------------


async def seeded_org(owner_conn: AppConnection, test_database: HarnessDatabase, name: str) -> Org:
    org = await make_org(owner_conn, name)
    db = Database(test_database.app_url, max_size=1)
    await db.open()
    try:
        async with system_tx(db, org.id) as conn:
            await seed_kunder_defaults(conn, org.id, "sales_b2b")
    finally:
        await db.close()
    return org


async def stage_ids(owner: AppConnection, org: Org) -> dict[str, uuid.UUID]:
    async with in_context(owner, org_id=org.id):
        cur = await owner.execute(
            "select s.key, s.id from pipeline_stages s join pipelines p on p.id = s.pipeline_id"
            " where p.organization_id = %s and p.is_default",
            (org.id,),
        )
        return {row["key"]: row["id"] for row in await cur.fetchall()}


async def add_deal(
    owner: AppConnection,
    org: Org,
    stage: uuid.UUID,
    amount_minor: int | None,
    *,
    currency: str = "SEK",
    interval: str = "one_time",
    owner_user: uuid.UUID | None = None,
    closed_at: datetime | None = None,
    deleted: bool = False,
    probability: int | None = None,
    name: str = "Ängsbacka AB: Attestro",
) -> uuid.UUID:
    async with in_context(owner, org_id=org.id):
        cur = await owner.execute(
            "insert into deals (organization_id, name, pipeline_id, stage_id, amount_minor,"
            " currency, amount_interval, owner_user_id, closed_at, deleted_at, probability,"
            " position)"
            " select %s, %s, s.pipeline_id, s.id, %s, %s, %s, %s, %s,"
            " case when %s then now() end, %s, 'a0'"
            " from pipeline_stages s where s.id = %s returning id",
            (
                org.id,
                name,
                amount_minor,
                currency,
                interval,
                owner_user,
                closed_at,
                deleted,
                probability,
                stage,
            ),
        )
        row = await cur.fetchone()
    assert row is not None
    deal: uuid.UUID = row["id"]
    return deal


async def test_other_currencies_and_the_papperskorg_are_left_out_of_sums(
    client: httpx.AsyncClient,
    owner_conn: AppConnection,
    app_conn: AppConnection,
    test_database: HarnessDatabase,
    frozen: None,
) -> None:
    org = await seeded_org(owner_conn, test_database, "Översikt AB")
    s = await stage_ids(owner_conn, org)
    quote = s["quote_sent"]
    await add_deal(owner_conn, org, quote, 99000, interval="monthly", owner_user=org.member)
    await add_deal(owner_conn, org, quote, 500_000, owner_user=org.admin)
    await add_deal(owner_conn, org, quote, 2_000_000, owner_user=org.member, probability=10)
    await add_deal(owner_conn, org, quote, 70_000, currency="EUR", owner_user=org.member)
    await add_deal(owner_conn, org, quote, 30_000, currency="EUR")
    await add_deal(owner_conn, org, quote, 40_000, currency="NOK")
    await add_deal(owner_conn, org, quote, 9_000_000, deleted=True, owner_user=org.member)
    await add_deal(owner_conn, org, quote, None)
    # Won on 1 December, 00:30 in Stockholm (still 30 November in UTC): this month.
    await add_deal(
        owner_conn, org, s["won"], 1_000_000, closed_at=datetime(2026, 11, 30, 23, 30, tzinfo=UTC)
    )
    await add_deal(
        owner_conn, org, s["won"], 300_000, closed_at=datetime(2026, 11, 30, 22, 30, tzinfo=UTC)
    )
    await add_deal(
        owner_conn,
        org,
        s["won"],
        5_000,
        currency="EUR",
        closed_at=datetime(2026, 12, 2, 9, 0, tzinfo=UTC),
    )
    await add_deal(
        owner_conn,
        org,
        s["won"],
        8_000_000,
        deleted=True,
        closed_at=datetime(2026, 12, 2, 9, 0, tzinfo=UTC),
    )
    await sign_in(app_conn, client, org.member)

    pipeline = await get(client, org.slug, "pipeline")
    stage = by_key(pipeline)["quote_sent"]
    # 990 kr/mån x 12 + 5 000 kr + 20 000 kr; the euro and krone deals are counted, not
    # summed; the deleted one is neither; the deal without an amount is counted.
    assert stage["count"] == 7
    assert stage["value_minor"] == 99000 * 12 + 500_000 + 2_000_000
    probability = stage["probability"]
    assert probability is not None
    assert stage["weighted_minor"] == round(
        ((99000 * 12 + 500_000) * probability + 2_000_000 * 10) / 100
    )
    assert stage["other_currency"] == [
        {"currency": "EUR", "count": 2},
        {"currency": "NOK", "count": 1},
    ]
    assert [st["key"] for st in pipeline["stages"]][-2:] == ["won", "lost"]
    assert by_key(pipeline)["won"]["count"] == 3

    kpis = await get(client, org.slug, "kpis")
    assert kpis["open_count"] == 7
    assert kpis["open_value_minor"] == stage["value_minor"]
    assert kpis["open_other_currency"] == stage["other_currency"]
    assert kpis["period"] == {"key": "this_month", "start": "2026-12-01", "end": "2026-12-31"}
    assert (kpis["won_count"], kpis["won_value_minor"]) == (2, 1_000_000)
    assert kpis["won_other_currency"] == [{"currency": "EUR", "count": 1}]
    last_month = await get(client, org.slug, "kpis", period="last_month")
    assert (last_month["won_count"], last_month["won_value_minor"]) == (1, 300_000)

    # Ansvarig: Jag (the member) and a named member change the tiles and the chart alike.
    mine = await get(client, org.slug, "pipeline", owner="me")
    named = await get(client, org.slug, "pipeline", owner=str(org.member))
    assert mine == named
    assert by_key(mine)["quote_sent"]["count"] == 3
    assert by_key(mine)["quote_sent"]["value_minor"] == 99000 * 12 + 2_000_000
    my_kpis = await get(client, org.slug, "kpis", owner="me")
    assert (my_kpis["open_count"], my_kpis["open_value_minor"]) == (3, 99000 * 12 + 2_000_000)
    assert my_kpis["open_other_currency"] == [{"currency": "EUR", "count": 1}]
    assert my_kpis["won_count"] == 0
    # Somebody who is not a member matches nothing.
    nobody = await get(client, org.slug, "kpis", owner=str(uuid.uuid4()))
    assert (nobody["open_count"], nobody["won_count"]) == (0, 0)


async def test_choosing_a_pipeline_and_invalid_filters(
    client: httpx.AsyncClient,
    owner_conn: AppConnection,
    app_conn: AppConnection,
    test_database: HarnessDatabase,
    frozen: None,
) -> None:
    org = await seeded_org(owner_conn, test_database, "Pipelinevalet AB")
    async with in_context(owner_conn, org_id=org.id):
        cur = await owner_conn.execute(
            "insert into pipelines (organization_id, name, kind, currency, position)"
            " values (%s, 'Sponsring', 'sponsorship', 'EUR', 5) returning id",
            (org.id,),
        )
        other = await cur.fetchone()
        assert other is not None
        cur = await owner_conn.execute(
            "insert into pipeline_stages (organization_id, pipeline_id, key, name, category,"
            " probability, position) values (%s, %s, 'pitch', 'Pitch', 'open', 40, 0)"
            " returning id",
            (org.id, other["id"]),
        )
        pitch = await cur.fetchone()
        assert pitch is not None
    await add_deal(owner_conn, org, pitch["id"], 100_000, currency="EUR")
    await sign_in(app_conn, client, org.reader)  # Läsare may read the dashboard

    default = await get(client, org.slug, "pipeline")
    assert default["pipeline"]["name"] != "Sponsring"
    chosen = await get(client, org.slug, "pipeline", pipeline_id=str(other["id"]))
    assert chosen["pipeline"]["currency"] == "EUR"
    assert [
        (s["key"], s["count"], s["value_minor"], s["weighted_minor"]) for s in chosen["stages"]
    ] == [("pitch", 1, 100_000, 40_000)]
    kpis = await get(client, org.slug, "kpis", pipeline_id=str(other["id"]))
    assert (kpis["open_count"], kpis["open_value_minor"]) == (1, 100_000)

    base = f"/api/o/{org.slug}/dashboard"
    for params, field, reason in [
        ({"period": "custom", "to": "2026-01-31"}, "from", "required"),
        ({"period": "custom", "from": "2026-01-31"}, "to", "required"),
        ({"period": "custom", "from": "2026-02-01", "to": "2026-01-31"}, "to", "before_from"),
        ({"period": "custom", "from": "2000-01-01", "to": "2026-01-31"}, "to", "too_long"),
        ({"period": "next_year"}, "period", "invalid"),
        ({"owner": "someone"}, "owner", "invalid"),
    ]:
        response = await client.get(f"{base}/kpis", params=params)
        assert response.status_code == 422, (params, response.text)
        assert response.json()["error"]["code"] == "invalid_field"
        assert (response.json()["error"]["field"], response.json()["error"]["reason"]) == (
            field,
            reason,
        )
    missing = await client.get(f"{base}/pipeline", params={"pipeline_id": str(uuid.uuid4())})
    assert missing.status_code == 404


async def test_an_organization_without_pipelines_or_deals(
    client: httpx.AsyncClient, owner_conn: AppConnection, app_conn: AppConnection, frozen: None
) -> None:
    org = await make_org(owner_conn, "Tomma AB")
    await sign_in(app_conn, client, org.member)
    pipeline = await get(client, org.slug, "pipeline")
    assert pipeline == {"pipeline": None, "closed_days": 90, "stages": []}
    kpis = await get(client, org.slug, "kpis")
    assert kpis["pipeline"] is None
    assert (kpis["open_count"], kpis["open_value_minor"], kpis["won_count"]) == (0, 0, 0)


# --- isolation: organization B has far larger amounts -----------------------------------


async def test_organization_b_never_changes_organization_a_numbers(
    client: httpx.AsyncClient,
    owner_conn: AppConnection,
    app_conn: AppConnection,
    test_database: HarnessDatabase,
    frozen: None,
) -> None:
    a = await seeded_org(owner_conn, test_database, "Ängsbacka AB")
    b = await seeded_org(owner_conn, test_database, "Ängsbacka AB")
    sa, sb = await stage_ids(owner_conn, a), await stage_ids(owner_conn, b)
    await add_deal(owner_conn, a, sa["quote_sent"], 831_600, owner_user=a.member)
    won_at = datetime(2026, 12, 3, 9, 0, tzinfo=UTC)
    await add_deal(owner_conn, a, sa["won"], 100_000, owner_user=a.member, closed_at=won_at)
    await sign_in(app_conn, client, a.member)
    before = {
        what: await get(client, a.slug, what) for what in ("kpis", "pipeline", "overdue-by-member")
    }

    for _ in range(3):
        await add_deal(owner_conn, b, sb["quote_sent"], 900_000_000_00, owner_user=b.member)
        await add_deal(owner_conn, b, sb["won"], 500_000_000_00, closed_at=won_at)
        await add_deal(owner_conn, b, sb["quote_sent"], 7_000, currency="EUR")
    async with in_context(owner_conn, org_id=b.id):
        await owner_conn.execute(
            "insert into tasks (organization_id, title, assignee_user_id, due_date)"
            " values (%s, 'Ring Ängsbacka', %s, '2026-11-02')",
            (b.id, b.member),
        )

    after = {
        what: await get(client, a.slug, what) for what in ("kpis", "pipeline", "overdue-by-member")
    }
    assert after == before
    assert before["kpis"]["open_value_minor"] == 831_600
    assert before["kpis"]["won_value_minor"] == 100_000
    assert before["kpis"]["open_other_currency"] == []
    # B's pipeline is not found from A; B's member as Ansvarig matches nothing in A.
    for what in ("kpis", "pipeline"):
        response = await client.get(
            f"/api/o/{a.slug}/dashboard/{what}",
            params={"pipeline_id": await b_pipeline_id(owner_conn, b)},
        )
        assert response.status_code == 404
    foreign = await get(client, a.slug, "kpis", owner=str(b.member))
    assert (foreign["open_count"], foreign["won_count"]) == (0, 0)
    members = await get(client, a.slug, "overdue-by-member", owner=str(b.member))
    assert members["members"] == []


async def b_pipeline_id(owner: AppConnection, org: Org) -> str:
    async with in_context(owner, org_id=org.id):
        cur = await owner.execute(
            "select id from pipelines where organization_id = %s and is_default", (org.id,)
        )
        row = await cur.fetchone()
    assert row is not None
    return str(row["id"])


# --- response time ----------------------------------------------------------------------


async def test_each_endpoint_answers_quickly_with_5000_deals(
    client: httpx.AsyncClient,
    owner_conn: AppConnection,
    app_conn: AppConnection,
    test_database: HarnessDatabase,
    frozen: None,
) -> None:
    org = await seeded_org(owner_conn, test_database, "Volym AB")
    owners = [org.owner, org.admin, org.member]
    async with in_context(owner_conn, org_id=org.id):
        await owner_conn.execute(
            "insert into deals (organization_id, name, pipeline_id, stage_id, amount_minor,"
            " currency, amount_interval, owner_user_id, closed_at, position)"
            " select %(org)s, 'Affär ' || n, s.pipeline_id, s.id, (n %% 97) * 100000,"
            " case when n %% 50 = 0 then 'EUR' else 'SEK' end,"
            " case when n %% 3 = 0 then 'monthly' else 'one_time' end,"
            " (%(owners)s::uuid[])[1 + n %% 3],"
            " case when s.category <> 'open'"
            "   then %(now)s::timestamptz - (n %% 400) * interval '1 day' end,"
            " 'a0'"
            " from generate_series(1, 5000) n"
            " join lateral (select st.* from pipeline_stages st join pipelines p"
            "   on p.id = st.pipeline_id where p.organization_id = %(org)s and p.is_default"
            "   order by st.position offset (n %% 8) limit 1) s on true",
            {"org": org.id, "owners": owners, "now": NOW},
        )
        await owner_conn.execute(
            "insert into follow_ups (organization_id, deal_id, owner_user_id, kind, due_date,"
            " original_due_date)"
            " select %s, d.id, (%s::uuid[])[1 + d.n %% 3], 'manual',"
            " '2026-11-01'::date + (d.n %% 60), '2026-11-01'::date + (d.n %% 60)"
            " from (select id, row_number() over (order by id)::int as n from deals"
            "       where organization_id = %s limit 2000) d",
            (org.id, owners, org.id),
        )
        cur = await owner_conn.execute(
            "select count(*) as n from deals where organization_id = %s", (org.id,)
        )
        row = await cur.fetchone()
    assert row is not None and row["n"] == 5000
    await owner_conn.execute("analyze deals, pipeline_stages, pipelines, follow_ups, tasks")
    await sign_in(app_conn, client, org.member)

    on_ci = bool(os.environ.get("CI"))  # noqa: TID251 - the runner's marker, not a setting
    # 400 ms on a developer machine (the issue's budget); shared CI runners get slack.
    budget = 2.0 if on_ci else 0.4
    medians = {}
    for what, params in (
        ("kpis", {"period": "last_12_months"}),
        ("pipeline", {}),
        ("overdue-by-member", {}),
    ):
        await get(client, org.slug, what, **params)  # warm up the connection and the plan
        timings = []
        for _ in range(7):
            started = time.perf_counter()
            await get(client, org.slug, what, **params)
            timings.append(time.perf_counter() - started)
        medians[what] = statistics.median(timings)
    shown = ", ".join(f"{what} {value * 1000:.0f} ms" for what, value in medians.items())
    print(f"\ndashboard medians with 5,000 deals: {shown}")
    assert all(value < budget for value in medians.values()), medians
