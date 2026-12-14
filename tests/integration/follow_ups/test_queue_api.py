"""The "Följ upp idag" queue (#90) over the API: sections by the organization's date and
calendar, the owner and kind filters, search and Swedish sorting, soft-deleted records,
ownerless rows, the side panel, isolation between organizations and the response time
with 2,000 open follow-ups."""

import os
import statistics
import time
import uuid
from datetime import UTC, date, datetime
from typing import Any

import httpx
import pytest

from crm.core import clock
from integration.conftest import AppConnection
from integration.follow_ups.test_engine import World, build_world
from integration.follow_ups.test_outreach_log_api import as_user, slug_of
from integration.tenancy import in_context

pytestmark = pytest.mark.integration

# Thursday 3 December 2026, 09:00 in Stockholm.
THURSDAY = datetime(2026, 12, 3, 8, 0, tzinfo=UTC)


@pytest.fixture
async def world(owner_conn: AppConnection) -> World:
    return await build_world(owner_conn)


async def add_person(
    owner: AppConnection,
    org: uuid.UUID,
    first: str,
    last: str,
    company: uuid.UUID | None = None,
) -> uuid.UUID:
    async with in_context(owner, org_id=org):
        cur = await owner.execute(
            "insert into people (organization_id, first_name, last_name, company_id,"
            " outreach_status) values (%s, %s, %s, %s, 'contacted') returning id",
            (org, first, last, company),
        )
        row = await cur.fetchone()
    assert row is not None
    person: uuid.UUID = row["id"]
    return person


async def add_company(owner: AppConnection, org: uuid.UUID, name: str) -> uuid.UUID:
    async with in_context(owner, org_id=org):
        cur = await owner.execute(
            "insert into companies (organization_id, name, status) values (%s, %s, 'lead')"
            " returning id",
            (org, name),
        )
        row = await cur.fetchone()
    assert row is not None
    company: uuid.UUID = row["id"]
    return company


async def add_follow_up(
    owner: AppConnection,
    org: uuid.UUID,
    *,
    contact: uuid.UUID | None,
    owner_user: uuid.UUID,
    due: date,
    kind: str = "manual",
    attempt: int | None = None,
    deal: uuid.UUID | None = None,
) -> uuid.UUID:
    async with in_context(owner, org_id=org):
        cur = await owner.execute(
            "insert into follow_ups (organization_id, contact_id, deal_id, owner_user_id, kind,"
            " attempt_number, due_date, original_due_date) values (%s, %s, %s, %s, %s, %s, %s, %s)"
            " returning id",
            (org, contact, deal, owner_user, kind, attempt, due, due),
        )
        row = await cur.fetchone()
    assert row is not None
    follow_up: uuid.UUID = row["id"]
    return follow_up


async def set_deleted(
    owner: AppConnection, org: uuid.UUID, table: str, record: uuid.UUID, on: bool
) -> None:
    query = {
        "people": "update people set deleted_at = case when %s then now() end where id = %s",
        "deals": "update deals set deleted_at = case when %s then now() end where id = %s",
    }[table]
    async with in_context(owner, org_id=org):
        await owner.execute(query, (on, record))


class Queue:
    def __init__(self, client: httpx.AsyncClient, slug: str) -> None:
        self.client = client
        self.base = f"/api/o/{slug}"

    async def get(self, **params: str) -> dict[str, Any]:
        response = await self.client.get(f"{self.base}/follow-ups/queue", params=params)
        assert response.status_code == 200, response.text
        body: dict[str, Any] = response.json()
        return body


def section(body: dict[str, Any], key: str) -> dict[str, Any]:
    found: dict[str, Any] = next(s for s in body["sections"] if s["key"] == key)
    return found


def contact_names(body: dict[str, Any], key: str) -> list[str]:
    return [r["contact"]["name"] for r in section(body, key)["rows"]]


def all_ids(body: dict[str, Any]) -> set[str]:
    return {r["follow_up"]["id"] for s in body["sections"] for r in s["rows"]}


