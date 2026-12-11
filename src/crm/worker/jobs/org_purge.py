"""`org_purge` (#118): daily, delete every organization whose offboarding grace period
has ended (crm.tenant.offboarding.purge_org). Batches of 1,000 rows, each in its own
transaction with a 60-second statement timeout; an interrupted run is resumed by the next
one. Nothing is sent (R1): the operator sends the deletion certificate from their own mail
client."""

from typing import Any

from arq.cron import cron

from crm.core.db import Database
from crm.tenant.offboarding import run_purge
from crm.worker.heartbeat import job_heartbeat
from crm.worker.job import JobContext, job


@job(max_tries=3, timeout_seconds=3600)
@job_heartbeat("org_purge", expected_interval_minutes=24 * 60)
async def org_purge(ctx: JobContext) -> dict[str, Any]:
    db: Database = ctx["db"]
    return await run_purge(db, ctx["settings"])


functions = [org_purge]
cron_jobs = [cron(org_purge, name="cron:org_purge", hour=2, minute=50, second=0)]
