"""`support_access_expiry` (#33): every 5 minutes, write `support.expired` for each
support grant that ran out without being revoked, and mark it (`expired_logged_at`).

Access itself ends at `expires_at` without this job: `get_org_context` re-checks the
grant on every request. The job only puts the expiry in the organization's audit log.
Organizations come from `crm_support_expiry_orgs()` (ids only), then one `system_tx`
each. Nothing is sent (R1)."""

from typing import Any

from arq.cron import cron

from crm.core.db import Database
from crm.tenant.support_access import expiry_orgs, log_expired
from crm.worker.heartbeat import job_heartbeat
from crm.worker.job import JobContext, job


@job(max_tries=3, timeout_seconds=300)
@job_heartbeat("support_access_expiry", expected_interval_minutes=5)
async def support_access_expiry(ctx: JobContext) -> dict[str, Any]:
    db: Database = ctx["db"]
    org_ids = await expiry_orgs(db)
    expired = 0
    for org_id in org_ids:
        expired += await log_expired(db, org_id)
    return {"organizations": len(org_ids), "expired": expired}


functions = [support_access_expiry]
cron_jobs = [
    cron(
        support_access_expiry,
        name="cron:support_access_expiry",
        minute=set(range(1, 60, 5)),
        second=0,
    )
]