@pytest.fixture
async def queue(
    client: httpx.AsyncClient, owner_conn: AppConnection, app_conn: AppConnection, world: World
) -> Queue:
    # Signed in at the real time, not THURSDAY: several tests call the API outside
    # clock.freeze, and a session last seen on THURSDAY is idle (7 days) from 10 December
    # on. Requests frozen to THURSDAY still pass: they come before last_seen_at.
    await as_user(app_conn, client, world.member)
    return Queue(client, await slug_of(owner_conn, world.org))


# --- sections -----------------------------------------------------------------------------


async def test_due_dates_land_in_overdue_today_and_upcoming_by_the_org_calendar(
    queue: Queue, owner_conn: AppConnection, world: World
) -> None:
    org, me = world.org, world.member
    overdue = await add_follow_up(
        owner_conn,
        org,
        contact=world.anna,
        owner_user=me,
        due=date(2026, 12, 1),
        kind="no_reply",
        attempt=2,
    )
    today = await add_follow_up(
        owner_conn, org, contact=world.bo, owner_user=me, due=date(2026, 12, 3), deal=world.deal
    )
    upcoming = await add_follow_up(
        owner_conn, org, contact=world.cilla, owner_user=me, due=date(2026, 12, 7)
    )
    # Beyond the next ten working days: in no section, but it is the next due date.
    await add_follow_up(owner_conn, org, contact=world.cilla, owner_user=me, due=date(2027, 2, 1))
    async with in_context(owner_conn, org_id=org):
        # A call on Friday 27 November: four working days before Thursday.
        await owner_conn.execute(
            "insert into outreach_events (organization_id, contact_id, type, channel,"
            " recipient_role, occurred_at, source, user_id)"
            " values (%s, %s, 'sent', 'phone', 'to', '2026-11-27 10:00+01', 'manual', %s)",
            (org, world.anna, me),
        )

    with clock.freeze(THURSDAY):
        body = await queue.get()

    assert body["today"] == "2026-12-03"
    assert body["max_attempts"] == 3
    assert body["next_due_date"] == "2026-12-01"
    # "Mina" (the default) has no ownerless section.
    assert [s["key"] for s in body["sections"]] == ["overdue", "today", "upcoming"]
    assert [(s["count"], s["has_more"]) for s in body["sections"]] == [(1, False)] * 3
    (late,) = section(body, "overdue")["rows"]
    assert late["follow_up"]["id"] == str(overdue)
    # "Försenad 2 arbetsdagar": Wednesday and Thursday.
    assert late["overdue_working_days"] == 2
    assert late["contact"] == {"id": str(world.anna), "name": "Anna Åkesson"}
    assert late["company"] == {"id": str(world.company), "name": "Exempel Grossisten AB"}
    assert late["deal"] is None
    last_contact = late["last_contact"]
    assert datetime.fromisoformat(last_contact.pop("occurred_at")) == datetime(
        2026, 11, 27, 9, tzinfo=UTC
    )
    assert last_contact == {"channel": "phone", "working_days_ago": 4, "subject": None}
    assert late["draft_opened"] is False and late["attempts"] is None
    assert late["owner"]["user_id"] == str(me) and late["owner"]["active"] is True
    assert late["owner"]["initials"] == "TP"
    assert late["follow_up"]["kind"] == "no_reply" and late["follow_up"]["updated_at"]
    (now,) = section(body, "today")["rows"]
    assert now["follow_up"]["id"] == str(today) and now["overdue_working_days"] == 0
    assert now["deal"] == {"id": str(world.deal), "name": "Attestro till Grossisten"}
    assert now["last_contact"] is None
    assert [r["follow_up"]["id"] for r in section(body, "upcoming")["rows"]] == [str(upcoming)]

    # The organization's own calendar: Wednesday 2 December becomes a day off.
    async with in_context(owner_conn, org_id=org):
        await owner_conn.execute(
            "insert into org_non_working_days (organization_id, start_date, end_date, label)"
            " values (%s, '2026-12-02', '2026-12-02', 'Studiedag')",
            (org,),
        )
    with clock.freeze(THURSDAY):
        body = await queue.get()
    assert section(body, "overdue")["rows"][0]["overdue_working_days"] == 1


