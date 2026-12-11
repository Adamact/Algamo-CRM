"""Privacy settings and a contact's privacy fields (#111).

    GET /api/o/{org_slug}/settings/privacy           every member
    PUT /api/o/{org_slug}/settings/privacy           org.settings.update
    PUT /api/o/{org_slug}/people/{person_id}/privacy records.write; clearing "Kontakta
                                                     inte" needs org.settings.update and
                                                     an objection_note
    POST /api/o/{org_slug}/privacy/suppressions/remove   gdpr.erase (#112): lift the GDPR
                                                     suppression of {email, reason}; 404
                                                     when the address is not suppressed

Errors: `invalid_field`, `objection_note_required` (400), `forbidden`.
"""

from datetime import datetime
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import Depends
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from crm.auth.deps import get_settings_dep
from crm.core.config import Settings
from crm.core.errors import ApiError
from crm.gdpr.suppression import remove_suppression
from crm.kunder import people
from crm.privacy.contacts import update_contact_privacy
from crm.privacy.settings import PrivacySettings, privacy_settings, save_privacy_settings
from crm.tenant.context import OrgContextDep
from crm.tenant.endpoints import NO_RECORD_INPUT, org_endpoint
from crm.tenant.routing import org_router
from crm.tenant.tx import org_tx

router = org_router(tags=["privacy"])

LegalBasis = Literal["legitimate_interest", "contract", "consent", "legal_obligation", "other"]
DataSource = Literal["manual", "import", "email", "web_form", "referral", "event", "other"]


class SettingsBody(BaseModel):
    # Unknown keys (an `organization_id`, say) are ignored: the organization is the URL's.
    model_config = ConfigDict(extra="ignore")

    default_legal_basis: LegalBasis | None = None
    lia_text: str | None = Field(default=None, max_length=20_000)
    privacy_notice_url: str | None = Field(default=None, max_length=500)
    stale_after_months: int | None = Field(default=None, ge=6, le=120)
    retention_exempt_stage_ids: list[UUID] | None = Field(default=None, max_length=200)
    retention_exempt_company_statuses: list[str] | None = Field(default=None, max_length=100)


class ContactPrivacyBody(BaseModel):
    model_config = ConfigDict(extra="ignore")

    legal_basis: LegalBasis | None = None
    legal_basis_note: str | None = Field(default=None, max_length=2000)
    data_source: DataSource | None = None
    data_source_detail: str | None = Field(default=None, max_length=500)
    privacy_info_provided_at: datetime | None = None
    do_not_contact: bool | None = None
    objection_note: str | None = Field(default=None, max_length=2000)


def other_org_contact(f: Any) -> dict[str, Any]:
    """Isolation fixture (#20): A's caller names organization B's contact."""
    return {"path": {"person_id": f.b.person.id}, "json": {"do_not_contact": True}}


def _settings(value: PrivacySettings) -> dict[str, Any]:
    return value.model_dump(mode="json")


@org_endpoint(
    router,
    "GET",
    "/settings/privacy",
    permission="records.read",
    kind="read",
    isolation=NO_RECORD_INPUT,
    reason="reads the caller's own organization's privacy settings",
)
async def get_privacy_settings(ctx: OrgContextDep) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        return {"settings": _settings(await privacy_settings(conn, ctx))}


@org_endpoint(
    router,
    "PUT",
    "/settings/privacy",
    permission="org.settings.update",
    kind="write",
    isolation=NO_RECORD_INPUT,
    reason="changes the caller's own organization's privacy settings",
)
async def put_privacy_settings(ctx: OrgContextDep, body: SettingsBody) -> dict[str, Any]:
    patch = {name: getattr(body, name) for name in body.model_fields_set}
    try:
        async with org_tx(ctx) as conn:
            saved = await save_privacy_settings(conn, ctx, patch)
    except ValidationError as error:
        field = str(error.errors()[0]["loc"][0]) if error.errors() else "settings"
        raise ApiError(422, "invalid_field", details={"field": field}) from None
    return {"settings": _settings(saved)}


@org_endpoint(
    router,
    "PUT",
    "/people/{person_id}/privacy",
    permission="records.write",
    kind="write",
    isolation=other_org_contact,
)
async def put_contact_privacy(
    ctx: OrgContextDep, person_id: UUID, body: ContactPrivacyBody
) -> dict[str, Any]:
    values = {name: getattr(body, name) for name in body.model_fields_set}
    async with org_tx(ctx) as conn:
        row = await update_contact_privacy(conn, ctx, person_id, values)
        [person] = await people.present(conn, ctx, [row])
    return {"person": person}


class RemoveSuppressionBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: str = Field(min_length=3, max_length=400)
    # Why the erased person may be a contact again, e.g. "Personen har själv bett om att
    # bli kund". Required.
    reason: str = Field(min_length=3, max_length=500)


@org_endpoint(
    router,
    "POST",
    "/privacy/suppressions/remove",
    permission="gdpr.erase",
    kind="write",
    isolation=NO_RECORD_INPUT,
    reason="an address and a reason; the suppression is looked up by the caller's own "
    "organization's keyed hash, so another organization's list is never reached",
)
async def lift_suppression(
    ctx: OrgContextDep,
    body: RemoveSuppressionBody,
    settings: Annotated[Settings, Depends(get_settings_dep)],
) -> dict[str, Any]:
    reason = " ".join(body.reason.split())
    if len(reason) < 3:
        raise ApiError(422, "invalid_field", details={"field": "reason"})
    async with org_tx(ctx) as conn:
        if not await remove_suppression(conn, settings, ctx, body.email, reason):
            raise ApiError(404, "not_found")
    return {"removed": True}
