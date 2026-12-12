"""Tratt (#98): the funnel steps, Svarsfrekvens, the drawer's units, Per källa, the
"För lite data" threshold, Räkna per kontaktperson, inkommande leads, organization B's
noise, and the response time with 5,000 units and 50,000 events."""

import os
import statistics
import time
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

import httpx
import pytest

from crm.core import clock
from integration.conftest import AppConnection, HarnessDatabase
from integration.dashboard.funnel_world import World, at, november, seeded_org, volume
from integration.tenancy import in_context, sign_in

pytestmark = pytest.mark.integration

# Tuesday 8 December 2026, 10:00 in Stockholm: "last_month" is November.
NOW = datetime(2026, 12, 8, 9, 0, tzinfo=UTC)
NOVEMBER = {"period": "last_month"}


@pytest.fixture
def frozen() -> Iterator[None]:
    with clock.freeze(NOW):
        yield


async def get(client: httpx.AsyncClient, slug: str, what: str, **params: Any) -> dict[str, Any]:
    response = await client.get(f"/api/o/{slug}/dashboard/{what}", params=params)
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


def counts(funnel: dict[str, Any]) -> list[int]:
    return [step["count"] for step in funnel["steps"]]


async def noisy_b(owner: AppConnection, database: HarnessDatabase) -> World:
    """Organization B: the same fixture, plus more replies and wins."""
    org = await seeded_org(owner, database, "Brus AB")
    world = await World(owner, org).load()
    ids = await november(world)
    for n in range(4, 11):
        await world.event("reply", ids[f"p{n}"], ids[f"c{n}"], at("2026-11-25"))
        await world.deal(f"Vinst {n}", ["meeting_booked", "won"], company=ids[f"c{n}"])
    return world


async def test_the_november_fixture(
    client: httpx.AsyncClient,
    owner_conn: AppConnection,
    app_conn: AppConnection,
    test_database: HarnessDatabase,
    frozen: None,
) -> None:
    await noisy_b(owner_conn, test_database)
    org = await seeded_org(owner_conn, test_database, "Tratt AB")
    world = await World(owner_conn, org).load()
    ids = await november(world)
    await sign_in(app_conn, client, org.reader)

    funnel = await get(client, org.slug, "funnel", **NOVEMBER)
    assert [s["key"] for s in funnel["steps"]] == [
        "contacted",
        "replied",
        "meeting",
        "offer",
        "won",
    ]
    assert counts(funnel) == [10, 4, 3, 2, 1]
    assert funnel["reply_rate"] == 0.4
    assert funnel["enough_data"] is True
    assert funnel["last_step_label"] == "Kund"
    assert funnel["period"] == {"key": "last_month", "start": "2026-11-01", "end": "2026-11-30"}
    assert [s["of_top"] for s in funnel["steps"]] == [1.0, 0.4, 0.3, 0.2, 0.1]
    assert [s["of_previous"] for s in funnel["steps"]] == [None, 0.4, 0.75, 0.6667, 0.5]

    # The drawer: every unit of a step, linked to its record.
    units = await get(client, org.slug, "funnel/units", step="replied", **NOVEMBER)
    assert units["total"] == 4 and units["truncated"] is False
    assert {u["id"] for u in units["units"]} == {str(ids[f"c{n}"]) for n in (1, 2, 3, 4)}
    assert all(u["type"] == "company" for u in units["units"])
    assert [u["name"] for u in units["units"]] == sorted(u["name"] for u in units["units"])
    offer = await get(client, org.slug, "funnel/units", step="offer", **NOVEMBER)
    assert {u["name"] for u in offer["units"]} == {"Bolag 1 AB", "Bolag 2 AB"}
    bad = await client.get(f"/api/o/{org.slug}/dashboard/funnel/units", params={"step": "x"})
    assert bad.status_code == 422

    # Ansvarig is the sender of the first outreach.
    mine = await get(client, org.slug, "funnel", owner=str(org.member), **NOVEMBER)
    assert counts(mine) == [10, 4, 3, 2, 1]
    other = await get(client, org.slug, "funnel", owner=str(org.admin), **NOVEMBER)
    assert counts(other) == [0, 0, 0, 0, 0]
    assert other["reply_rate"] is None and other["enough_data"] is False

    # Another pipeline has no stage the deals entered: the deal steps are empty.
    async with in_context(owner_conn, org_id=org.id):
        cur = await owner_conn.execute(
            "insert into pipelines (organization_id, name, kind, currency, position)"
            " values (%s, 'Partner', 'sales', 'SEK', 5) returning id",
            (org.id,),
        )
        row = await cur.fetchone()
    assert row is not None
    partner = await get(client, org.slug, "funnel", pipeline_id=str(row["id"]), **NOVEMBER)
    # Svarat keeps the replies; the customer's deal is in the other pipeline.
    assert counts(partner) == [10, 3, 0, 0, 0]

    # Räkna per kontaktperson: a second contact at Bolag 4 AB was contacted too, and a deal
    # names Kontakt3 as its contact.
    second = await world.person("Andra", ids["c4"])
    await world.event("sent", second, ids["c4"], at("2026-11-21"))
    await world.deal("Kontaktens affär", ["meeting_booked"], contact=ids["p3"])
    per_company = await get(client, org.slug, "funnel", **NOVEMBER)
    assert counts(per_company) == [10, 4, 3, 2, 1]
    per_contact = await get(client, org.slug, "funnel", unit="contact", **NOVEMBER)
    # A contact's deals are those naming it as the contact: the company deals count for
    # no contact, so Kontakt1 (the customer, no reply) is only contacted.
    assert counts(per_contact) == [11, 3, 1, 0, 0]
    assert per_contact["unit"] == "contact"
    bad = await client.get(f"/api/o/{org.slug}/dashboard/funnel", params={"unit": "team"})
    assert bad.status_code == 422


