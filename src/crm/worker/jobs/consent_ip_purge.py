"""`consent_ip_purge` (#138): null the IP address and user agent of newsletter consents
withdrawn or expired more than 24 months ago, daily at 03:45 Europe/Stockholm. One
transaction per organization (crm.newsletter.ip_purge). Not reachable over HTTP."""

from typing import Any
from uuid import UUID

from arq.cron import cron

from crm.newsletter.ip_purge import purge_all, purge_one
from crm.worker.heartbeat import job_heartbeat
from crm.worker.job import JobContext, job


@job(org_scoped=True, max_tries=3)
async def consent_ip_purge(ctx: JobContext, *, org_id: str) -> dict[str, int]:
    """One organization."""
    return {"purged": await purge_one(ctx["db"], UUID(org_id))}


@job(max_tries=3, timeout_seconds=900)
@job_heartbeat("consent_ip_purge", expected_interval_minutes=24 * 60)
async def consent_ip_purge_sweep(ctx: JobContext) -> dict[str, Any]:
    """Every organization."""
    return await purge_all(ctx["db"])


functions = [consent_ip_purge, consent_ip_purge_sweep]
cron_jobs = [
    cron(consent_ip_purge_sweep, name="cron:consent_ip_purge", hour=3, minute=45, second=0)
]
