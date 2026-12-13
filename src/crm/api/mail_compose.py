"""The compose dialog's reads and the **Öppna utkast i** preference (#75). Creating the
draft itself is crm.api.email_drafts (#74); the CRM never sends (R1).

GET /api/o/{org_slug}/mail/compose/{contact_id}?deal_id=   what the dialog shows for a contact
GET /api/o/{org_slug}/mail/preferences                    the caller's own preference here
PUT /api/o/{org_slug}/mail/preferences                    {"default_open_method": ...}
"""

from typing import Any, Literal
from uuid import UUID

from fastapi import Depends
from pydantic import BaseModel, ConfigDict

from crm.mail import compose, preferences
from crm.tenant.context import OrgContextDep, no_support_session
from crm.tenant.endpoints import NO_RECORD_INPUT, org_endpoint
from crm.tenant.routing import org_router
from crm.tenant.tx import org_tx

# A support session (#33) never touches a mailbox.
router = org_router(tags=["mail"], dependencies=[Depends(no_support_session)])
OWN = "the caller's own preference in the caller's own organization; no record ids as input"


def other_org_contact(f: Any) -> dict[str, Any]:
    """Isolation fixture (#20): A's caller opens the dialog for organization B's contact."""
    return {"path": {"contact_id": f.b.person.id}}


class PreferencesBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    default_open_method: Literal["outlook_web", "gmail", "eml", "mailto"]


@org_endpoint(
    router,
    "GET",
    "/mail/compose/{contact_id}",
    permission="records.write",
    kind="read",
    isolation=other_org_contact,
)
async def compose_context(
    ctx: OrgContextDep, contact_id: UUID, deal_id: UUID | None = None
) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        return await compose.compose_context(conn, ctx, contact_id, deal_id)


@org_endpoint(
    router,
    "GET",
    "/mail/preferences",
    permission="records.read",
    kind="read",
    isolation=NO_RECORD_INPUT,
    reason=OWN,
)
async def get_preferences(ctx: OrgContextDep) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        return await preferences.get_preferences(conn, ctx)


@org_endpoint(
    router,
    "PUT",
    "/mail/preferences",
    permission="records.read",
    kind="write",
    isolation=NO_RECORD_INPUT,
    reason=OWN,
)
async def put_preferences(ctx: OrgContextDep, body: PreferencesBody) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        return await preferences.set_default_open_method(conn, ctx, body.default_open_method)
