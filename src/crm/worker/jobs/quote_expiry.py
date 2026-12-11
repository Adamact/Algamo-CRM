"""`quote_expiry` (#121): offert expiry and reminders, daily at 06:00 Europe/Stockholm.

Per organization, in its own `system_tx` (row-level security applies; actor System):
sent quotes whose "Giltig till" has passed become `expired`, and every sent quote whose
reminder date has come gets its "Följ upp idag" item (crm.kunder.quote_reminders). Dates
are the organization's local dates and working days come from its calendar. A second run
the same day changes nothing. It prepares work for people and never sends (R1, R8).
"""

from typing import Any
from uuid import UUID

from arq.cron import cron

from crm.core.db import Database
from crm.kunder.quote_reminders import run_for_org
from crm.tenant.tx import system_tx
from crm.worker.heartbeat import job_heartbeat
from crm.worker.job import JobContext, job


async def _run(db: Database, org_id: UUID) -> dict[str, int]:
    async with system_tx(db, org_id) as conn:
        return await run_for_org(conn, org_id)


@job(org_scoped=True, max_tries=3)
async def quote_expiry(ctx: JobContext, *, org_id: str) -> dict[str, int]:
    """One organization."""
    return await _run(ctx["db"], UUID(org_id))


@job(max_tries=3, timeout_seconds=900)
@job_heartbeat("quote_expiry", expected_interval_minutes=24 * 60)
async def quote_expiry_sweep(ctx: JobContext) -> dict[str, Any]:
    """Every organization, one transaction each (ids from the follow-up job's list of
    organizations, `crm_follow_up_job_orgs()`)."""
    db: Database = ctx["db"]
    async with db.transaction() as conn:
        cur = await conn.execute("select org_id from crm_follow_up_job_orgs() as org_id")
        org_ids = [row["org_id"] for row in await cur.fetchall()]
    expired = reminders = 0
    for org_id in org_ids:
        result = await _run(db, org_id)
        expired += result["expired"]
        reminders += result["reminders"]
    return {"organizations": len(org_ids), "expired": expired, "reminders": reminders}


functions = [quote_expiry, quote_expiry_sweep]
cron_jobs = [cron(quote_expiry_sweep, name="cron:quote_expiry", hour=6, minute=0, second=0)]
