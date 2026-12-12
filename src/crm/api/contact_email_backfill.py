"""**Hämta e-posthistorik** on a Kontaktperson (#79).

POST /api/o/{org_slug}/people/{person_id}/email-backfill   queue the search (202-like)
GET  /api/o/{org_slug}/people/{person_id}/email-backfill   {status: idle|running|done, found}

The search runs in the worker with each member's own token (crm.mail.address_backfill).
Importing this module also subscribes the mail epic to the Kunder domain events.
"""

from typing import Annotated, Any
from uuid import UUID

from fastapi import Depends

from crm.core.errors import ApiError
from crm.mail import address_backfill
from crm.mail import events as _mail_events  # noqa: F401 - subscribes to Kunder events
from crm.tenant.context import OrgContextDep, no_support_session
from crm.tenant.endpoints import org_endpoint
from crm.tenant.routing import org_router
from crm.tenant.tx import org_tx
from crm.worker.queue import JobQueue, get_queue

# "Hämta e-posthistorik" searches every member's mailbox with their own token: never for
# the platform admin in a support session (docs/security/support-access.md).
router = org_router(tags=["mail"], dependencies=[Depends(no_support_session)])
QueueDep = Annotated[JobQueue, Depends(get_queue)]


def other_org_person(f: Any) -> dict[str, Any]:
    """Isolation fixture (#20): A's caller names organization B's contact."""
    return {"path": {"person_id": f.b.person.id}}


async def _live_person(ctx: OrgContextDep, person_id: UUID) -> None:
    async with org_tx(ctx) as conn:
        cur = await conn.execute(
            "select 1 from people where organization_id = %s and id = %s and deleted_at is null",
            (ctx.org.id, person_id),
        )
        if await cur.fetchone() is None:
            raise ApiError(404, "not_found")


@org_endpoint(
    router,
    "POST",
    "/people/{person_id}/email-backfill",
    permission="records.read",
    kind="write",
    isolation=other_org_person,
)
async def start_backfill(ctx: OrgContextDep, person_id: UUID, queue: QueueDep) -> dict[str, Any]:
    await _live_person(ctx, person_id)
    try:
        await queue.enqueue(
            "mail_backfill_contact",
            org_id=ctx.org.id,
            person_id=person_id,
            _job_id=f"mail-backfill-contact:{person_id}:manual",
        )
    except Exception:
        raise ApiError(503, "queue_unavailable") from None
    return {"status": "queued"}


@org_endpoint(
    router,
    "GET",
    "/people/{person_id}/email-backfill",
    permission="records.read",
    kind="read",
    isolation=other_org_person,
)
async def backfill_status(ctx: OrgContextDep, person_id: UUID, queue: QueueDep) -> dict[str, Any]:
    await _live_person(ctx, person_id)
    try:
        return await address_backfill.read_status(queue.redis, person_id)
    except Exception:
        return {"status": "idle", "found": 0}
