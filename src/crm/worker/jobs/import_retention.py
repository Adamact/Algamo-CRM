"""`import_retention` (#54): expire stale import drafts and purge committed staging data
past the undo window, daily at 03:15 Europe/Stockholm. Not reachable over HTTP."""

from typing import Any

from arq.cron import cron

from crm.imports.retention import run_retention
from crm.worker.heartbeat import job_heartbeat
from crm.worker.job import JobContext, job


@job(max_tries=3, timeout_seconds=1800)
@job_heartbeat("import_retention", expected_interval_minutes=24 * 60)
async def import_retention(ctx: JobContext) -> dict[str, Any]:
    return await run_retention(ctx["db"])


functions = [import_retention]
cron_jobs = [cron(import_retention, name="cron:import_retention", hour=3, minute=15, second=0)]
