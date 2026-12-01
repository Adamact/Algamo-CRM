"""`GET /api/o/{org_slug}/duplicates/{entity_type}` (#42): likely duplicates of the record
being created, for the "Möjliga dubbletter" panel. Read-only, every member.

    ?name=&org_number=&domain=&website_url=          companies
    ?name=&first_name=&last_name=&email=&mobile_phone=&phone=&company_id=   contacts

Soft-deleted candidates are included (`deleted`, `deleted_at`), so the panel can offer
"Återställ och öppna". `exclude_id` leaves out the record being edited.
"""

from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import Query

from crm.kunder.duplicates import find_duplicate_candidates
from crm.tenant.context import OrgContextDep
from crm.tenant.endpoints import NO_RECORD_INPUT, org_endpoint
from crm.tenant.routing import org_router
from crm.tenant.tx import org_tx

router = org_router(tags=["kunder"])

Text = Annotated[str | None, Query(max_length=300)]


@org_endpoint(
    router,
    "GET",
    "/duplicates/{entity_type}",
    permission="records.read",
    kind="read",
    isolation=NO_RECORD_INPUT,
    reason=(
        "searches the caller's own organization only; company_id and exclude_id only "
        "narrow the search, another organization's id matches nothing"
    ),
)
async def duplicates(
    ctx: OrgContextDep,
    entity_type: Literal["company", "person"],
    name: Text = None,
    org_number: Annotated[str | None, Query(max_length=40)] = None,
    domain: Text = None,
    website_url: Text = None,
    first_name: Text = None,
    last_name: Text = None,
    email: Annotated[list[str] | None, Query(max_length=20)] = None,
    mobile_phone: Annotated[str | None, Query(max_length=40)] = None,
    phone: Annotated[str | None, Query(max_length=40)] = None,
    company_id: UUID | None = None,
    exclude_id: UUID | None = None,
) -> dict[str, Any]:
    data = {
        "name": name,
        "org_number": org_number,
        "domain": domain,
        "website_url": website_url,
        "first_name": first_name,
        "last_name": last_name,
        "emails": [e for e in email or [] if len(e) <= 320],
        "mobile_phone": mobile_phone,
        "phone": phone,
        "company_id": company_id,
    }
    async with org_tx(ctx) as conn:
        candidates = await find_duplicate_candidates(
            conn, ctx, entity_type, data, exclude_id=exclude_id
        )
    return {"entity_type": entity_type, "candidates": candidates}
