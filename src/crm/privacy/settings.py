"""The organization's privacy settings (#111): the typed settings section `privacy` in
`organizations.settings` (#23), so changes are in the organization's history as
`settings.privacy` and every save writes `org.settings_updated`.

    settings = await privacy_settings(conn, ctx)        # every member reads
    await save_privacy_settings(conn, ctx, {...})       # org.settings.update

`lia_updated_at` / `lia_updated_by` are set by the server when the balancing test
("Intresseavvägning") changes, and the `dpa_*` keys when an admin accepts the DPA
(crm.legal.dpa, #114); a client cannot set either (the section's server keys).
"""

from datetime import datetime
from typing import Any, Literal
from urllib.parse import urlsplit
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

from crm.core import clock
from crm.core.errors import ApiError
from crm.tenant.context import OrgContext
from crm.tenant.settings import get_org_settings, register_settings_section, update_org_settings
from crm.tenant.tx import Connection

LegalBasis = Literal["legitimate_interest", "contract", "consent", "legal_obligation", "other"]


def https_url(value: str | None) -> str | None:
    """An https URL with a host, or None for empty; ValueError otherwise."""
    if value is None or not value.strip():
        return None
    text = value.strip()
    parts = urlsplit(text)
    if parts.scheme != "https" or not parts.hostname or " " in text or len(text) > 500:
        raise ValueError("privacy_notice_url must be an https URL")
    return text


class PrivacySettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    default_legal_basis: LegalBasis = "legitimate_interest"
    # "Intresseavvägning": the organization's own balancing test (GDPR art. 6.1.f).
    lia_text: str | None = Field(default=None, max_length=20_000)
    lia_updated_at: datetime | None = None
    lia_updated_by: UUID | None = None
    privacy_notice_url: str | None = None
    # "Gallra efter (månader)": contacts untouched this long are flagged (#117).
    stale_after_months: int = Field(default=24, ge=6, le=120)
    # Gallring (#117): contacts of a deal in one of these stages, or whose company has one
    # of these statuses, are never flagged. None means the defaults: stages that mean a won
    # deal, and the statuses of an active customer or sponsor (crm.privacy.retention).
    retention_exempt_stage_ids: list[UUID] | None = Field(default=None, max_length=200)
    retention_exempt_company_statuses: list[str] | None = Field(default=None, max_length=100)
    # Personuppgiftsbiträdesavtal (#114): the version accepted, when, by whom, and the role
    # the person stated ("Din roll i organisationen"). Set only by crm.legal.dpa.accept.
    dpa_version: str | None = Field(default=None, max_length=20)
    dpa_accepted_at: datetime | None = None
    dpa_accepted_by: UUID | None = None
    dpa_signatory_title: str | None = Field(default=None, max_length=200)

    @field_validator("privacy_notice_url")
    @classmethod
    def _https(cls, value: str | None) -> str | None:
        return https_url(value)

    @field_validator("retention_exempt_stage_ids", "retention_exempt_company_statuses")
    @classmethod
    def _unique(cls, value: list[Any] | None) -> list[Any] | None:
        return None if value is None else list(dict.fromkeys(value))


async def _validate(conn: Connection, ctx: OrgContext, values: BaseModel) -> None:
    """The Gallring exemptions (#383) name the organization's own stages and company
    statuses. One that has since been deleted still counts, so that an unrelated change
    saves; the scan only ever matches live deals and companies."""
    assert isinstance(values, PrivacySettings)  # noqa: S101 - registered model
    stage_ids = values.retention_exempt_stage_ids
    if stage_ids:
        cur = await conn.execute(
            "select count(*) as n from pipeline_stages where organization_id = %s and id = any(%s)",
            (ctx.org.id, stage_ids),
        )
        row = await cur.fetchone()
        if row is None or row["n"] != len(stage_ids):
            raise _invalid("retention_exempt_stage_ids")
    statuses = values.retention_exempt_company_statuses
    if statuses:
        cur = await conn.execute(
            "select count(distinct value) as n from field_options"
            " where organization_id = %s and object_type = 'company' and field_key = 'status'"
            " and value = any(%s)",
            (ctx.org.id, statuses),
        )
        row = await cur.fetchone()
        if row is None or row["n"] != len(statuses):
            raise _invalid("retention_exempt_company_statuses")


def _invalid(field: str) -> ApiError:
    return ApiError(422, "invalid_field", details={"field": field, "reason": "not_found"})


SERVER_KEYS = frozenset(
    {
        "lia_updated_at",
        "lia_updated_by",
        "dpa_version",
        "dpa_accepted_at",
        "dpa_accepted_by",
        "dpa_signatory_title",
    }
)

PRIVACY_SETTINGS = register_settings_section(
    "privacy", PrivacySettings, validate=_validate, server_keys=SERVER_KEYS
)


async def privacy_settings(conn: Connection, ctx: OrgContext) -> PrivacySettings:
    settings = await get_org_settings(conn, ctx, "privacy")
    assert isinstance(settings, PrivacySettings)  # noqa: S101 - registered model
    return settings


async def save_privacy_settings(
    conn: Connection, ctx: OrgContext, patch: dict[str, Any]
) -> PrivacySettings:
    """Save the editable settings; a changed balancing test records who and when."""
    patch = {k: v for k, v in patch.items() if k not in SERVER_KEYS}
    current = await privacy_settings(conn, ctx)
    if "lia_text" in patch:
        text = patch["lia_text"].strip() if isinstance(patch["lia_text"], str) else None
        patch["lia_text"] = text or None
        if patch["lia_text"] != current.lia_text:
            patch["lia_updated_at"] = clock.now().isoformat()
            patch["lia_updated_by"] = str(ctx.user.id)
    saved = await update_org_settings(conn, ctx, "privacy", patch, server=True)
    assert isinstance(saved, PrivacySettings)  # noqa: S101 - registered model
    return saved
