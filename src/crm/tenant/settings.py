"""Typed per-section organization settings in `organizations.settings` (#23).

Each epic registers its own section with a pydantic model that carries the defaults:

    class FollowUpSettings(BaseModel):
        days: int = 3

    register_settings_section("followUp", FollowUpSettings)

`get_org_settings` always returns a complete model (defaults for `{}`), and
`update_org_settings` writes **only that section's key** with `jsonb_set`, so two admins
saving different sections never overwrite each other. The history trigger records the
change as `settings.<section>`; each save also writes `org.settings_updated` to the audit
log with the changed keys (not the values).
"""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from psycopg.types.json import Jsonb
from pydantic import BaseModel

from crm.audit.service import log_audit
from crm.auth.permissions import Permission, can, forbidden
from crm.core.errors import ApiError
from crm.tenant.context import OrgContext
from crm.tenant.tx import Connection

# Checks a section's new values against the database (a stage of this organization, say)
# before they are stored; raises ApiError to refuse them.
Validator = Callable[[Connection, OrgContext, BaseModel], Awaitable[None]]


@dataclass(frozen=True)
class SettingsSection:
    name: str
    model: type[BaseModel]
    read_permission: Permission
    write_permission: Permission
    validate: Validator | None = None


_SECTIONS: dict[str, SettingsSection] = {}


class SettingsSectionError(ValueError):
    """A section is registered twice or its model has no defaults."""


def register_settings_section(
    name: str,
    model: type[BaseModel],
    *,
    read_permission: Permission = "records.read",
    write_permission: Permission = "org.settings.update",
    validate: Validator | None = None,
) -> SettingsSection:
    if name in _SECTIONS:
        raise SettingsSectionError(f"settings section {name!r} is already registered")
    try:
        model()
    except Exception as error:
        raise SettingsSectionError(f"{name!r}: every field needs a default") from error
    section = SettingsSection(name, model, read_permission, write_permission, validate)
    _SECTIONS[name] = section
    return section


def unregister_settings_section(name: str) -> None:
    """For tests."""
    _SECTIONS.pop(name, None)


def settings_section(name: str) -> SettingsSection:
    try:
        return _SECTIONS[name]
    except KeyError:
        raise ApiError(404, "not_found") from None


async def get_org_settings(conn: Connection, ctx: OrgContext, section: str) -> BaseModel:
    spec = settings_section(section)
    if not can(ctx, spec.read_permission):
        raise forbidden()
    cur = await conn.execute(
        "select settings -> %s as value from organizations where id = %s", (section, ctx.org.id)
    )
    row = await cur.fetchone()
    stored = row["value"] if row and isinstance(row["value"], dict) else {}
    return spec.model.model_validate(stored)


async def update_org_settings(
    conn: Connection, ctx: OrgContext, section: str, patch: dict[str, Any]
) -> BaseModel:
    """Validate the patch on top of the current values and store only this section."""
    spec = settings_section(section)
    if not can(ctx, spec.write_permission):
        raise forbidden()
    current = await get_org_settings(conn, ctx, section)
    updated = spec.model.model_validate({**current.model_dump(), **patch})
    changed = sorted(
        key for key, value in updated.model_dump().items() if current.model_dump().get(key) != value
    )
    if changed:
        if spec.validate is not None:
            await spec.validate(conn, ctx, updated)
        await conn.execute(
            "update organizations"
            " set settings = jsonb_set(settings, %s::text[], %s, true), updated_by_user_id = %s"
            " where id = %s",
            ([section], Jsonb(updated.model_dump(mode="json")), ctx.user.id, ctx.org.id),
        )
        await log_audit(
            conn,
            ctx,
            "org.settings_updated",
            target=("organization", ctx.org.id),
            metadata={"section": section, "keys": changed},
        )
    return updated
