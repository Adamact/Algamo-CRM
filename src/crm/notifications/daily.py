"""Date-based notifications (#96), made by the `generate_daily_notifications` job.

Per organization, at the first run after 07:00 local time on a working day of its calendar
(#86; never on a weekend, a holiday or an afton the organization does not work), for each
active member:

    task_due          one per task of theirs due today
    final_review_due  their final-review follow-ups due today or earlier, with the count
    daily_summary     "Dagens uppföljning: 5 att följa upp (2 försenade) · 3 uppgifter att
                      göra", linking to Följ upp idag; tasks count those due today or
                      earlier, as the Uppgifter badge does; not made when every count is zero

That run adds a `notification_daily_runs` row for the org-local date in the same
transaction, and every later run that day skips the organization: the notifications are a
morning digest, so a task created at 14:00 and due today makes no task_due that afternoon.
Two overlapping runs wait on the row's key, and the second skips. If the worker was down at
07:00, the first run after it comes back does the day's work. The dedupe keys, which carry
the date ("summary:2026-12-03"), are a second guard against duplicates.
"""

from datetime import date, datetime, time
from typing import Any
from uuid import UUID
from zoneinfo import ZoneInfo

from crm.follow_ups import queue
from crm.follow_ups.engine import org_calendar_at
from crm.kunder.tasks import open_tasks_of_org
from crm.notifications.service import NewNotification, notify
from crm.tenant.tx import Connection

DAILY_FROM = time(7, 0)
QUEUE = "/follow-ups"
TASKS = "/uppgifter"


async def _active_members(conn: Connection, org_id: UUID) -> list[UUID]:
    cur = await conn.execute(
        "select user_id from memberships where organization_id = %s and status = 'active'"
        " order by user_id",
        (org_id,),
    )
    return [row["user_id"] for row in await cur.fetchall()]


async def _for_member(conn: Connection, org_id: UUID, user_id: UUID, today: date) -> int:
    created = 0
    day = today.isoformat()
    tasks = await open_tasks_of_org(conn, org_id, assignee_user_id=user_id, due_on_or_before=today)
    for task in tasks:
        if task["due_date"] != today:
            continue
        created += await _made(
            conn,
            org_id,
            NewNotification(
                recipient_user_id=user_id,
                type="task_due",
                link_path=TASKS,
                entity=("task", task["id"]),
                dedupe_key=f"task_due:{task['id']}:{day}",
            ),
        )
    final = await queue.due_counts(conn, org_id, user_id, today, kinds=["final_review"])
    if final.total:
        created += await _made(
            conn,
            org_id,
            NewNotification(
                recipient_user_id=user_id,
                type="final_review_due",
                link_path=QUEUE,
                params={"count": final.total},
                dedupe_key=f"final_review:{day}",
            ),
        )
    due = await queue.due_counts(conn, org_id, user_id, today)
    if due.total or tasks:
        created += await _made(
            conn,
            org_id,
            NewNotification(
                recipient_user_id=user_id,
                type="daily_summary",
                link_path=QUEUE,
                params={"due": due.total, "overdue": due.overdue, "tasks": len(tasks)},
                dedupe_key=f"summary:{day}",
            ),
        )
    return created


_CLAIM_DAY = (
    "insert into notification_daily_runs (organization_id, run_date) values (%s, %s)"
    " on conflict (organization_id, run_date) do nothing returning run_date"
)


async def _made(conn: Connection, org_id: UUID, new: NewNotification) -> int:
    return 1 if await notify(conn, org_id, new) else 0


async def generate_for_org(conn: Connection, org_id: UUID, now: datetime) -> dict[str, Any]:
    """One organization, in the caller's transaction (the job's `system_tx`)."""
    org_calendar = await org_calendar_at(conn, org_id, now)
    local = now.astimezone(ZoneInfo(org_calendar.timezone))
    today = local.date()
    if local.time() < DAILY_FROM:
        return {"date": today.isoformat(), "skipped": "before_07", "created": 0}
    if not org_calendar.calendar.is_working_day(today):
        return {"date": today.isoformat(), "skipped": "non_working_day", "created": 0}
    claimed = await conn.execute(_CLAIM_DAY, (org_id, today))
    if await claimed.fetchone() is None:
        return {"date": today.isoformat(), "skipped": "already_done", "created": 0}
    created = 0
    for user_id in await _active_members(conn, org_id):
        created += await _for_member(conn, org_id, user_id, today)
    return {"date": today.isoformat(), "skipped": None, "created": created}