async def test_svar_per_forsok_and_median_time_to_reply(
    client: httpx.AsyncClient,
    owner_conn: AppConnection,
    app_conn: AppConnection,
    test_database: HarnessDatabase,
) -> None:
    org = await seeded_org(owner_conn, test_database, "Försök AB")
    world = await World(owner_conn, org).load()
    contacts = {}
    for name in ("A", "B", "C", "D", "E", "F"):
        company = await world.company(f"{name} AB")
        contacts[name] = (await world.person(name, company), company)

    def sent(name: str, day: str, fulfilled: Any = None) -> Any:
        return world.event("sent", *contacts[name], at(day), fulfilled=fulfilled)

    def reply(name: str, day: str) -> Any:
        return world.event("reply", *contacts[name], at(day))

    # A: answered after follow-up 2 (Mon 14 → Thu 17 December: 3 working days).
    await sent("A", "2026-12-14")
    await sent("A", "2026-12-15", await world.follow_up(contacts["A"][0], 1))
    await sent("A", "2026-12-16", await world.follow_up(contacts["A"][0], 2))
    await reply("A", "2026-12-17")
    # B: answered the first send across Julafton (Wed 23 → Mon 28 December: 1 working day).
    await sent("B", "2026-12-23")
    await reply("B", "2026-12-28")
    # C: answered the first send the next day (Thu 17 → Fri 18: 1 working day).
    await sent("C", "2026-12-17")
    await reply("C", "2026-12-18")
    # D: answered after follow-up 1; a later send and reply do not move it.
    await sent("D", "2026-12-01")
    await sent("D", "2026-12-07", await world.follow_up(contacts["D"][0], 1))
    await reply("D", "2026-12-09")
    await sent("D", "2026-12-10")
    await reply("D", "2026-12-11")
    # E: four sends, no reply (attempts 0-3); F: a send without a follow-up counts by order.
    await sent("E", "2026-12-01")
    for attempt in (1, 2, 3):
        await sent("E", f"2026-12-0{attempt + 1}", await world.follow_up(contacts["E"][0], attempt))
    await sent("F", "2026-12-01")
    await sent("F", "2026-12-04")

    december = {"period": "custom", "from": "2026-12-01", "to": "2026-12-31"}
    with clock.freeze(datetime(2027, 1, 12, 9, 0, tzinfo=UTC)):
        await sign_in(app_conn, client, org.member)
        body = await get(client, org.slug, "reply-rate", **december)
    assert body["contacted"] == 6 and body["replied"] == 4
    assert body["reply_rate"] == pytest.approx(4 / 6, abs=1e-4)
    attempts = {a["key"]: (a["reached"], a["replied"]) for a in body["attempts"]}
    assert attempts == {
        "first": (6, 2),  # B, C answered; A, D, E, F reached
        "follow_up_1": (4, 1),  # A, D, E, F (F's second send, by order); D answered
        "follow_up_2": (2, 1),  # A, E; A answered
        "follow_up_3_plus": (1, 0),  # E
    }
    # Working days 3 (A), 1 (B), 1 (C), 6 (D: 1 → 9 December): median 2.
    assert body["replies_measured"] == 4
    assert body["median_working_days"] == 2.0