async def test_a_final_review_counts_its_attempts_and_kind_filters(
    queue: Queue, owner_conn: AppConnection, world: World
) -> None:
    org, me = world.org, world.member
    review = await add_follow_up(
        owner_conn,
        org,
        contact=world.anna,
        owner_user=me,
        due=date(2026, 12, 3),
        kind="final_review",
        attempt=4,
    )
    manual = await add_follow_up(
        owner_conn, org, contact=world.bo, owner_user=me, due=date(2026, 12, 3)
    )
    with clock.freeze(THURSDAY):
        everything = await queue.get()
        automatic = await queue.get(kind="automatic")
        manual_only = await queue.get(kind="manual")
        invalid = await queue.client.get(f"{queue.base}/follow-ups/queue", params={"kind": "x"})
    rows = {r["follow_up"]["id"]: r for r in section(everything, "today")["rows"]}
    # "Inget svar efter 3 uppföljningar".
    assert rows[str(review)]["attempts"] == 3
    assert rows[str(manual)]["attempts"] is None
    assert all_ids(automatic) == {str(review)}
    assert all_ids(manual_only) == {str(manual)}
    assert invalid.status_code == 422


# --- filters ------------------------------------------------------------------------------


async def test_mina_alla_and_one_member(
    queue: Queue, owner_conn: AppConnection, world: World
) -> None:
    org = world.org
    mine = await add_follow_up(
        owner_conn, org, contact=world.anna, owner_user=world.member, due=date(2026, 12, 3)
    )
    theirs = await add_follow_up(
        owner_conn, org, contact=world.bo, owner_user=world.other_member, due=date(2026, 12, 3)
    )
    with clock.freeze(THURSDAY):
        mina = await queue.get(owner="me")
        alla = await queue.get(owner="all")
        one = await queue.get(owner=str(world.other_member))
        malformed = await queue.client.get(
            f"{queue.base}/follow-ups/queue", params={"owner": "nobody"}
        )
    assert all_ids(mina) == {str(mine)}
    assert all_ids(alla) == {str(mine), str(theirs)}
    assert [s["key"] for s in alla["sections"]] == ["overdue", "today", "upcoming", "ownerless"]
    assert section(alla, "ownerless")["count"] == 0
    assert all_ids(one) == {str(theirs)}
    assert malformed.status_code == 422
    assert malformed.json()["error"]["code"] == "invalid_field"


async def test_search_has_no_accent_folding_and_names_sort_the_swedish_way(
    queue: Queue, owner_conn: AppConnection, world: World
) -> None:
    org, me = world.org, world.member
    orebro = await add_company(owner_conn, org, "Örebro Exempel AB")
    names = [
        ("Örjan", "Lind", None),
        ("Åsa", "Berg", None),
        ("Zara", "Holm", None),
        ("Ärla", "Ek", None),
        ("Olle", "Ost", None),
        ("Kalle", "Persson", orebro),
    ]
    for first, last, company in names:
        person = await add_person(owner_conn, org, first, last, company)
        await add_follow_up(owner_conn, org, contact=person, owner_user=me, due=date(2026, 12, 3))

    with clock.freeze(THURSDAY):
        everyone = await queue.get()
        small = await queue.get(q="ö")
        capital = await queue.get(q="Ö")
        company = await queue.get(q="örebro exempel")
        folded = await queue.get(q="ore")

    # Å, Ä and Ö come after Z.
    assert contact_names(everyone, "today") == [
        "Kalle Persson",
        "Olle Ost",
        "Zara Holm",
        "Åsa Berg",
        "Ärla Ek",
        "Örjan Lind",
    ]
    # "ö" finds Örjan and the contact at Örebro Exempel AB, not Olle Ost.
    assert contact_names(small, "today") == ["Kalle Persson", "Örjan Lind"]
    assert contact_names(capital, "today") == ["Kalle Persson", "Örjan Lind"]
    assert contact_names(company, "today") == ["Kalle Persson"]
    (row,) = section(company, "today")["rows"]
    assert row["company"] == {"id": str(orebro), "name": "Örebro Exempel AB"}
    # å, ä and ö are letters of their own: "ore" is not "öre".
    assert contact_names(folded, "today") == []


