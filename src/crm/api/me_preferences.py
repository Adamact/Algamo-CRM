"""The signed-in user's own interface preferences: Inställningar → Utseende.

PUT /api/me/preferences   {"ui_font": "serif"}  →  {"ui_font": "serif"}

User-scoped, not organization-scoped: the choice is stored on `users` and follows the user
to every device and organization. `GET /api/auth/session` returns the current value.
Unknown fonts are refused with 422 `invalid_field` (`field: ui_font`, `reason: invalid`).
Docs: docs/architecture/appearance.md.
"""

from typing import Annotated

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from crm.audit.service import log_platform_audit
from crm.auth import preferences
from crm.auth.deps import CurrentUser, require_user
from crm.core.db import Database, get_db
from crm.core.errors import ApiError
from crm.tenant.tx import user_tx

router = APIRouter(prefix="/me/preferences", tags=["me"])


class PreferencesBody(BaseModel):
    ui_font: str = Field(max_length=32)


@router.put("")
async def update_preferences(
    body: PreferencesBody,
    current: Annotated[CurrentUser, Depends(require_user)],
    db: Annotated[Database, Depends(get_db)],
) -> dict[str, str]:
    if body.ui_font not in preferences.UI_FONTS:
        raise ApiError(422, "invalid_field", details={"field": "ui_font", "reason": "invalid"})
    # `users` is global; user_tx only sets the actor (this user, from the UI).
    async with user_tx(db, current.id) as conn:
        previous = await preferences.set_ui_font(conn, current.id, body.ui_font)
        if previous is None:  # the user disappeared after require_user
            raise ApiError(401, "unauthorized")
        if previous != body.ui_font:
            await log_platform_audit(
                conn,
                "user.preferences_updated",
                actor_user_id=current.id,
                metadata={"changed": {"ui_font": {"from": previous, "to": body.ui_font}}},
            )
    return {"ui_font": body.ui_font}
