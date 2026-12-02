"""**Ångra** on an outreach event (#81).

POST /api/o/{org_slug}/outreach-events/{event_id}/void   {reason?}

Only outreach a member entered or marked by hand can be undone, and only by that member
or an admin (403 otherwise, #88); what mailbox sync found
is a fact about the mailbox (409 `not_voidable`). The event stays, marked as voided, and
a follow-up it started that is still open is cancelled (the engine, #87). The contact's
status is not changed back: the member does that if needed.
"""

from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from crm.audit.service import log_audit
from crm.auth.permissions import can, forbidden
from crm.core.errors import ApiError
from crm.follow_ups import engine
from crm.follow_ups.models import NotInOrganization, NotVoidable
from crm.tenant.context import OrgContextDep
from crm.tenant.endpoints import org_endpoint
from crm.tenant.routing import org_router
from crm.tenant.tx import org_tx

router = org_router(tags=["mail"])


def other_org_event(f: Any) -> dict[str, Any]:
    """Isolation fixture (#20): A's caller undoes organization B's outreach event."""
    return {"path": {"event_id": f.b.outreach_event.id}, "json": {}}


class VoidBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: str | None = Field(default=None, max_length=500)


@org_endpoint(
    router,
    "POST",
    "/outreach-events/{event_id}/void",
    permission="records.write",
    kind="write",
    isolation=other_org_event,
)
async def void_event(
    ctx: OrgContextDep, event_id: UUID, body: VoidBody | None = None
) -> dict[str, Any]:
    reason = body.reason if body else None
    async with org_tx(ctx) as conn:
        cur = await conn.execute(
            "select contact_id, voided_at, created_by_user_id from outreach_events"
            " where organization_id = %s and id = %s",
            (ctx.org.id, event_id),
        )
        before = await cur.fetchone()
        if before is None:
            raise ApiError(404, "not_found")
        # Makulera (#88): the member who logged it, or an admin.
        if before["created_by_user_id"] != ctx.user.id and not can(ctx, "members.manage"):
            raise forbidden()
        try:
            await engine.void_outreach_event(conn, ctx.org.id, event_id, ctx.user.id, reason)
        except NotInOrganization:
            raise ApiError(404, "not_found") from None
        except NotVoidable:
            raise ApiError(409, "not_voidable") from None
        if before["voided_at"] is None:
            await log_audit(
                conn,
                ctx,
                "outreach_event.voided",
                target=("outreach_event", event_id),
                metadata={"contact_id": str(before["contact_id"]), "reason": reason},
            )
        cur = await conn.execute(
            "select id, voided_at from outreach_events where organization_id = %s and id = %s",
            (ctx.org.id, event_id),
        )
        row = await cur.fetchone()
    assert row is not None  # noqa: S101 - read above in the same transaction
    return {"event": {"id": str(row["id"]), "voided_at": row["voided_at"].isoformat()}}