async def test_soft_deleted_contacts_and_deals_hide_their_follow_ups_until_restored(
    queue: Queue, owner_conn: AppConnection, world: World
) -> None:
    org, me = world.org, world.member
    by_contact = await add_follow_up(
        owner_conn, org, contact=world.cilla, owner_user=me, due=date(2026, 12, 3)
    )
    by_deal = await add_follow_up(
        owner_conn, org, contact=None, deal=world.deal, owner_user=me, due=date(2026, 12, 3)
    )
    deleted = await add_follow_up(
        owner_conn, org, contact=world.bo, owner_user=me, due=date(2026, 12, 3)
    )
    async with in_context(owner_conn, org_id=org):
        await owner_conn.execute(
            "update follow_ups set deleted_at = now() where id = %s", (deleted,)
        )
    with clock.freeze(THURSDAY):
        before = await queue.get()
        await set_deleted(owner_conn, org, "people", world.cilla, True)
        await set_deleted(owner_conn, org, "deals", world.deal, True)
        hidden = await queue.get()
        await set_deleted(owner_conn, org, "people", world.cilla, False)
        await set_deleted(owner_conn, org, "deals", world.deal, False)
        restored = await queue.get()
    assert all_ids(before) == {str(by_contact), str(by_deal)}
    # A deal-only follow-up is named by its deal.
    deal_row = next(r for r in section(before, "today")["rows"] if r["contact"] is None)
    assert deal_row["deal"]["name"] == "Attestro till Grossisten"
    assert all_ids(hidden) == set()
    assert all_ids(restored) == {str(by_contact), str(by_deal)}


async def test_a_deactivated_members_follow_ups_are_ownerless_with_alla(
    queue: Queue, owner_conn: AppConnection, world: World
) -> None:
    org = world.org
    orphan = await add_follow_up(
        owner_conn, org, contact=world.anna, owner_user=world.other_member, due=date(2026, 12, 1)
    )
    mine = await add_follow_up(
        owner_conn, org, contact=world.bo, owner_user=world.member, due=date(2026, 12, 1)
    )
    async with in_context(owner_conn, org_id=org):
        await owner_conn.execute(
            "update memberships set status = 'deactivated' where organization_id = %s"
            " and user_id = %s",
            (org, world.other_member),
        )
    with clock.freeze(THURSDAY):
        alla = await queue.get(owner="all")
        theirs = await queue.get(owner=str(world.other_member))
    ownerless = section(alla, "ownerless")
    assert ownerless["count"] == 1
    (row,) = ownerless["rows"]
    assert row["follow_up"]["id"] == str(orphan) and row["owner"]["active"] is False
    # Only there, not also in the date sections.
    assert [r["follow_up"]["id"] for r in section(alla, "overdue")["rows"]] == [str(mine)]
    # Looking at that member alone shows the row by its date.
    assert [r["follow_up"]["id"] for r in section(theirs, "overdue")["rows"]] == [str(orphan)]


