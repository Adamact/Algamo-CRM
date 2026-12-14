"""The "Följ upp idag" queue page (#90).

GET /api/o/{org_slug}/follow-ups/queue?owner=&kind=&q=&section=
    owner    me (default), all, or a member's user id
    kind     all (default), automatic (no_reply + final_review), manual
    q        contact or company name, case-insensitive; å, ä and ö are letters of their own
    section  overdue: the whole Försenade section ("Visa fler"), not only its first 50
    tasks    true: the Uppgifter section (#95, "Visa uppgifter"): open tasks due today or
             before, of the same owner filter, in the section's `tasks`
GET /api/o/{org_slug}/follow-ups/queue/contacts/{contact_id}/recent
    the side panel: the contact and its last three outreach events

Every active member may look at all of the organization's follow-ups; "Mina" is only the
default filter. A user id of somebody who is not a member matches nothing. Sections and
rows: crm.follow_ups.queue.
"""

from typing import Any, Literal
from uuid import UUID

from fastapi import Query
from fastapi.responses import JSONResponse

from crm.api.follow_up_actions import follow_up_out
from crm.core.errors import ApiError
from crm.follow_ups import queue
from crm.tenant.context import OrgContext, OrgContextDep
from crm.tenant.endpoints import org_endpoint
from crm.tenant.routing import org_router
from crm.tenant.tx import org_tx

router = org_router(tags=["follow-ups"])
Q_LIMIT = 200


def other_org_owner(f: Any) -> dict[str, Any]:
    """Isolation fixture (#20): A asks for the follow-ups of one of B's members. The
    answer is A's queue (empty for that member), never one of B's rows."""
    return {
        "path": {},
        "params": {"owner": str(f.b.follow_up.owner_user_id)},
        "expect": "no_effect",
    }


def other_org_contact(f: Any) -> dict[str, Any]:
    return {"path": {"contact_id": f.b.follow_up.contact_id}}


def _owner(value: str, ctx: OrgContext) -> UUID | Literal["all"]:
    if value == "me":
        user_id: UUID = ctx.user.id
        return user_id
    if value == "all":
        return "all"
    try:
        return UUID(value)
    except ValueError:
        raise ApiError(
            422, "invalid_field", details={"field": "owner", "reason": "invalid"}
        ) from None


@org_endpoint(
    router,
    "GET",
    "/follow-ups/queue",
    permission="records.read",
    kind="list",
    isolation=other_org_owner,
)
async def follow_up_queue(
    ctx: OrgContextDep,
    owner: str = Query(default="me", max_length=64),
    kind: Literal["all", "automatic", "manual"] = "all",
    q: str = Query(default="", max_length=Q_LIMIT),
    section: Literal["overdue"] | None = None,
    tasks: bool = False,
) -> JSONResponse:
    queue_filter = queue.QueueFilter(
        owner=_owner(owner, ctx),
        kind=kind,
        q=q,
        full_overdue=section == "overdue",
        tasks=tasks,
    )
    async with org_tx(ctx) as conn:
        body = await queue.load_queue(conn, ctx, queue_filter, follow_up_out)
    # Plain JSON values already: skip FastAPI's re-encoding of a few hundred rows.
    return JSONResponse(body)


@org_endpoint(
    router,
    "GET",
    "/follow-ups/queue/contacts/{contact_id}/recent",
    permission="records.read",
    kind="read",
    isolation=other_org_contact,
)
async def queue_contact(ctx: OrgContextDep, contact_id: UUID) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        summary = await queue.contact_summary(conn, ctx.org.id, ctx.user.id, contact_id)
    if summary is None:
        raise ApiError(404, "not_found")
    return summary
