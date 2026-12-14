"""Prepared emails (#74). The compose dialog is #75; the CRM never sends (R1).

POST /api/o/{org_slug}/mail/drafts                   prepare an email for a contact;
                                                     idempotent on `draft_id`
GET  /api/o/{org_slug}/mail/drafts?contact_id=&since=   recent drafts, of one contact
GET  /api/o/{org_slug}/mail/drafts/{draft_id}        one draft's status (no text)
GET  /api/o/{org_slug}/mail/drafts/{draft_id}/eml    the caller's own draft as a .eml file
POST /api/o/{org_slug}/mail/drafts/{draft_id}/mark-sent   "Markera som skickat" (#81):
                                                     {sent_at?}; works without a mailbox

`open_method` is `outlook_web` (a draft in the caller's own Outlook, needs a mailbox
linked in this organization), `gmail` (a prefilled Gmail compose window, #124: the answer
carries `gmail_url`, `gmail_body_in_url`, `gmail_subject_in_url` and
`gmail_missing_recipients`) or one of the fallbacks `eml`, `mailto`,
`clipboard` (no mailbox, no Graph call). When the caller's mailbox here is an IMAP one
(#126), `outlook_web` (or `imap_draft`) appends the draft to its Drafts folder: the
answer's `open_method` is `imap_draft` with `kind: server_draft_no_link`.
Refusals: 404 for records of another organization,
409 `do_not_contact` ("Kontakta inte"; `details.overridable` when `override_reason` would
let it through, #112), 409 `email_suppressed` (erased, #116), 409 `mailbox_not_linked`,
409 `reauth`,
502 `draft_failed`, 503/504 `mailbox_unavailable`.
"""

from datetime import datetime
from typing import Annotated, Any, Literal
from uuid import UUID, uuid4

from fastapi import Depends, Response
from pydantic import BaseModel, ConfigDict, Field

from crm.audit.service import log_audit
from crm.auth.deps import get_settings_dep
from crm.core.config import Settings
from crm.core.errors import ApiError
from crm.mail import drafts as service
from crm.mail import send_detection
from crm.mail.entity import ENTITY
from crm.mail.outreach_hooks import after_commit
from crm.security.ratelimit import rate_limit
from crm.tenant.context import OrgContextDep, no_support_session
from crm.tenant.endpoints import org_endpoint
from crm.tenant.routing import org_router
from crm.tenant.tx import org_tx

# A support session (#33) never touches a mailbox.
router = org_router(tags=["mail"], dependencies=[Depends(no_support_session)])
SettingsDep = Annotated[Settings, Depends(get_settings_dep)]


def other_org_contact_draft(f: Any) -> dict[str, Any]:
    """Isolation fixture (#20): A's caller prepares an email for organization B's contact."""
    return {
        "path": {},
        "json": {
            "draft_id": str(uuid4()),
            "contact_id": str(f.b.person.id),
            "to": ["asa.oberg@example.com"],
            "subject": "Hej",
            "body_text": "Hej Åsa",
            "open_method": "clipboard",
        },
    }


def other_org_contact_list(f: Any) -> dict[str, Any]:
    return {"path": {}, "params": {"contact_id": str(f.b.person.id)}}


def other_org_draft(f: Any) -> dict[str, Any]:
    return {"path": {"draft_id": f.b.email_draft.id}}


class DraftBody(BaseModel):
    # Unknown keys (an `organization_id`, say) are ignored: the organization is the URL's.
    model_config = ConfigDict(extra="ignore")

    draft_id: UUID
    contact_id: UUID
    to: list[str] = Field(min_length=1, max_length=service.MAX_RECIPIENTS)
    cc: list[str] = Field(default_factory=list, max_length=service.MAX_RECIPIENTS)
    subject: str = Field(max_length=2000)
    body_text: str = Field(max_length=service.BODY_LIMIT)
    template_id: UUID | None = None
    deal_id: UUID | None = None
    open_method: Literal["outlook_web", "gmail", "imap_draft", "eml", "mailto", "clipboard"]
    # "Skapa utkast ändå" for a contact marked "Kontakta inte" (#112).
    override_reason: str | None = Field(default=None, max_length=2000)