async def test_the_overdue_section_shows_50_and_all_of_them_on_request(
    queue: Queue, owner_conn: AppConnection, world: World
) -> None:
    org, me = world.org, world.member
    async with in_context(owner_conn, org_id=org):
        await owner_conn.execute(
            "insert into follow_ups (organization_id, contact_id, owner_user_id, kind, due_date,"
            " original_due_date) select %s, %s, %s, 'manual', d, d"
            " from generate_series('2026-10-01'::date, '2026-10-01'::date + 62, '1 day') d",
            (org, world.cilla, me),
        )
    with clock.freeze(THURSDAY):
        first = await queue.get()
        full = await queue.get(section="overdue")
    overdue = section(first, "overdue")
    assert (overdue["count"], overdue["has_more"], len(overdue["rows"])) == (63, True, 50)
    # Oldest first.
    assert overdue["rows"][0]["follow_up"]["due_date"] == "2026-10-01"
    everything = section(full, "overdue")
    assert (everything["count"], everything["has_more"], len(everything["rows"])) == (63, False, 63)


async def test_the_empty_queue_names_the_next_due_date(
    queue: Queue, owner_conn: AppConnection, world: World
) -> None:
    with clock.freeze(THURSDAY):
        empty = await queue.get()
    assert empty["next_due_date"] is None
    assert [s["count"] for s in empty["sections"]] == [0, 0, 0]
    await add_follow_up(
        owner_conn, world.org, contact=world.anna, owner_user=world.member, due=date(2027, 3, 1)
    )
    with clock.freeze(THURSDAY):
        later = await queue.get()
    assert later["next_due_date"] == "2027-03-01"
    assert [s["count"] for s in later["sections"]] == [0, 0, 0]


# --- the side panel -----------------------------------------------------------------------


async def test_the_side_panel_shows_the_contact_and_the_last_three_outreach_events(
    queue: Queue, owner_conn: AppConnection, world: World
) -> None:
    org = world.org
    async with in_context(owner_conn, org_id=org):
        await owner_conn.execute(
            "update people set job_title = 'Inköpschef', phone = '+46701740605' where id = %s",
            (world.anna,),
        )
        await owner_conn.execute(
            "insert into person_emails (organization_id, person_id, email, is_primary)"
            " values (%s, %s, 'anna.akesson@exempel.test', true)",
            (org, world.anna),
        )
        # The panel shows the status as the organization names it, not its code.
        await owner_conn.execute(
            "insert into field_options (organization_id, object_type, field_key, value,"
            " label, position) values (%s, 'person', 'outreach_status', 'not_contacted',"
            " 'Ej kontaktad', 0)",
            (org,),
        )
        for day, source, subject in [
            (20, "manual", "Ringde"),
            (23, "graph", "Offert"),
            (24, "manual", "Möte"),
            (25, "manual", "Lunch"),
        ]:
            await owner_conn.execute(
                "insert into outreach_events (organization_id, contact_id, type, channel,"
                " recipient_role, occurred_at, source, subject)"
                " values (%s, %s, 'sent', 'email', 'to', %s, %s, %s)",
                (org, world.anna, datetime(2026, 11, day, 9, tzinfo=UTC), source, subject),
            )
    response = await queue.client.get(f"{queue.base}/follow-ups/queue/contacts/{world.anna}/recent")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["contact"] == {
        "id": str(world.anna),
        "name": "Anna Åkesson",
        "title": "Inköpschef",
        "company": {"id": str(world.company), "name": "Exempel Grossisten AB"},
        "email": "anna.akesson@exempel.test",
        "phone": "+46701740605",
        "status": "Ej kontaktad",
    }
    # The newest three; a logged entry's subject is shown, a synced one only through its
    # message and the sender's share level (#80, #384): this one has no message.
    assert [(e["occurred_at"][:10], e["source"], e["subject"]) for e in body["outreach"]] == [
        ("2026-11-25", "manual", "Lunch"),
        ("2026-11-24", "manual", "Möte"),
        ("2026-11-23", "graph", None),
    ]

    await set_deleted(owner_conn, org, "people", world.anna, True)
    trashed = await queue.client.get(f"{queue.base}/follow-ups/queue/contacts/{world.anna}/recent")
    assert trashed.status_code == 404


