"""Quick-add (#65): what the parse step finds in the organization, and the save step.

- `matches(conn, ctx, parsed)`: an existing contact with the same e-mail address or
  LinkedIn URL ("Finns redan"), and an existing company with the same
  organisationsnummer or domain ("Kopplas till befintlig kund"), through the duplicate
  service of #42 (free-mail domains never match).
- `save(conn, ctx, ...)`: creates the contact (and a new company) with the KUN create
  services, or fills only the empty fields of an existing contact; records the provenance
  "Snabbregistrering" (#111); stores the signature as a note only when asked.

The caller runs it in `org_tx(ctx, source="quick_add")`, so the history says "Skapad via
snabbregistrering". Nothing here logs or stores the pasted text otherwise.
"""

from collections.abc import Mapping, Sequence
from typing import Any
from uuid import UUID

from crm.core.errors import ApiError
from crm.kunder import companies, duplicates, notes, people
from crm.privacy.provenance import set_provenance
from crm.tenant.context import OrgContext
from crm.tenant.scoped import update_scoped
from crm.tenant.tx import Connection

FILLABLE = ("first_name", "last_name", "job_title", "phone", "mobile_phone", "linkedin_url")
PROVENANCE = "Snabbregistrering"


async def existing_person(
    conn: Connection, ctx: OrgContext, email: str | None, linkedin_url: str | None
) -> dict[str, Any] | None:
    """The live contact with this e-mail address or LinkedIn URL, if any."""
    if email:
        found = await people.find_person_by_email(conn, ctx, email)
        if found is not None and not found["deleted"]:
            return {"id": str(found["person_id"]), "reason": "email"}
    if linkedin_url:
        cur = await conn.execute(
            "select id from people where organization_id = %s and lower(linkedin_url) = lower(%s)"
            " and deleted_at is null limit 1",
            (ctx.org.id, linkedin_url),
        )
        row = await cur.fetchone()
        if row is not None:
            return {"id": str(row["id"]), "reason": "linkedin_url"}
    return None


async def matches(
    conn: Connection, ctx: OrgContext, contact: Mapping[str, Any], company: Mapping[str, Any]
) -> dict[str, Any]:
    person = await existing_person(conn, ctx, contact.get("email"), contact.get("linkedin_url"))
    if person is not None:
        [shown] = await people.present(
            conn, ctx, [await people.live_person(conn, ctx, UUID(person["id"]))]
        )
        person = {**person, "name": shown["display_name"]}
    match = None
    probe = {k: company.get(k) for k in ("org_number", "domain")}
    if any(probe.values()):
        for candidate in await duplicates.find_duplicate_candidates(conn, ctx, "company", probe):
            if not candidate["deleted"] and set(candidate["reasons"]) & {"org_number", "domain"}:
                match = {"id": candidate["id"], "name": candidate["name"]}
                break
    return {"existing_person": person, "company_match": match}


def note_doc(text: str) -> dict[str, Any]:
    """The signature as a ProseMirror document: one paragraph per line."""
    paragraphs = []
    for line in text.replace("\r\n", "\n").split("\n"):
        line = line.rstrip()
        paragraphs.append(
            {"type": "paragraph", "content": [{"type": "text", "text": line}]}
            if line
            else {"type": "paragraph"}
        )
    return {"type": "doc", "content": paragraphs}


async def _fill_empty(
    conn: Connection,
    ctx: OrgContext,
    person_id: UUID,
    contact: Mapping[str, Any],
    emails: Sequence[str],
    company_id: UUID | None,
) -> dict[str, Any]:
    """ "Uppdatera befintlig med nya uppgifter": only fields that are empty now."""
    current = await people.live_person(conn, ctx, person_id)
    wanted = {k: contact.get(k) for k in FILLABLE if contact.get(k) and not current.get(k)}
    if company_id is not None and current.get("company_id") is None:
        wanted["company_id"] = company_id
    if wanted:
        cleaned = await people.clean(conn, ctx, wanted)
        await update_scoped(conn, ctx, "people", person_id, cleaned)
    for address in emails:
        if await people.find_person_by_email(conn, ctx, address) is None:
            await people.add_email(conn, ctx, person_id, address)
    return await people.live_person(conn, ctx, person_id)


async def save(
    conn: Connection,
    ctx: OrgContext,
    *,
    contact: Mapping[str, Any],
    emails: Sequence[str],
    company_mode: str,
    company_id: UUID | None,
    company_values: Mapping[str, Any] | None,
    update_person_id: UUID | None,
    note_text: str | None,
    acknowledged_duplicate_ids: Sequence[UUID],
) -> dict[str, Any]:
    linked: UUID | None = None
    if company_mode == "existing":
        if company_id is None:
            raise ApiError(422, "invalid_field", details={"field": "company_id"})
        await companies.live_company(conn, ctx, company_id)
        linked = company_id
    elif company_mode == "new":
        if not company_values or not company_values.get("name"):
            raise ApiError(422, "invalid_field", details={"field": "company", "reason": "required"})
        created = await companies.create_company(
            conn, ctx, company_values, acknowledged_duplicate_ids=acknowledged_duplicate_ids
        )
        linked = created["id"]

    if update_person_id is not None:
        row = await _fill_empty(conn, ctx, update_person_id, contact, emails, linked)
    else:
        values = {k: v for k, v in contact.items() if k in FILLABLE and v}
        if linked is not None:
            values["company_id"] = linked
        row = await people.create_person(
            conn,
            ctx,
            values,
            [{"email": e, "is_primary": i == 0} for i, e in enumerate(emails)],
            acknowledged_duplicate_ids=acknowledged_duplicate_ids,
        )
        await set_provenance(conn, ctx.org.id, row["id"], "manual", PROVENANCE)
        row = await people.live_person(conn, ctx, row["id"])
    if note_text and note_text.strip():
        await notes.create_note(
            conn,
            ctx,
            title=None,
            body=note_doc(note_text.strip()),
            links=[("person", row["id"])],
        )
    return row