@org_endpoint(
    router,
    "POST",
    "/mail/drafts",
    permission="records.write",
    kind="write",
    isolation=other_org_contact_draft,
    dependencies=[Depends(rate_limit("draft_create"))],
)
async def create_draft(
    ctx: OrgContextDep, settings: SettingsDep, body: DraftBody, response: Response
) -> dict[str, Any]:
    request = service.DraftRequest(
        draft_id=body.draft_id,
        contact_id=body.contact_id,
        to=tuple(body.to),
        cc=tuple(body.cc),
        subject=body.subject,
        body_text=body.body_text,
        open_method=body.open_method,
        template_id=body.template_id,
        deal_id=body.deal_id,
        override_reason=body.override_reason,
    )
    async with org_tx(ctx) as conn:
        row, made = await service.prepare(conn, ctx, settings, request)
        to, cc = await service.recipients(conn, ctx, row)
    if row["open_method"] in service.SERVER_METHODS and row["status"] in service.RETRYABLE:
        row = await service.create_in_mailbox(ctx, settings, row, to, cc, retry=not made)
    response.status_code = 201 if made else 200
    return service.result(ctx, row)


@org_endpoint(
    router,
    "GET",
    "/mail/drafts",
    permission="records.read",
    kind="list",
    isolation=other_org_contact_list,
)
async def list_drafts(
    ctx: OrgContextDep, contact_id: UUID | None = None, since: datetime | None = None
) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        rows = await service.list_drafts(conn, ctx, contact_id, since)
    return {"drafts": [service.draft_out(ctx, row) for row in rows]}


@org_endpoint(
    router,
    "GET",
    "/mail/drafts/{draft_id}",
    permission="records.read",
    kind="read",
    isolation=other_org_draft,
)
async def get_draft(ctx: OrgContextDep, draft_id: UUID) -> dict[str, Any]:
    """One draft without its text: the compose dialog polls it while it waits for send
    detection (#81) to see the email in Skickat."""
    async with org_tx(ctx) as conn:
        row = await service.get_draft(conn, ctx, draft_id)
    if row is None:
        raise ApiError(404, "not_found")
    return {"draft": service.draft_out(ctx, row)}


class MarkSentBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # When it was sent; now when left out.
    sent_at: datetime | None = None


@org_endpoint(
    router,
    "POST",
    "/mail/drafts/{draft_id}/mark-sent",
    permission="records.write",
    kind="write",
    isolation=other_org_draft,
)
async def mark_sent(
    ctx: OrgContextDep, draft_id: UUID, body: MarkSentBody | None = None
) -> dict[str, Any]:
    """The member sent the email themselves and says so: the draft becomes `sent`, the
    contact **Kontaktad**, and the follow-up timer starts."""
    async with after_commit(), org_tx(ctx) as conn:
        before = await service.get_draft(conn, ctx, draft_id)
        row = await send_detection.mark_sent_manually(
            conn, ctx, draft_id, body.sent_at if body else None
        )
        if before is not None and before["status"] != "sent" and row["status"] == "sent":
            await log_audit(
                conn,
                ctx,
                "email_draft.marked_sent",
                target=(ENTITY, row["id"]),
                metadata={
                    "contact_id": str(row["contact_id"]),
                    "sent_at": row["sent_at"].isoformat(),
                },
            )
    return {"draft": service.draft_out(ctx, row)}


@org_endpoint(
    router,
    "GET",
    "/mail/drafts/{draft_id}/eml",
    permission="records.read",
    kind="read",
    isolation=other_org_draft,
)
async def download_eml(ctx: OrgContextDep, draft_id: UUID) -> Response:
    async with org_tx(ctx) as conn:
        row = await service.get_draft(conn, ctx, draft_id)
        # Only the member who prepared it: the file is their own unsent email.
        if row is None or row["user_id"] != ctx.user.id:
            raise ApiError(404, "not_found")
        to, cc = await service.recipients(conn, ctx, row)
    content, filename = service.eml_file(row, to, cc)
    return Response(
        content=content,
        media_type="message/rfc822",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )
