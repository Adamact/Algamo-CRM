"""Inkommande formulär (#123).

- `process_inbound_submission(org_id, submission_id)`: enqueued by the public endpoint and by
  "Försök igen"; turns one submission into a lead (crm.inbound.intake).
- `inbound_purge`: daily at 03:40 Europe/Stockholm, clears payloads older than 90 days.

Not reachable over HTTP.
"""

from typing import Any
from uuid import UUID

from arq.cron import cron

from crm.inbound.intake import process_submission
from crm.inbound.retention import run_purge
from crm.worker.heartbeat import job_heartbeat
from crm.worker.job import JobContext, job


@job(org_scoped=True, max_tries=3, timeout_seconds=120)
async def process_inbound_submission(
    ctx: JobContext, org_id: str, submission_id: str
) -> dict[str, Any]:
    status = await process_submission(ctx["db"], UUID(org_id), UUID(submission_id))
    return {"status": status}


@job(max_tries=3, timeout_seconds=1800)
@job_heartbeat("inbound_purge", expected_interval_minutes=24 * 60)
async def inbound_purge(ctx: JobContext) -> dict[str, Any]:
    return await run_purge(ctx["db"])


functions = [process_inbound_submission, inbound_purge]
cron_jobs = [cron(inbound_purge, name="cron:inbound_purge", hour=3, minute=40, second=0)]