async def test_fewer_than_five_hide_the_rates(
    client: httpx.AsyncClient,
    owner_conn: AppConnection,
    app_conn: AppConnection,
    test_database: HarnessDatabase,
    frozen: None,
) -> None:
    org = await seeded_org(owner_conn, test_database, "Liten AB")
    world = await World(owner_conn, org).load()
    for n in range(4):
        company = await world.company(f"Litet {n} AB", lead_source="linkedin")
        contact = await world.person(f"L{n}", company)
        await world.event("sent", contact, company, at("2026-11-03"))
        if n < 2:
            await world.event("reply", contact, company, at("2026-11-04"))
    await sign_in(app_conn, client, org.member)
    funnel = await get(client, org.slug, "funnel", **NOVEMBER)
    assert counts(funnel) == [4, 2, 0, 0, 0]
    assert funnel["enough_data"] is False and funnel["min_units"] == 5
    assert funnel["reply_rate"] is None
    assert all(s["of_top"] is None and s["of_previous"] is None for s in funnel["steps"])
    replies = await get(client, org.slug, "reply-rate", **NOVEMBER)
    assert replies["reply_rate"] is None and replies["enough_data"] is False
    assert all(a["rate"] is None for a in replies["attempts"])
    sources = await get(client, org.slug, "lead-sources", **NOVEMBER)
    assert all(r["reply_rate"] is None for r in sources["rows"])


