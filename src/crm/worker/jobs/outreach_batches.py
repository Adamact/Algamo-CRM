"""Utskick (#144): `outreach_batch` makes one batch's Outlook drafts, enqueued by
"Skapa {n} utkast" and "Försök igen" (`POST .../start`, `.../retry-failed`) with a fresh
job id; the work is `crm.outreach.runner`. `outreach_batch_resume` runs every five
minutes and enqueues batches that are queued or running without progress for five
minutes: a worker that died, a queue that was down when the batch started, or a batch
that waited for another batch in the same mailbox. Job arguments are ids only."""

import logging
from typing import Any
from uuid import UUID

from arq.cron import cron

from crm.core import clock
from crm.core.config import Settings
from crm.outreach import batch as batches
from crm.outreach.runner import run_batch, stalled_batches
from crm.worker.heartbeat import job_heartbeat
from crm.worker.job import JobContext, job
from crm.worker.keys import QUEUE_NAME

logger = logging.getLogger(__name__)


@job(org_scoped=True, max_tries=5, timeout_seconds=3 * 3600)
async def outreach_batch(ctx: JobContext, *, org_id: str, batch_id: str) -> str:
    settings: Settings = ctx["settings"]
    outcome = await run_batch(ctx["db"], settings, UUID(org_id), UUID(batch_id))
    logger.info("outreach batch job done", extra={"batch_id": batch_id, "outcome": outcome})
    return outcome


@job(max_tries=1)
@job_heartbeat("outreach_batch_resume", expected_interval_minutes=5)
async def outreach_batch_resume(ctx: JobContext) -> dict[str, Any]:
    stalled = await stalled_batches(ctx["db"], batches.stalled_before(clock.now()))
    for org_id, batch_id in stalled:
        await ctx["redis"].enqueue_job(
            "outreach_batch",
            org_id=str(org_id),
            batch_id=str(batch_id),
            _job_id=batches.job_id(batch_id),
            _queue_name=ctx.get("queue_name", QUEUE_NAME),
        )
    return {"enqueued": len(stalled)}


functions = [outreach_batch, outreach_batch_resume]
cron_jobs = [
    cron(
        outreach_batch_resume,
        name="cron:outreach_batch_resume",
        minute=set(range(2, 60, 5)),
        second=30,
    )
]