# --- isolation ----------------------------------------------------------------------------


async def test_another_organizations_member_and_contact_show_nothing_of_it(
    queue: Queue, owner_conn: AppConnection, world: World
) -> None:
    other = await build_world(owner_conn, "Annan Förening")
    theirs = await add_follow_up(
        owner_conn, other.org, contact=other.anna, owner_user=other.member, due=date(2026, 12, 3)
    )
    mine = await add_follow_up(
        owner_conn, world.org, contact=world.anna, owner_user=world.member, due=date(2026, 12, 3)
    )
    with clock.freeze(THURSDAY):
        by_their_member = await queue.client.get(
            f"{queue.base}/follow-ups/queue", params={"owner": str(other.member)}
        )
        everybody = await queue.get(owner="all")
    assert by_their_member.status_code == 200
    assert all_ids(by_their_member.json()) == set()
    assert str(theirs) not in by_their_member.text and str(other.anna) not in by_their_member.text
    assert all_ids(everybody) == {str(mine)}
    assert str(theirs) not in str(everybody)

    panel = await queue.client.get(f"{queue.base}/follow-ups/queue/contacts/{other.anna}/recent")
    assert panel.status_code == 404


# --- response time ------------------------------------------------------------------------


async def test_the_queue_answers_quickly_with_2000_open_follow_ups(
    queue: Queue, owner_conn: AppConnection, world: World
) -> None:
    org = world.org
    owners = [world.member, world.other_member, world.admin]
    async with in_context(owner_conn, org_id=org):
        await owner_conn.execute(
            "insert into people (organization_id, first_name, last_name, company_id,"
            " outreach_status)"
            " select %s, 'Kontakt', 'Nummer ' || n, case when n %% 2 = 0 then %s::uuid end,"
            " 'contacted' from generate_series(1, 500) n",
            (org, world.company),
        )
        await owner_conn.execute(
            "insert into outreach_events (organization_id, contact_id, type, channel,"
            " recipient_role, occurred_at, source)"
            " select %s, p.id, 'sent', 'email', 'to', '2026-11-20 09:00+00', 'manual'"
            " from people p where p.organization_id = %s and p.first_name = 'Kontakt'",
            (org, org),
        )
        await owner_conn.execute(
            "insert into follow_ups (organization_id, contact_id, owner_user_id, kind, due_date,"
            " original_due_date)"
            " select %s, p.id, (%s::uuid[])[1 + (k %% 3)], 'manual',"
            " '2026-11-01'::date + (k %% 60), '2026-11-01'::date + (k %% 60)"
            " from (select id, row_number() over (order by id) as r from people"
            "       where organization_id = %s and first_name = 'Kontakt') p"
            " cross join generate_series(1, 4) g(i)"
            " cross join lateral (select (p.r * 4 + g.i)::int as k) x",
            (org, owners, org),
        )
        cur = await owner_conn.execute(
            "select count(*) as n from follow_ups where organization_id = %s and status = 'open'",
            (org,),
        )
        row = await cur.fetchone()
    assert row is not None and row["n"] == 2000
    # A live database has statistics (autovacuum); a freshly seeded one gets them here, or
    # the planner takes the tables for empty.
    await owner_conn.execute(
        "analyze people, companies, deals, follow_ups, outreach_events, memberships"
    )

    timings = []
    with clock.freeze(THURSDAY):
        await queue.get(owner="all")  # warm up the connection and the plan
        for _ in range(7):
            started = time.perf_counter()
            body = await queue.get(owner="all", q="kontakt")
            timings.append(time.perf_counter() - started)
    assert sum(s["count"] for s in body["sections"]) > 0
    # 300 ms on a developer machine (the issue's budget); shared CI runners get slack.
    on_ci = bool(os.environ.get("CI"))  # noqa: TID251 - the runner's marker, not a setting
    budget = 1.5 if on_ci else 0.3
    assert statistics.median(timings) < budget, timings
