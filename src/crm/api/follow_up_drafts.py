"""**Öppna utkast** for a follow-up (#92). The CRM never sends (R1, R8): it prepares a
draft in the member's own mail client, or a `mailto:` link / .eml file / copyable text.

POST /api/o/{org_slug}/follow-ups/{follow_up_id}/draft   {open_anyway?, template_id?}

The answer is the compose dialog's (`crm.mail.drafts.result`: `draft_id`, `status`,
`open_method`, `url` for Outlook, otherwise `mailto_url`, `mailto_reason`, `eml_url`,
`clipboard`) plus `reused` (an earlier draft of this follow-up was opened again),
`missing` (variable keys without a value) and `reconnect` (the Outlook sign-in expired:
the fallback is answered and the UI offers "Anslut igen").

Refusals: 404 for another organization's follow-up or template (and no Graph call),
409 `follow_up_state` (not open, or the reopened draft turned out to be sent),
409 `missing_values` with `missing` (ask "Saknar värde: … Öppna ändå?", then send
`open_anyway`), 409 `do_not_contact`, 422 `no_contact`, 422 `no_email`, 409
`draft_in_progress`; MAIL's 502 `draft_failed` and 503/504 `mailbox_unavailable`.
"Ja, markera som skickat" is MAIL's `POST /mail/drafts/{draft_id}/mark-sent`.
"""

from typing import Annotated, Any
from uuid import UUID

from fastapi import Depends
from pydantic import BaseModel, ConfigDict

from crm.auth.deps import get_settings_dep
from crm.core.config import Settings
from crm.follow_ups import drafts as service
from crm.security.ratelimit import rate_limit
from crm.tenant.context import OrgContextDep, no_support_session
from crm.tenant.endpoints import org_endpoint
from crm.tenant.routing import org_router

router = org_router(tags=["follow-ups"])
SettingsDep = Annotated[Settings, Depends(get_settings_dep)]


def other_org_follow_up(f: Any) -> dict[str, Any]:
    """Isolation fixture (#20): A's caller asks for a draft of organization B's
    follow-up, with B's template."""
    return {
        "path": {"follow_up_id": f.b.follow_up.id},
        "json": {"open_anyway": True, "template_id": str(f.b.email_template.id)},
    }


class DraftBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # The member saw "Saknar värde: …" and chose **Öppna ändå**.
    open_anyway: bool = False
    # Another of the organization's templates instead of the follow-up's default.
    template_id: UUID | None = None


@org_endpoint(
    router,
    "POST",
    "/follow-ups/{follow_up_id}/draft",
    permission="records.write",
    kind="write",
    isolation=other_org_follow_up,
    # No draft is ever made for the platform admin in a support session.
    dependencies=[Depends(no_support_session), Depends(rate_limit("draft_create"))],
)
async def open_draft(
    ctx: OrgContextDep,
    settings: SettingsDep,
    follow_up_id: UUID,
    body: DraftBody | None = None,
) -> dict[str, Any]:
    request = body or DraftBody()
    return await service.open_follow_up_draft(
        ctx,
        settings,
        follow_up_id,
        open_anyway=request.open_anyway,
        template_id=request.template_id,
    )
