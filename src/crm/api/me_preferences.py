"""The signed-in user's own interface preferences: Inställningar → Utseende and Profil.

PUT /api/me/preferences   {"ui_font": "serif"}  →  {"ui_font": "serif", "locale": null}
                          {"locale": "en"}      →  {"ui_font": "system", "locale": "en"}

User-scoped, not organization-scoped: the choices are stored on `users` and follow the user
to every device and organization. `GET /api/auth/session` returns the current values. Either
field may be left out. `locale` (#134) is "sv", "en" or null for the organization's default
language; the UI resolves user choice -> organization default -> "sv".
Unknown values are refused with 422 `invalid_field` (`field: ui_font|locale`,
`reason: invalid`). A changed font is audited as `user.preferences_updated`, a changed
language as `auth.locale_changed` (platform rows: `users` has no organization).
Docs: docs/architecture/appearance.md.
"""

from typing import Annotated, Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field, model_validator

from crm.audit.service import log_platform_audit
from crm.auth import preferences
from crm.auth.deps import CurrentUser, require_user
from crm.core.db import Database, get_db
from crm.core.errors import ApiError
from crm.tenant.tx import user_tx

router = APIRouter(prefix="/me/preferences", tags=["me"])


class PreferencesBody(BaseModel):
    ui_font: str | None = Field(default=None, max_length=32)
    locale: str | None = Field(default=None, max_length=8)

    @model_validator(mode="after")
    def _something(self) -> "PreferencesBody":
        if not self.model_fields_set & {"ui_font", "locale"}:
            raise ValueError("give ui_font, locale or both")
        return self


@router.put("")
async def update_preferences(
    body: PreferencesBody,
    current: Annotated[CurrentUser, Depends(require_user)],
    db: Annotated[Database, Depends(get_db)],
) -> dict[str, Any]:
    if body.ui_font is not None and body.ui_font not in preferences.UI_FONTS:
        raise ApiError(422, "invalid_field", details={"field": "ui_font", "reason": "invalid"})
    set_locale = "locale" in body.model_fields_set
    if set_locale and body.locale is not None and body.locale not in preferences.LOCALES:
        raise ApiError(422, "invalid_field", details={"field": "locale", "reason": "invalid"})
    # `users` is global; user_tx only sets the actor (this user, from the UI).
    async with user_tx(db, current.id) as conn:
        if body.ui_font is not None:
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
        if set_locale:
            found, before = await preferences.set_locale(conn, current.id, body.locale)
            if not found:
                raise ApiError(401, "unauthorized")
            if before != body.locale:
                await log_platform_audit(
                    conn,
                    "auth.locale_changed",
                    actor_user_id=current.id,
                    metadata={"from_locale": before, "to_locale": body.locale},
                )
        cur = await conn.execute("select ui_font, locale from users where id = %s", (current.id,))
        row = await cur.fetchone()
    if row is None:
        raise ApiError(401, "unauthorized")
    return {"ui_font": row["ui_font"], "locale": row["locale"]}
