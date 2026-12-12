"""The signed-in user's own interface preferences, stored on `users` (global, not per
organization): Inställningar → Utseende.

`ui_font` picks one of a few system font stacks (no web fonts); the keys match the CHECK
constraint in migrations/0065_user_ui_font.sql and the CSS in
frontend/src/styles/tokens.css. Docs: docs/architecture/appearance.md.
"""

from uuid import UUID

from crm.auth.sessions import Connection

UI_FONTS: tuple[str, ...] = ("system", "serif", "rounded", "legible", "mono")
DEFAULT_UI_FONT = "system"


async def set_ui_font(conn: Connection, user_id: UUID, ui_font: str) -> str | None:
    """Store the user's font and return the previous one (None when there is no such user).

    Call inside a transaction: the row is locked between reading and writing."""
    if ui_font not in UI_FONTS:
        raise ValueError("unknown ui_font")
    cur = await conn.execute("select ui_font from users where id = %s for update", (user_id,))
    row = await cur.fetchone()
    if row is None:
        return None
    if row["ui_font"] != ui_font:
        await conn.execute("update users set ui_font = %s where id = %s", (ui_font, user_id))
    previous: str = row["ui_font"]
    return previous


LOCALES = ("sv", "en")


async def set_locale(
    conn: Connection, user_id: UUID, locale: str | None
) -> tuple[bool, str | None]:
    """Store the user's UI language (#134), None for the organization's default. Returns
    (found, previous); call inside a transaction: the row is locked between read and write."""
    if locale is not None and locale not in LOCALES:
        raise ValueError("unknown locale")
    cur = await conn.execute("select locale from users where id = %s for update", (user_id,))
    row = await cur.fetchone()
    if row is None:
        return False, None
    if row["locale"] != locale:
        await conn.execute("update users set locale = %s where id = %s", (locale, user_id))
    previous: str | None = row["locale"]
    return True, previous
