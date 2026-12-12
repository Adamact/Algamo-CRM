"""Personuppgiftsbiträdesavtal in Inställningar → Integritet (#114).

    GET  /api/o/{org_slug}/settings/privacy/dpa          every member
    POST /api/o/{org_slug}/settings/privacy/dpa/accept   org.settings.update (owners, admins)

Errors: `dpa_authority_required`, `invalid_field` (400), `forbidden` (403),
`dpa_not_applicable`, `dpa_version_mismatch` (409). See crm.legal.dpa.
"""

from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from crm.legal import dpa
from crm.tenant.context import OrgContextDep
from crm.tenant.endpoints import NO_RECORD_INPUT, org_endpoint
from crm.tenant.routing import org_router
from crm.tenant.tx import org_tx

router = org_router(tags=["privacy"])

OWN_ORG = "acts only on the caller's own organization's DPA; the path names no other record"


class AcceptBody(BaseModel):
    # Unknown keys (an `organization_id`, a `dpa_accepted_by`) are ignored.
    model_config = ConfigDict(extra="ignore")

    version: str = Field(max_length=20)
    signatory_title: str = Field(max_length=200)
    has_authority: bool


@org_endpoint(
    router,
    "GET",
    "/settings/privacy/dpa",
    permission="records.read",
    kind="read",
    isolation=NO_RECORD_INPUT,
    reason=OWN_ORG,
)
async def get_dpa(ctx: OrgContextDep) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        return {"dpa": await dpa.dpa_status(conn, ctx)}


@org_endpoint(
    router,
    "POST",
    "/settings/privacy/dpa/accept",
    permission="org.settings.update",
    kind="write",
    isolation=NO_RECORD_INPUT,
    reason=OWN_ORG,
)
async def accept_dpa(ctx: OrgContextDep, body: AcceptBody) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        status = await dpa.accept(
            conn,
            ctx,
            version=body.version,
            signatory_title=body.signatory_title,
            has_authority=body.has_authority,
        )
    return {"dpa": status}