async def test_per_kalla_and_inbound_leads(
    client: httpx.AsyncClient,
    owner_conn: AppConnection,
    app_conn: AppConnection,
    test_database: HarnessDatabase,
    frozen: None,
) -> None:
    await noisy_b(owner_conn, test_database)
    org = await seeded_org(owner_conn, test_database, "Källor AB")
    world = await World(owner_conn, org).load()
    await november(world)
    # Inbound: created in November with a source and never contacted; one of them books a
    # demo. Without a source, or created in October, it is not an inbound lead.
    inbound = await world.company(
        "Inkommande AB", lead_source="fortnox_marketplace", created=at("2026-11-15")
    )
    await world.deal("Demo", ["meeting_booked"], company=inbound)
    await world.company("Inkommande 2 AB", lead_source="ai_assistant", created=at("2026-11-16"))
    await world.company("Utan källa AB", created=at("2026-11-16"))
    await world.company("Gammal AB", lead_source="linkedin", created=at("2026-10-16"))
    await sign_in(app_conn, client, org.member)

    assert counts(await get(client, org.slug, "funnel", **NOVEMBER)) == [10, 4, 3, 2, 1]
    with_inbound = await get(client, org.slug, "funnel", inbound="true", **NOVEMBER)
    assert counts(with_inbound) == [12, 5, 4, 2, 1]
    assert with_inbound["include_inbound"] is True

    sources = await get(client, org.slug, "lead-sources", **NOVEMBER)
    assert sources["available"] is True
    rows = {r["value"]: r for r in sources["rows"]}
    assert [r["value"] for r in sources["rows"]] == [
        "google_search",
        "ai_assistant",
        "fortnox_marketplace",
        "linkedin",
        "referral",
        "other",
        None,
    ]
    assert rows["google_search"]["label"] == "Google-sökning"
    # Bolag 1, 5, 6, 10: the customer, an auto-reply, a bounce, nothing.
    assert [rows["google_search"][k] for k in ("contacted", "replied", "meeting", "won")] == [
        4,
        1,
        1,
        1,
    ]
    assert [rows["fortnox_marketplace"][k] for k in ("contacted", "meeting")] == [1, 1]
    assert rows["ai_assistant"]["contacted"] == 1
    assert rows["other"]["contacted"] == 0
    # Okänd: Bolag 4 and 9.
    assert rows[None]["label"] is None and rows[None]["contacted"] == 2
    for key in ("contacted", "replied", "meeting", "offer", "won"):
        assert sum(r[key] for r in sources["rows"]) == sources["total"][key], key
    assert sources["total"]["contacted"] == 12
    # Always with inbound leads, whatever the toggle.
    assert await get(client, org.slug, "lead-sources", inbound="false", **NOVEMBER) == sources


async def test_organization_b_is_never_counted(
    client: httpx.AsyncClient,
    owner_conn: AppConnection,
    app_conn: AppConnection,
    test_database: HarnessDatabase,
    frozen: None,
) -> None:
    b = await noisy_b(owner_conn, test_database)
    org = await seeded_org(owner_conn, test_database, "Tom AB")
    await sign_in(app_conn, client, org.member)
    for what in ("funnel", "reply-rate", "lead-sources"):
        body = await get(client, org.slug, what, **NOVEMBER)
        assert str(b.org.id) not in str(body)
    assert counts(await get(client, org.slug, "funnel", **NOVEMBER)) == [0, 0, 0, 0, 0]
    units = await get(client, org.slug, "funnel/units", **NOVEMBER)
    assert units == {"step": "contacted", "total": 0, "truncated": False, "units": []}
    assert (await get(client, org.slug, "lead-sources", **NOVEMBER))["total"]["contacted"] == 0
    # B's pipeline is not found from A.
    b_pipeline = next(iter(b.stages.values()))["pipeline_id"]
    response = await client.get(
        f"/api/o/{org.slug}/dashboard/funnel", params={"pipeline_id": str(b_pipeline)}
    )
    assert response.status_code == 404


async def test_the_funnel_answers_quickly_with_5000_units(
    client: httpx.AsyncClient,
    owner_conn: AppConnection,
    app_conn: AppConnection,
    test_database: HarnessDatabase,
    frozen: None,
) -> None:
    org = await volume(owner_conn, test_database)
    await sign_in(app_conn, client, org.member)

    on_ci = bool(os.environ.get("CI"))  # noqa: TID251 - the runner's marker, not a setting
    # 500 ms on a developer machine (the issue's budget); shared CI runners get slack.
    budget = 2.5 if on_ci else 0.5
    medians = {}
    for what, params in (
        ("funnel", {"period": "this_year"}),
        ("reply-rate", {"period": "this_year"}),
        ("lead-sources", {"period": "this_year"}),
    ):
        body = await get(client, org.slug, what, **params)  # warm up
        timings = []
        for _ in range(5):
            started = time.perf_counter()
            await get(client, org.slug, what, **params)
            timings.append(time.perf_counter() - started)
        medians[what] = statistics.median(timings)
    assert body["total"]["contacted"] == 5000
    shown = ", ".join(f"{what} {value * 1000:.0f} ms" for what, value in medians.items())
    print(f"\nfunnel medians with 5,000 units and 50,000 events: {shown}")
    assert all(value < budget for value in medians.values()), medians
