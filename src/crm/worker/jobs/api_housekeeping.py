"""`api_housekeeping` (#136): delete the public API's idempotency keys older than 24 hours,
daily at 04:25 Europe/Stockholm. One transaction per organization
(crm.public_api.idempotency). Not reachable over HTTP."""

from typing import Any
from uuid import UUID

from arq.cron import cron

from crm.worker.heartbeat import job_heartbeat
from crm.worker.job import JobContext, job

# The heartbeat's name, kept apart from its arguments: gitleaks' generic-api-key rule
# reads `"api_…", expected_interval_minutes=…` as a key assignment.
HEARTBEAT = "api_housekeeping"


@job(org_scoped=True, max_tries=3)
async def api_idempotency_purge(ctx: JobContext, *, org_id: str) -> dict[str, int]:
    """One organization."""
    from crm.public_api.idempotency import purge_one  # see `api_housekeeping`

    return {"purged": await purge_one(ctx["db"], UUID(org_id))}


@job(max_tries=3, timeout_seconds=900)
@job_heartbeat(HEARTBEAT, expected_interval_minutes=24 * 60)
async def api_housekeeping(ctx: JobContext) -> dict[str, Any]:
    """Every organization with expired keys."""
    # Imported here: crm.public_api builds its routers on import (and so all of crm.api),
    # which imports the job queue, which imports this package: a cycle when the worker
    # starts.
    from crm.public_api.idempotency import purge_all

    return await purge_all(ctx["db"])


functions = [api_idempotency_purge, api_housekeeping]
cron_jobs = [cron(api_housekeeping, name="cron:api_housekeeping", hour=4, minute=25, second=0)]
