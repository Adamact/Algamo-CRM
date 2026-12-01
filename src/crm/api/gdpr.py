"""Register extracts (GDPR art. 15, #115) and permanent erasure (art. 17, #116). Org
admins only (`records.export`, `gdpr.erase`).

    GET  /api/o/{org_slug}/gdpr/subjects?email=   contacts, members and unlinked e-mail
    POST /api/o/{org_slug}/gdpr/export            {contact_id | user_id | email}: a zip
    POST /api/o/{org_slug}/gdpr/erasure-preview   {contact_id}: counts per category;
                                                  changes nothing
    POST /api/o/{org_slug}/gdpr/erasures          {contact_id, reason, note, confirmation}

An erasure is one transaction: the cascade, the erasure log, the suppressions, the audit
entry and, last, the journal line. If the journal cannot be written nothing is deleted
(503 `erasure_journal_unavailable`). Rate limited with the `gdpr_erasure` bucket.

The zip is built in memory and sent with `Cache-Control: no-store`; nothing is stored on
the server and nothing is e-mailed (R1): the admin downloads it and sends it themselves.
Rate limited with the `gdpr_export` bucket; every export writes one `gdpr.export` audit
entry with the subject's id (or an HMAC of the address) and counts per category.
"""

from datetime import date
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import Depends, Query, Response
from pydantic import BaseModel, Field, model_validator

from crm.audit.service import log_audit
from crm.auth.deps import get_settings_dep
from crm.core.config import Settings
from crm.core.errors import ApiError
from crm.gdpr import erasure
from crm.gdpr import export as service
from crm.gdpr.email_hash import SuppressionKeyMissing, email_hmac, normalize_email
from crm.gdpr.journal import JournalError
from crm.security.ratelimit import rate_limit
from crm.tenant.context import OrgContextDep
from crm.tenant.endpoints import NO_RECORD_INPUT, org_endpoint
from crm.tenant.routing import org_router
from crm.tenant.tx import org_tx

router = org_router(tags=["gdpr"])


class ExportBody(BaseModel):
    contact_id: UUID | None = None
    user_id: UUID | None = None
    email: str | None = Field(default=None, max_length=320)

    @model_validator(mode="after")
    def _one(self) -> "ExportBody":
        if sum(v is not None for v in (self.contact_id, self.user_id, self.email)) != 1:
            raise ValueError("send one of contact_id, user_id, email")
        return self


def other_org_contact(f: Any) -> dict[str, Any]:
    """Isolation fixture (#20): A's caller names organization B's contact."""
    return {"path": {}, "json": {"contact_id": str(f.b.person.id)}}


@org_endpoint(
    router,
    "GET",
    "/gdpr/subjects",
    permission="records.export",
    kind="read",
    isolation=NO_RECORD_INPUT,
    reason="searches the caller's own organization by e-mail address; no record ids",
)
async def subjects(
    ctx: OrgContextDep, email: Annotated[str | None, Query(max_length=320)] = None
) -> dict[str, Any]:
    if not email or not email.strip():
        return {"email": None, "contacts": [], "users": [], "unlinked_messages": 0}
    async with org_tx(ctx) as conn:
        return await service.find_subjects(conn, ctx, email)


@org_endpoint(
    router,
    "POST",
    "/gdpr/export",
    permission="records.export",
    kind="write",
    isolation=other_org_contact,
    dependencies=[Depends(rate_limit("gdpr_export"))],
)
async def export(
    ctx: OrgContextDep,
    body: ExportBody,
    settings: Annotated[Settings, Depends(get_settings_dep)],
) -> Response:
    async with org_tx(ctx) as conn:
        metadata: dict[str, Any]
        if body.contact_id is not None:
            archive, counts = await service.export_contact(conn, ctx, body.contact_id)
            metadata = {"subject_type": "contact", "subject_id": str(body.contact_id)}
        elif body.user_id is not None:
            archive, counts = await service.export_user(conn, ctx, body.user_id)
            metadata = {"subject_type": "user", "subject_id": str(body.user_id)}
        else:
            normal = normalize_email(body.email)
            if normal is None:
                raise ApiError(422, "invalid_field", details={"field": "email"})
            archive, counts = await service.export_email(conn, ctx, normal)
            secret = settings.session_secret.get_secret_value().encode()
            metadata = {
                "subject_type": "email",
                "email_hmac": email_hmac(secret, ctx.org.id, normal),
            }
        # In the same transaction: no extract without its audit row.
        await log_audit(conn, ctx, "gdpr.export", None, {**metadata, "counts": counts})
    filename = f"registerutdrag-{date.today().isoformat()}.zip"
    return Response(
        content=archive,
        media_type="application/zip",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Cache-Control": "no-store",
        },
    )


# --- erasure (#116) ---------------------------------------------------------------------


def other_org_erasure(f: Any) -> dict[str, Any]:
    return {
        "path": {},
        "json": {
            "contact_id": str(f.b.person.id),
            "reason": "subject_request",
            "confirmation": erasure.CONFIRMATION,
        },
    }


class PreviewBody(BaseModel):
    contact_id: UUID


# A POST like the export: an admin-only lookup by record id (the isolation contract
# expects 404 from reads, and members get 403 here).
@org_endpoint(
    router,
    "POST",
    "/gdpr/erasure-preview",
    permission="gdpr.erase",
    kind="write",
    isolation=other_org_contact,
)
async def erasure_preview(ctx: OrgContextDep, body: PreviewBody) -> dict[str, Any]:
    async with org_tx(ctx, audit=False) as conn:
        try:
            return await erasure.preview(conn, ctx.org.id, body.contact_id)
        except erasure.ContactNotFound:
            raise ApiError(404, "not_found") from None


class ErasureBody(BaseModel):
    contact_id: UUID
    reason: Literal["subject_request", "objection", "retention", "other"]
    note: str | None = Field(default=None, max_length=500)
    # The admin types RADERA; the server checks it too, so no script erases by accident.
    confirmation: str = Field(max_length=20)


@org_endpoint(
    router,
    "POST",
    "/gdpr/erasures",
    permission="gdpr.erase",
    kind="write",
    isolation=other_org_erasure,
    dependencies=[Depends(rate_limit("gdpr_erasure"))],
)
async def erase(
    ctx: OrgContextDep,
    body: ErasureBody,
    settings: Annotated[Settings, Depends(get_settings_dep)],
) -> dict[str, Any]:
    if body.confirmation.strip() != erasure.CONFIRMATION:
        raise ApiError(422, "confirmation_required")
    try:
        async with org_tx(ctx) as conn:
            result = await erasure.erase(
                conn,
                settings,
                ctx.org.id,
                body.contact_id,
                reason=body.reason,
                note=body.note,
                actor_user_id=ctx.user.id,
                journal_dir=settings.gdpr_journal_dir,
            )
    except erasure.ContactNotFound:
        raise ApiError(404, "not_found") from None
    except JournalError:
        # Nothing was deleted: the transaction rolled back.
        raise ApiError(503, "erasure_journal_unavailable") from None
    except SuppressionKeyMissing:
        # GDPR_SUPPRESSION_KEY is not set on this server yet; nothing was touched.
        raise ApiError(503, "erasure_not_configured") from None
    return {
        "erasure_id": str(result.erasure_id),
        "counts": result.counts,
        "notes_to_review": result.notes_to_review,
    }
