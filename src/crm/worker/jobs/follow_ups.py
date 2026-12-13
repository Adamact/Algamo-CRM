"""`compute_follow_up_due` (#88): keep follow-ups and their due dates right, every 10
minutes and on demand after "Ja, räkna om".

Per organization, in its own `system_tx` (actor System): apply outreach events the engine
has not applied yet, then recompute the follow-ups flagged after a change of the calendar
or the rules (crm.follow_ups.recompute). It prepares work for people and never sends
anything (R8).
"""

from typing import Any
from uuid import UUID

from arq.cron import cron

from crm.core.db import Database
from crm.follow_ups.recompute import run_for_org
from crm.tenant.tx import system_tx
from crm.worker.heartbeat import job_heartbeat
from crm.worker.job import JobContext, job


def job_id_for(org_id: UUID | str) -> str:
    """The id an on-demand run is enqueued with, so a second click does not queue a second."""
    return f"follow-ups-due:{org_id}"


async def _run(db: Database, org_id: UUID) -> dict[str, int]:
    async with system_tx(db, org_id) as conn:
        return await run_for_org(conn, org_id)


@job(org_scoped=True, max_tries=3, repeatable=True)
async def compute_follow_up_due(ctx: JobContext, *, org_id: str) -> dict[str, int]:
    """One organization."""
    return await _run(ctx["db"], UUID(org_id))


@job(max_tries=3, timeout_seconds=540)
@job_heartbeat("followup_due", expected_interval_minutes=10)
async def compute_follow_up_due_sweep(ctx: JobContext) -> dict[str, Any]:
    """Every organization, one transaction each."""
    db: Database = ctx["db"]
    async with db.transaction() as conn:
        cur = await conn.execute("select org_id from crm_follow_up_job_orgs() as org_id")
        org_ids = [row["org_id"] for row in await cur.fetchall()]
    applied = recomputed = 0
    for org_id in org_ids:
        result = await _run(db, org_id)
        applied += result["events_applied"]
        recomputed += result["recomputed"]
    return {"organizations": len(org_ids), "events_applied": applied, "recomputed": recomputed}


functions = [compute_follow_up_due, compute_follow_up_due_sweep]
cron_jobs = [
    cron(
        compute_follow_up_due_sweep,
        name="cron:follow_up_due",
        minute={3, 13, 23, 33, 43, 53},
        second=0,
    )
]
