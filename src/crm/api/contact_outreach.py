"""A contact's outreach on the contact page (#82).

GET /api/o/{org_slug}/people/{contact_id}/outreach   last contact, reply, auto-reply and
                                                     bounce; `bounced` for the chip
                                                     **E-postadressen studsade**

A reply the CRM did not see is logged by hand through the outreach log (#88).
"""

from typing import Any
from uuid import UUID

from crm.mail import reply_detection
from crm.tenant.context import OrgContextDep
from crm.tenant.endpoints import org_endpoint
from crm.tenant.routing import org_router
from crm.tenant.tx import org_tx

router = org_router(tags=["mail"])


def other_org_contact(f: Any) -> dict[str, Any]:
    """Isolation fixture (#20): A's caller names organization B's contact."""
    return {"path": {"contact_id": f.b.person.id}}


@org_endpoint(
    router,
    "GET",
    "/people/{contact_id}/outreach",
    permission="records.read",
    kind="read",
    isolation=other_org_contact,
)
async def outreach(ctx: OrgContextDep, contact_id: UUID) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        return await reply_detection.outreach_summary(conn, ctx, contact_id)
