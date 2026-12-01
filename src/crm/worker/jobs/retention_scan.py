"""`retention_scan` (#117): flag contacts with no activity for the organization's
retention period, daily at 03:30 Europe/Stockholm. It flags for an admin's review and
never deletes anything (R4). Not reachable over HTTP."""

from typing import Any

from arq.cron import cron

from crm.privacy.retention import run_scan
from crm.worker.heartbeat import job_heartbeat
from crm.worker.job import JobContext, job


@job(max_tries=3, timeout_seconds=1800)
@job_heartbeat("retention_scan", expected_interval_minutes=24 * 60)
async def retention_scan(ctx: JobContext) -> dict[str, Any]:
    return await run_scan(ctx["db"])


functions = [retention_scan]
cron_jobs = [cron(retention_scan, name="cron:retention_scan", hour=3, minute=30, second=0)]
