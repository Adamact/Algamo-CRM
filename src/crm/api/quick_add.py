"""Snabbregistrera kontakt (#65).

    POST /api/o/{org_slug}/quick-add/parse   {text}: parsed fields and existing matches
    POST /api/o/{org_slug}/quick-add/save    create the contact (and company), or fill an
                                             existing contact's empty fields

The pasted text (at most 20 KB) is parsed in memory and never written to the database,
logs, error reports or the audit log, unless the user ticks "Spara signaturen som
anteckning" (`save_note`), which stores it as a note on the contact. A 422 never echoes it
(crm.core.validation_errors). Nothing here fetches anything: a LinkedIn URL is only
normalized.
"""

import asyncio
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import Depends, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from crm.core.errors import ApiError
from crm.kunder import people
from crm.quick_add import service
from crm.quick_add.signature import MAX_LENGTH, parse_signature
from crm.tenant.context import OrgContextDep
from crm.tenant.endpoints import NO_RECORD_INPUT, org_endpoint
from crm.tenant.routing import org_router
from crm.tenant.tx import org_tx

router = org_router(tags=["quick-add"])

MAX_BODY = MAX_LENGTH + 4 * 1024


async def limit_body(request: Request) -> None:
    declared = request.headers.get("content-length")
    if declared and declared.isdigit() and int(declared) > MAX_BODY:
        raise ApiError(413, "quick_add_too_large")
    if len(await request.body()) > MAX_BODY:
        raise ApiError(413, "quick_add_too_large")


class ParseBody(BaseModel):
    text: str = Field(max_length=MAX_LENGTH)


Text = Annotated[str | None, Field(default=None, max_length=300)]


class ContactValues(BaseModel):
    model_config = ConfigDict(extra="ignore")

    first_name: Text = None
    last_name: Text = None
    job_title: Text = None
    phone: Annotated[str | None, Field(default=None, max_length=40)] = None
    mobile_phone: Annotated[str | None, Field(default=None, max_length=40)] = None
    linkedin_url: Annotated[str | None, Field(default=None, max_length=500)] = None
    email: Annotated[str | None, Field(default=None, max_length=320)] = None


class CompanyValues(BaseModel):
    model_config = ConfigDict(extra="ignore")

    name: Annotated[str | None, Field(default=None, max_length=200)] = None
    org_number: Annotated[str | None, Field(default=None, max_length=20)] = None
    domain: Text = None
    website_url: Annotated[str | None, Field(default=None, max_length=500)] = None
    phone: Annotated[str | None, Field(default=None, max_length=40)] = None
    address_line1: Text = None
    postal_code: Annotated[str | None, Field(default=None, max_length=20)] = None
    city: Text = None
    linkedin_url: Annotated[str | None, Field(default=None, max_length=500)] = None


class SaveBody(BaseModel):
    model_config = ConfigDict(extra="ignore")

    contact: ContactValues
    company_mode: Literal["existing", "new", "none"] = "none"
    company_id: UUID | None = None
    company: CompanyValues | None = None
    # "Uppdatera befintlig med nya uppgifter": fill only this contact's empty fields.
    update_person_id: UUID | None = None
    # "Spara signaturen som anteckning": the only way the pasted text is stored.
    save_note: bool = False
    text: str | None = Field(default=None, max_length=MAX_LENGTH)
    acknowledged_duplicate_ids: list[UUID] = Field(default_factory=list, max_length=20)


def other_org_update(f: Any) -> dict[str, Any]:
    """Isolation fixture (#20): A's caller names organization B's contact and company."""
    return {
        "path": {},
        "json": {
            "contact": {"first_name": "Läckt"},
            "company_mode": "existing",
            "company_id": str(f.b.company.id),
            "update_person_id": str(f.b.person.id),
        },
    }


@org_endpoint(
    router,
    "POST",
    "/quick-add/parse",
    permission="records.write",
    kind="write",
    isolation=NO_RECORD_INPUT,
    reason="parses text in memory and matches within the caller's own organization only",
    dependencies=[Depends(limit_body)],
)
async def parse(ctx: OrgContextDep, body: ParseBody) -> dict[str, Any]:
    # CPU-bound regex work: off the event loop, so one request cannot stall the others.
    result = await asyncio.to_thread(parse_signature, body.text)
    # Matching reads only; `audit=False`: the parse changes nothing (the middleware still
    # records that a parse request happened, without its body).
    async with org_tx(ctx, audit=False) as conn:
        found = await service.matches(conn, ctx, result.contact, result.company)
    return {**result.as_dict(), **found}


@org_endpoint(
    router,
    "POST",
    "/quick-add/save",
    permission="records.write",
    kind="write",
    isolation=other_org_update,
    dependencies=[Depends(limit_body)],
)
async def save(ctx: OrgContextDep, body: SaveBody, response: Response) -> dict[str, Any]:
    contact = body.contact.model_dump(exclude_none=True)
    email = contact.pop("email", None)
    company = body.company.model_dump(exclude_none=True) if body.company else None
    async with org_tx(ctx, source="quick_add") as conn:
        row = await service.save(
            conn,
            ctx,
            contact=contact,
            emails=[email] if email else [],
            company_mode=body.company_mode,
            company_id=body.company_id,
            company_values=company,
            update_person_id=body.update_person_id,
            note_text=body.text if body.save_note else None,
            acknowledged_duplicate_ids=body.acknowledged_duplicate_ids,
        )
        [person] = await people.present(conn, ctx, [row])
    response.status_code = 200 if body.update_person_id else 201
    return {"person": person}
