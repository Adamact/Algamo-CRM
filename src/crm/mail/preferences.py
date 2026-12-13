"""A member's mail preferences in one organization (#75): **Öppna utkast i**, the way the
compose dialog's primary button opens a prepared email. One row per organization and
member. A member without a row gets the default of the provider they sign in with
(#124): Gmail for a Google account, otherwise Outlook. Changes go through the table's
history trigger (who, when, old → new) and the audit log
(`mail_preference.open_method_changed`).
"""

from typing import Any
from uuid import UUID

from crm.audit.service import log_audit
from crm.entities.registry import REGISTRY, EntityType, FieldSpec
from crm.tenant.context import OrgContext
from crm.tenant.tx import Connection

ENTITY = "membership_mail_preference"
TABLE = "membership_mail_preferences"
# `clipboard` is a one-off action in the dialog, never a default.
OPEN_METHODS = ("outlook_web", "gmail", "eml", "mailto")
DEFAULT_OPEN_METHOD = "outlook_web"
# The default for a member whose latest external sign-in was with Google (#124).
GOOGLE_DEFAULT_OPEN_METHOD = "gmail"

MAIL_PREFERENCE = REGISTRY.register(
    EntityType(
        entity_type=ENTITY,
        table=TABLE,
        label_key="entities.membership_mail_preference",
        display_sql="default_open_method",
        href_template="/o/{org_slug}/settings/email",
        fields={
            "default_open_method": FieldSpec(
                "fields.membership_mail_preference.default_open_method", "select", OPEN_METHODS
            ),
        },
    )
)


async def signed_in_default(conn: Connection, user_id: UUID) -> str:
    """The default **Öppna utkast i** for a member who never chose: the provider of the
    external account they last signed in with (Google: Gmail), else Outlook."""
    cur = await conn.execute(
        "select provider from user_identities where user_id = %s"
        " order by last_login_at desc nulls last, created_at desc limit 1",
        (user_id,),
    )
    row = await cur.fetchone()
    if row is not None and row["provider"] == "google":
        return GOOGLE_DEFAULT_OPEN_METHOD
    return DEFAULT_OPEN_METHOD


async def _stored(conn: Connection, org_id: UUID, user_id: UUID) -> str | None:
    cur = await conn.execute(
        "select default_open_method from membership_mail_preferences"
        " where organization_id = %s and user_id = %s and deleted_at is null",
        (org_id, user_id),
    )
    row = await cur.fetchone()
    return row["default_open_method"] if row else None


async def default_open_method(conn: Connection, org_id: UUID, user_id: UUID) -> str:
    stored = await _stored(conn, org_id, user_id)
    return stored if stored is not None else await signed_in_default(conn, user_id)


async def get_preferences(conn: Connection, ctx: OrgContext) -> dict[str, Any]:
    """The caller's own preferences in this organization."""
    return {"default_open_method": await default_open_method(conn, ctx.org.id, ctx.user.id)}


async def set_default_open_method(conn: Connection, ctx: OrgContext, method: str) -> dict[str, Any]:
    """Store the caller's own choice. An unchanged value writes nothing (no empty history
    entry, no audit row); storing the default the member already had does write a row,
    so a later change of sign-in provider no longer moves it."""
    if method not in OPEN_METHODS:
        raise ValueError(f"unknown open method {method!r}")
    stored = await _stored(conn, ctx.org.id, ctx.user.id)
    previous = stored if stored is not None else await signed_in_default(conn, ctx.user.id)
    await conn.execute(
        "insert into membership_mail_preferences (organization_id, user_id,"
        " default_open_method, created_by_user_id, updated_by_user_id)"
        " values (%s, %s, %s, %s, %s)"
        " on conflict (organization_id, user_id) do update"
        " set default_open_method = excluded.default_open_method,"
        " updated_by_user_id = excluded.updated_by_user_id, deleted_at = null,"
        " deleted_by_user_id = null"
        " where membership_mail_preferences.default_open_method"
        " is distinct from excluded.default_open_method"
        " or membership_mail_preferences.deleted_at is not null",
        (ctx.org.id, ctx.user.id, method, ctx.user.id, ctx.user.id),
    )
    if previous != method:
        await log_audit(
            conn,
            ctx,
            "mail_preference.open_method_changed",
            metadata={"from_method": previous, "to_method": method},
        )
    return {"default_open_method": method}
