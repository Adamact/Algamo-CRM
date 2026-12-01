"""`mail_purge` (#78): purge the stored email a new exclusion covers, in batches, so a
large purge never blocks a request. Arguments are ids only."""

from uuid import UUID

from crm.mail.purge import run_purge
from crm.worker.job import JobContext, job


@job(org_scoped=True, timeout_seconds=1800)
async def mail_purge(ctx: JobContext, *, org_id: str, exclusion_id: str) -> int:
    return await run_purge(ctx["db"], UUID(org_id), UUID(exclusion_id))


functions = [mail_purge]
