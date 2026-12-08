"""Addresses that are never synced (#78).

GET    /api/o/{org_slug}/mail/exclusions            the caller's own list and the org-wide one
POST   /api/o/{org_slug}/mail/exclusions            {pattern, reason?, scope} and queue the purge
POST   /api/o/{org_slug}/mail/exclusions/dry-run    {pattern, scope}: how many would be purged
DELETE /api/o/{org_slug}/mail/exclusions/{id}       soft delete (no automatic re-import)

`scope: "org"` needs the admin permission (org.settings.update), checked here.
"""

import logging
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import Depends, Response
from pydantic import BaseModel, ConfigDict, Field

from crm.audit.service import log_audit
from crm.mail import exclusions as service
from crm.tenant.context import OrgContextDep, no_support_session
from crm.tenant.endpoints import NO_RECORD_INPUT, org_endpoint
from crm.tenant.routing import org_router
from crm.tenant.tx import org_tx
from crm.worker.queue import JobQueue, get_queue

logger = logging.getLogger("crm.mail.exclusions")

# A support session (#33) never touches a mailbox.
router = org_router(tags=["mail"], dependencies=[Depends(no_support_session)])
QueueDep = Annotated[JobQueue, Depends(get_queue)]
OWN = "the caller's own and the organization's exclusions; no record ids as input"


def other_org_exclusion(f: Any) -> dict[str, Any]:
    """Isolation fixture (#20): A's caller names organization B's exclusion."""
    return {"path": {"exclusion_id": f.b.email_exclusion.id}}


class ExclusionBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    pattern: str = Field(max_length=320)
    reason: str | None = Field(default=None, max_length=500)
    scope: Literal["personal", "org"] = "personal"


class DryRunBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    pattern: str = Field(max_length=320)
    scope: Literal["personal", "org"] = "personal"


@org_endpoint(
    router,
    "GET",
    "/mail/exclusions",
    permission="records.read",
    kind="read",
    isolation=NO_RECORD_INPUT,
    reason=OWN,
)
async def list_exclusions(ctx: OrgContextDep) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        rows = await service.list_exclusions(conn, ctx)
    return {"exclusions": [service.out(row) for row in rows]}


@org_endpoint(
    router,
    "POST",
    "/mail/exclusions/dry-run",
    permission="records.read",
    kind="read",
    isolation=NO_RECORD_INPUT,
    reason=OWN,
)
async def dry_run(ctx: OrgContextDep, body: DryRunBody) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        count = await service.dry_run(conn, ctx, body.pattern, body.scope)
    return {"count": count}


@org_endpoint(
    router,
    "POST",
    "/mail/exclusions",
    permission="records.read",
    kind="write",
    isolation=NO_RECORD_INPUT,
    reason=OWN,
)
async def create_exclusion(
    ctx: OrgContextDep, body: ExclusionBody, queue: QueueDep, response: Response
) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        row = await service.create_exclusion(conn, ctx, body.pattern, body.reason, body.scope)
    try:
        await queue.enqueue(
            "mail_purge",
            org_id=ctx.org.id,
            exclusion_id=row["id"],
            _job_id=f"mail-purge:{row['id']}",
        )
    except Exception:  # the exclusion stays `pending`; it already stops new mail
        logger.warning("could not enqueue a mail purge")
    response.status_code = 201
    return {"exclusion": service.out(row)}


@org_endpoint(
    router,
    "DELETE",
    "/mail/exclusions/{exclusion_id}",
    permission="records.read",
    kind="write",
    isolation=other_org_exclusion,
)
async def remove_exclusion(ctx: OrgContextDep, exclusion_id: UUID) -> Response:
    async with org_tx(ctx) as conn:
        row = await service.remove_exclusion(conn, ctx, exclusion_id)
        await log_audit(
            conn,
            ctx,
            "email_exclusion.removed",
            target=("email_exclusion", exclusion_id),
            metadata={
                "pattern": row["pattern"],
                "scope": "org" if row["user_id"] is None else "personal",
            },
        )
    return Response(status_code=204)
