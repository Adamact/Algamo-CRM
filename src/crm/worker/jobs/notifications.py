"""`generate_daily_notifications` (#96): task_due, final_review_due and the daily summary,
every 15 minutes.

Per organization, in its own `system_tx` (actor System): crm.notifications.daily decides
from the organization's local time and calendar whether today's notifications are due, and
its dedupe keys make every run after the first a no-op. In-app only: nothing is sent (R1).
"""

from typing import Any
from uuid import UUID

from arq.cron import cron

from crm.core import clock
from crm.core.db import Database
from crm.notifications.daily import generate_for_org
from crm.tenant.tx import system_tx
from crm.worker.heartbeat import job_heartbeat
from crm.worker.job import JobContext, job


async def _run(db: Database, org_id: UUID) -> dict[str, Any]:
    async with system_tx(db, org_id) as conn:
        return await generate_for_org(conn, org_id, clock.now())


@job(org_scoped=True, max_tries=3)
async def generate_daily_notifications_for_org(ctx: JobContext, *, org_id: str) -> dict[str, Any]:
    """One organization."""
    return await _run(ctx["db"], UUID(org_id))


@job(max_tries=3, timeout_seconds=840)
@job_heartbeat("daily_notifications", expected_interval_minutes=15)
async def generate_daily_notifications(ctx: JobContext) -> dict[str, Any]:
    """Every organization, one transaction each."""
    db: Database = ctx["db"]
    async with db.transaction() as conn:
        # Every organization that is not archived (the follow-up job's list, #88).
        cur = await conn.execute("select org_id from crm_follow_up_job_orgs() as org_id")
        org_ids = [row["org_id"] for row in await cur.fetchall()]
    created = 0
    for org_id in org_ids:
        created += (await _run(db, org_id))["created"]
    return {"organizations": len(org_ids), "created": created}


functions = [generate_daily_notifications_for_org, generate_daily_notifications]
cron_jobs = [
    cron(
        generate_daily_notifications,
        name="cron:daily_notifications",
        minute={1, 16, 31, 46},
        second=0,
    )
]
