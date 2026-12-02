"""Recompute open follow-ups after the calendar or the rules change (#88).

GET  /api/o/{org_slug}/follow-ups/recompute/preview     {count}
POST /api/o/{org_slug}/follow-ups/recompute             {batch_id, flagged}
GET  /api/o/{org_slug}/follow-ups/recompute/status?batch_id=  {done, changed}

All need `org.settings.update`. The settings pages ask "Räkna om öppna uppföljningar?"
only when the preview count is above 0. "Ja, räkna om" flags the rows and enqueues the
due-date job for the organization; the dialog then polls the batch.
"""

import logging
from typing import Annotated, Any
from uuid import UUID

from fastapi import Depends

from crm.follow_ups import recompute
from crm.tenant.context import OrgContextDep
from crm.tenant.endpoints import NO_RECORD_INPUT, org_endpoint
from crm.tenant.routing import org_router
from crm.tenant.tx import org_tx
from crm.worker.jobs.follow_ups import job_id_for
from crm.worker.queue import JobQueue, get_queue

logger = logging.getLogger("crm.follow_ups")
router = org_router(tags=["follow-ups"])

QueueDep = Annotated[JobQueue, Depends(get_queue)]
OWN_ORG = "acts only on the caller's own organization's follow-ups; no record ids as input"


@org_endpoint(
    router, "GET", "/follow-ups/recompute/preview", permission="org.settings.update",
    kind="read", isolation=NO_RECORD_INPUT, reason=OWN_ORG,
)  # fmt: skip
async def preview(ctx: OrgContextDep) -> dict[str, int]:
    async with org_tx(ctx) as conn:
        return {"count": await recompute.preview_count(conn, ctx.org.id)}


@org_endpoint(
    router, "POST", "/follow-ups/recompute", permission="org.settings.update",
    kind="write", isolation=NO_RECORD_INPUT, reason=OWN_ORG,
)  # fmt: skip
async def start(ctx: OrgContextDep, queue: QueueDep) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        batch_id, flagged = await recompute.flag_for_recompute(conn, ctx.org.id, ctx.user.id)
    queued = True
    if flagged:
        try:
            await queue.enqueue(
                "compute_follow_up_due", org_id=ctx.org.id, _job_id=job_id_for(ctx.org.id)
            )
        except Exception:
            # The rows stay flagged: the job's own schedule (every 10 minutes) moves them.
            logger.warning("could not enqueue compute_follow_up_due", exc_info=True)
            queued = False
    return {"batch_id": str(batch_id), "flagged": flagged, "queued": queued}


@org_endpoint(
    router, "GET", "/follow-ups/recompute/status", permission="org.settings.update",
    kind="read", isolation=NO_RECORD_INPUT,
    reason="a batch id of another organization finds nothing: the answer is 'not done'",
)  # fmt: skip
async def status(ctx: OrgContextDep, batch_id: UUID | None = None) -> dict[str, Any]:
    if batch_id is None:
        return {"done": False, "changed": 0}
    async with org_tx(ctx) as conn:
        return await recompute.batch_status(conn, ctx.org.id, batch_id)
