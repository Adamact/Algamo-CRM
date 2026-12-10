"""The daily notifications job (#96): task_due, final_review_due and the daily summary,
once per member and working day after 07:00 org-local time, never on a weekend or an afton
the organization does not work, and never twice, also when two runs overlap."""

import asyncio
import uuid
from datetime import UTC, date, datetime
from typing import Any

import pytest

from crm.core import clock
from crm.core.db import Database
from crm.worker.jobs.notifications import generate_daily_notifications_for_org
from integration.conftest import AppConnection
from integration.follow_ups.test_engine import World, build_world, db  # noqa: F401
from integration.notifications.test_producers import notifications_of
from integration.tenancy import in_context

pytestmark = pytest.mark.integration

# Thursday 3 December 2026; Stockholm is UTC+1 in winter.
BEFORE_SEVEN = datetime(2026, 12, 3, 5, 30, tzinfo=UTC)  # 06:30 local
THURSDAY_MORNING = datetime(2026, 12, 3, 7, 30, tzinfo=UTC)  # 08:30 local
THURSDAY_NOON = datetime(2026, 12, 3, 11, 0, tzinfo=UTC)
FRIDAY_MORNING = datetime(2026, 12, 4, 8, 0, tzinfo=UTC)
SATURDAY = datetime(2026, 12, 5, 9, 0, tzinfo=UTC)
JULAFTON = datetime(2026, 12, 24, 9, 0, tzinfo=UTC)  # a Thursday; not worked by default


@pytest.fixture
async def world(owner_conn: AppConnection) -> World:
    w = await build_world(owner_conn, "Notiser AB")
    async with in_context(owner_conn, org_id=w.org):
        for contact, kind, due in (
            (w.anna, "manual", date(2026, 12, 1)),  # overdue
            (w.bo, "manual", date(2026, 12, 3)),  # today
            (w.cilla, "final_review", date(2026, 12, 2)),  # overdue, final review
        ):
            await owner_conn.execute(
                "insert into follow_ups (organization_id, contact_id, owner_user_id, kind,"
                " due_date, original_due_date) values (%s, %s, %s, %s, %s, %s)",
                (w.org, contact, w.member, kind, due, due),
            )
        for title, due in (("Idag", date(2026, 12, 3)), ("Försenad", date(2026, 12, 1))):
            await owner_conn.execute(
                "insert into tasks (organization_id, title, due_date, assignee_user_id)"
                " values (%s, %s, %s, %s)",
                (w.org, title, due, w.member),
            )
    return w


async def run(db: Database, org: uuid.UUID, at: datetime) -> dict[str, Any]:  # noqa: F811
    with clock.freeze(at):
        result: dict[str, Any] = await generate_daily_notifications_for_org(
            {"db": db}, org_id=str(org)
        )
    return result


async def task_id(owner: AppConnection, org: uuid.UUID, title: str) -> uuid.UUID:
    async with in_context(owner, org_id=org):
        cur = await owner.execute(
            "select id from tasks where organization_id = %s and title = %s", (org, title)
        )
        row = await cur.fetchone()
    assert row is not None
    found: uuid.UUID = row["id"]
    return found


async def test_after_07_on_a_working_day_each_notification_is_made_once(
    owner_conn: AppConnection,
    db: Database,  # noqa: F811
    world: World,
) -> None:
    early = await run(db, world.org, BEFORE_SEVEN)
    assert early["skipped"] == "before_07" and early["created"] == 0
    assert await notifications_of(owner_conn, world.org, world.member) == []

    first = await run(db, world.org, THURSDAY_MORNING)
    assert first == {"date": "2026-12-03", "skipped": None, "created": 3}
    mine = {n["type"]: n for n in await notifications_of(owner_conn, world.org, world.member)}
    today_task = await task_id(owner_conn, world.org, "Idag")
    # One transaction: one created_at, so compare by type.
    assert {t: (n["params"], n["dedupe_key"]) for t, n in mine.items()} == {
        "task_due": ({}, f"task_due:{today_task}:2026-12-03"),
        "final_review_due": ({"count": 1}, "final_review:2026-12-03"),
        # Anna and Cilla are overdue, Bo is today; both tasks are due by today.
        "daily_summary": ({"due": 3, "overdue": 2, "tasks": 2}, "summary:2026-12-03"),
    }
    assert (mine["task_due"]["entity_type"], mine["task_due"]["entity_id"]) == ("task", today_task)
    assert mine["task_due"]["link_path"] == "/uppgifter"
    assert mine["daily_summary"]["link_path"] == mine["final_review_due"]["link_path"]
    assert mine["daily_summary"]["link_path"] == "/follow-ups"
    assert all(n["actor_user_id"] is None for n in mine.values())
    # Nothing is due for the other members: no summary.
    assert await notifications_of(owner_conn, world.org, world.other_member) == []
    assert await notifications_of(owner_conn, world.org, world.admin) == []

    # The day is done: a task made at noon and due today gives no task_due that afternoon.
    async with in_context(owner_conn, org_id=world.org):
        await owner_conn.execute(
            "insert into tasks (organization_id, title, due_date, assignee_user_id)"
            " values (%s, 'Ny idag', %s, %s)",
            (world.org, date(2026, 12, 3), world.member),
        )
    again = await run(db, world.org, THURSDAY_NOON)
    assert again == {"date": "2026-12-03", "skipped": "already_done", "created": 0}
    assert len(await notifications_of(owner_conn, world.org, world.member)) == 3


async def test_two_overlapping_runs_make_no_duplicates(
    owner_conn: AppConnection,
    db: Database,  # noqa: F811
    world: World,
) -> None:
    # One freeze around both runs. A freeze inside each run would be undone out of order
    # (the first to finish unfreezes, the second restores the frozen time), leaving the
    # clock frozen for every later test on this xdist worker.
    with clock.freeze(FRIDAY_MORNING):
        results = await asyncio.gather(
            generate_daily_notifications_for_org({"db": db}, org_id=str(world.org)),
            generate_daily_notifications_for_org({"db": db}, org_id=str(world.org)),
        )
    # Friday: no task is due that day, so the final review and the summary. The second run
    # waits on the day's claim and then skips.
    assert sorted(r["created"] for r in results) == [0, 2]
    assert sorted(str(r["skipped"]) for r in results) == ["None", "already_done"]
    mine = await notifications_of(owner_conn, world.org, world.member)
    assert sorted(n["dedupe_key"] for n in mine) == [
        "final_review:2026-12-04",
        "summary:2026-12-04",
    ]


@pytest.mark.parametrize("at", [JULAFTON, SATURDAY], ids=["julafton", "saturday"])
async def test_nothing_on_julafton_or_a_weekend(
    owner_conn: AppConnection,
    db: Database,  # noqa: F811
    world: World,
    at: datetime,
) -> None:
    result = await run(db, world.org, at)
    assert result["skipped"] == "non_working_day" and result["created"] == 0
    assert await notifications_of(owner_conn, world.org, world.member) == []


async def test_a_type_turned_off_is_not_made(
    owner_conn: AppConnection,
    db: Database,  # noqa: F811
    world: World,
) -> None:
    async with in_context(owner_conn, org_id=world.org):
        await owner_conn.execute(
            "insert into notification_preferences (organization_id, user_id, type, enabled)"
            " values (%s, %s, 'daily_summary', false)",
            (world.org, world.member),
        )
    await run(db, world.org, THURSDAY_MORNING)
    mine = await notifications_of(owner_conn, world.org, world.member)
    assert sorted(n["type"] for n in mine) == ["final_review_due", "task_due"]
