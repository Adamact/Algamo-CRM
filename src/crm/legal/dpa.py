"""Accepting the personuppgiftsbiträdesavtal (DPA) in the app (#114).

    status = await dpa_status(conn, ctx)          # every member
    status = await accept(conn, ctx, ...)         # org admins (the endpoint checks)

The acceptance is the server keys `dpa_*` of the privacy settings section, written with
`update_org_settings(..., server=True)`: it is in the organization's history as
`settings.privacy` (who, when, old → new) and writes `org.settings_updated`, and
`accept` adds `privacy.dpa_accepted` with the version.

State:
- `not_applicable`: a `controller_self` organization (Älgamo's own); nothing to accept.
- `not_accepted`: no version accepted yet.
- `accepted`: the current DPA_VERSION is accepted.
- `new_version`: an older version is accepted ("Ny version att godkänna").
"""

from typing import Any, Literal

from crm.audit.service import log_audit
from crm.core import clock
from crm.core.errors import ApiError
from crm.legal.gdpr_role import gdpr_role
from crm.legal.versions import DPA_VERSION
from crm.privacy.settings import PrivacySettings, privacy_settings
from crm.tenant.context import OrgContext
from crm.tenant.settings import update_org_settings
from crm.tenant.tx import Connection

DpaState = Literal["not_applicable", "not_accepted", "accepted", "new_version"]


def dpa_state(gdpr: str, settings: PrivacySettings) -> DpaState:
    if gdpr == "controller_self":
        return "not_applicable"
    if settings.dpa_version is None:
        return "not_accepted"
    if settings.dpa_version == DPA_VERSION:
        return "accepted"
    return "new_version"


async def _user_name(conn: Connection, user_id: object) -> str | None:
    if user_id is None:
        return None
    cur = await conn.execute("select display_name from users where id = %s", (user_id,))
    row = await cur.fetchone()
    return row["display_name"] if row else None


async def dpa_status(conn: Connection, ctx: OrgContext) -> dict[str, Any]:
    gdpr = await gdpr_role(conn, ctx.org.id)
    settings = await privacy_settings(conn, ctx)
    return {
        "gdpr_role": gdpr,
        "current_version": DPA_VERSION,
        "accepted_version": settings.dpa_version,
        "accepted_at": settings.dpa_accepted_at.isoformat() if settings.dpa_accepted_at else None,
        "accepted_by_name": await _user_name(conn, settings.dpa_accepted_by),
        "signatory_title": settings.dpa_signatory_title,
        "state": dpa_state(gdpr, settings),
    }


async def accept(
    conn: Connection,
    ctx: OrgContext,
    *,
    version: str,
    signatory_title: str,
    has_authority: bool,
) -> dict[str, Any]:
    """Record the acceptance of DPA_VERSION by the caller. The caller's permission
    (org.settings.update) is checked by the endpoint and again by update_org_settings.

    400 `dpa_authority_required` without the authority confirmation, 400 `invalid_field`
    without a role, 409 `dpa_not_applicable` for a controller_self organization, 409
    `dpa_version_mismatch` when the page showed another version than the current one.
    Accepting the version that is already accepted changes nothing."""
    if not has_authority:
        raise ApiError(400, "dpa_authority_required")
    title = signatory_title.strip()
    if not title:
        raise ApiError(400, "invalid_field", details={"field": "signatory_title"})
    gdpr = await gdpr_role(conn, ctx.org.id)
    if gdpr == "controller_self":
        raise ApiError(409, "dpa_not_applicable")
    if version != DPA_VERSION:
        raise ApiError(409, "dpa_version_mismatch", details={"current_version": DPA_VERSION})
    current = await privacy_settings(conn, ctx)
    if dpa_state(gdpr, current) != "accepted":
        await update_org_settings(
            conn,
            ctx,
            "privacy",
            {
                "dpa_version": DPA_VERSION,
                "dpa_accepted_at": clock.now().isoformat(),
                "dpa_accepted_by": str(ctx.user.id),
                "dpa_signatory_title": title,
            },
            server=True,
        )
        await log_audit(
            conn,
            ctx,
            "privacy.dpa_accepted",
            target=("organization", ctx.org.id),
            metadata={"version": DPA_VERSION, "previous_version": current.dpa_version},
        )
    return await dpa_status(conn, ctx)
