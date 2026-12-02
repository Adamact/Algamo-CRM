"""A member's mail preferences in one organization (#75): **Öppna utkast i**, the way the
compose dialog's primary button opens a prepared email. One row per organization and
member; a member without a row gets the default. Changes go through the table's history
trigger (who, when, old → new).
"""

from typing import Any
from uuid import UUID

from crm.entities.registry import REGISTRY, EntityType, FieldSpec
from crm.tenant.context import OrgContext
from crm.tenant.tx import Connection

ENTITY = "membership_mail_preference"
TABLE = "membership_mail_preferences"
# `clipboard` is a one-off action in the dialog, never a default.
OPEN_METHODS = ("outlook_web", "eml", "mailto")
DEFAULT_OPEN_METHOD = "outlook_web"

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


async def default_open_method(conn: Connection, org_id: UUID, user_id: UUID) -> str:
    cur = await conn.execute(
        "select default_open_method from membership_mail_preferences"
        " where organization_id = %s and user_id = %s and deleted_at is null",
        (org_id, user_id),
    )
    row = await cur.fetchone()
    return row["default_open_method"] if row else DEFAULT_OPEN_METHOD


async def get_preferences(conn: Connection, ctx: OrgContext) -> dict[str, Any]:
    """The caller's own preferences in this organization."""
    return {"default_open_method": await default_open_method(conn, ctx.org.id, ctx.user.id)}


async def set_default_open_method(conn: Connection, ctx: OrgContext, method: str) -> dict[str, Any]:
    """Store the caller's own choice. An unchanged value writes nothing (no empty history
    entry)."""
    if method not in OPEN_METHODS:
        raise ValueError(f"unknown open method {method!r}")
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
    return {"default_open_method": method}
