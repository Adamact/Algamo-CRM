"""`membership_expiry` (#32): deactivate memberships whose "Åtkomst till och med" has
passed, hourly. Each organization is handled in its own `system_tx`, against its own local
date; the actor is the system and the audit row says `reason: access_until`. The last
owner is never deactivated. Nothing is sent (R1): admins see a banner in the app."""

from typing import Any
from uuid import UUID
from zoneinfo import ZoneInfo

from arq.cron import cron

from crm.core import clock
from crm.core.db import Database
from crm.tenant.members import deactivate_expired
from crm.tenant.tx import system_tx
from crm.worker.heartbeat import job_heartbeat
from crm.worker.job import JobContext, job


async def expire_org(db: Database, org_id: UUID) -> dict[str, int]:
    async with system_tx(db, org_id) as conn:
        cur = await conn.execute("select time_zone from organizations where id = %s", (org_id,))
        row = await cur.fetchone()
        if row is None:
            return {"deactivated": 0, "last_owner_kept": 0}
        today = clock.today(ZoneInfo(row["time_zone"]))
        return await deactivate_expired(conn, org_id, today)


@job(org_scoped=True, max_tries=3)
async def membership_expiry(ctx: JobContext, *, org_id: str) -> dict[str, int]:
    """One organization."""
    return await expire_org(ctx["db"], UUID(org_id))


@job(max_tries=3, timeout_seconds=900)
@job_heartbeat("membership_expiry", expected_interval_minutes=60)
async def membership_expiry_sweep(ctx: JobContext) -> dict[str, Any]:
    """Every organization, one transaction each."""
    db: Database = ctx["db"]
    async with db.transaction() as conn:
        cur = await conn.execute("select org_id from crm_membership_expiry_orgs() as org_id")
        org_ids = [row["org_id"] for row in await cur.fetchall()]
    deactivated = kept = 0
    for org_id in org_ids:
        result = await expire_org(db, org_id)
        deactivated += result["deactivated"]
        kept += result["last_owner_kept"]
    return {"organizations": len(org_ids), "deactivated": deactivated, "last_owner_kept": kept}


functions = [membership_expiry, membership_expiry_sweep]
cron_jobs = [cron(membership_expiry_sweep, name="cron:membership_expiry", minute=7, second=0)]
