"""The access gate: `require_user` verifies the session on the server on every request.

Every router is mounted behind it by default (see crm.api); only the routes listed in
`crm.api.PUBLIC_ROUTES` are reachable without a session, and
tests/unit/test_route_protection.py fails on any other route that lacks it.
"""

from dataclasses import dataclass
from typing import Annotated
from uuid import UUID

from fastapi import Depends, Request

from crm.auth import sessions
from crm.auth.sessions import SessionRow
from crm.core import clock
from crm.core.config import Settings
from crm.core.db import Database, get_db
from crm.core.errors import ApiError
from crm.core.logging import user_id_var


@dataclass(frozen=True)
class CurrentUser:
    id: UUID
    email: str
    display_name: str
    locale: str | None  # the user's own choice (#134); None: the org default
    session_id: UUID
    # Inställningar → Utseende (crm.auth.preferences); a default for users built without a
    # session (the import job, tests).
    ui_font: str = "system"


def can_sign_in(row: SessionRow) -> bool:
    """Whether this user may use the CRM right now: an active user account.

    Deliberately not "has an active membership" (#16): a user whose memberships all ended
    still signs in and sees /no-organization. Each organization's data is guarded per
    request by `crm.tenant.context.get_org_context`, so a deactivated member loses access
    to that organization on the next request.
    """
    return row.is_active


def get_settings_dep(request: Request) -> Settings:
    settings: Settings = request.app.state.settings
    return settings


def unauthorized() -> ApiError:
    return ApiError(401, "unauthorized")


async def require_user(
    request: Request,
    db: Annotated[Database, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_settings_dep)],
) -> CurrentUser:
    token = request.cookies.get(sessions.cookie_name(settings))
    if not token:
        raise unauthorized()
    now = clock.now()
    async with db.transaction() as conn:
        row = await sessions.find_session(conn, token)
        if row is None or not sessions.is_session_valid(row, now) or not can_sign_in(row):
            raise unauthorized()
        await sessions.touch_session(conn, row, now)
    user_id_var.set(str(row.user_id))
    return CurrentUser(
        id=row.user_id,
        email=row.email,
        display_name=row.display_name,
        locale=row.locale,
        session_id=row.session_id,
        ui_font=row.ui_font,
    )
