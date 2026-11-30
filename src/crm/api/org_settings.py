"""Organization settings (#23): the Allmänt page, the slug and the typed sections.

GET   /api/o/{org_slug}/settings/general
PATCH /api/o/{org_slug}/settings/general            (org.settings.update)
PATCH /api/o/{org_slug}/settings/slug               (org.slug.update)
GET   /api/o/{org_slug}/settings/slug-availability  (org.settings.update)
GET   /api/o/{org_slug}/settings/sections/{section}
PATCH /api/o/{org_slug}/settings/sections/{section}
"""

from datetime import datetime
from typing import Annotated, Any, Literal
from zoneinfo import available_timezones

import psycopg
from fastapi import Body, Query
from psycopg import sql
from pydantic import BaseModel, Field, ValidationError, field_validator

from crm.audit.service import log_audit
from crm.auth.permissions import can
from crm.core.errors import ApiError
from crm.tenant import settings as sections
from crm.tenant.context import OrgContextDep
from crm.tenant.endpoints import NO_RECORD_INPUT, org_endpoint
from crm.tenant.routing import org_router
from crm.tenant.slug import InvalidSlug, validate_slug
from crm.tenant.tx import org_tx

router = org_router(tags=["settings"])

OWN_ORG = "acts only on the caller's own organization; the path names no other record"

Kind = Literal["company", "association", "other"]
Locale = Literal["sv", "en"]
Currency = Literal["SEK", "EUR", "NOK", "DKK", "USD"]
Accent = Literal["slate", "blue", "green", "amber", "red", "violet", "teal", "pink"]

_TIME_ZONES = frozenset(available_timezones())


class GeneralPatch(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=100)
    kind: Kind | None = None
    default_locale: Locale | None = None
    time_zone: str | None = None
    currency: Currency | None = None
    accent_color: Accent | None = None
    expected_updated_at: datetime

    @field_validator("name")
    @classmethod
    def _name(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip()
        if not 2 <= len(value) <= 100:
            raise ValueError("length")
        return value

    @field_validator("time_zone")
    @classmethod
    def _time_zone(cls, value: str | None) -> str | None:
        if value is not None and value not in _TIME_ZONES:
            raise ValueError("unknown time zone")
        return value


def validation_error(error: ValidationError) -> ApiError:
    """422 with `fields: {name: pydantic error type}`; the UI maps types to Swedish text."""
    fields = {
        ".".join(str(part) for part in item["loc"]) or "body": item["type"]
        for item in error.errors(include_input=False, include_url=False)
    }
    return ApiError(422, "validation_error", details={"fields": fields})


_GENERAL = """
select o.name, o.slug, o.kind, o.default_locale, o.time_zone, o.currency, o.accent_color,
       o.updated_at, o.updated_by_user_id, u.display_name as updated_by_name
from organizations o
left join users u on u.id = o.updated_by_user_id
where o.id = %s
"""


def _general(row: dict[str, Any], ctx: Any) -> dict[str, Any]:
    return {
        "name": row["name"],
        "slug": row["slug"],
        "kind": row["kind"],
        "default_locale": row["default_locale"],
        "time_zone": row["time_zone"],
        "currency": str(row["currency"]).strip(),
        "accent_color": row["accent_color"],
        "updated_at": row["updated_at"].isoformat(),
        "updated_by": (
            {"id": str(row["updated_by_user_id"]), "name": row["updated_by_name"]}
            if row["updated_by_user_id"]
            else None
        ),
        "can_edit": can(ctx, "org.settings.update"),
        "can_change_slug": can(ctx, "org.slug.update"),
    }


@org_endpoint(
    router,
    "GET",
    "/settings/general",
    permission="records.read",
    kind="read",
    isolation=NO_RECORD_INPUT,
    reason=OWN_ORG,
)
async def get_general(ctx: OrgContextDep) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        cur = await conn.execute(_GENERAL, (ctx.org.id,))
        row = await cur.fetchone()
    if row is None:
        raise ApiError(404, "not_found")
    return _general(row, ctx)


@org_endpoint(
    router,
    "PATCH",
    "/settings/general",
    permission="org.settings.update",
    kind="write",
    isolation=NO_RECORD_INPUT,
    reason=OWN_ORG,
)
async def update_general(
    ctx: OrgContextDep, body: Annotated[dict[str, Any], Body()]
) -> dict[str, Any]:
    try:
        patch = GeneralPatch.model_validate(body)
    except ValidationError as error:
        raise validation_error(error) from None
    changes = patch.model_dump(exclude_none=True, exclude={"expected_updated_at"})
    async with org_tx(ctx) as conn:
        if changes:
            assignments = sql.SQL(", ").join(
                sql.SQL("{} = {}").format(sql.Identifier(column), sql.Placeholder(column))
                for column in changes
            )
            cur = await conn.execute(
                sql.SQL(
                    "update organizations set {}, updated_by_user_id = %(user)s"
                    " where id = %(org)s and updated_at = %(expected)s"
                ).format(assignments),
                {
                    **changes,
                    "user": ctx.user.id,
                    "org": ctx.org.id,
                    "expected": patch.expected_updated_at,
                },
            )
            if cur.rowcount == 0:
                raise ApiError(409, "stale_write")
            await log_audit(
                conn,
                ctx,
                "org.settings_updated",
                target=("organization", ctx.org.id),
                metadata={"section": "general", "keys": sorted(changes)},
            )
        cur = await conn.execute(_GENERAL, (ctx.org.id,))
        row = await cur.fetchone()
    if row is None:
        raise ApiError(404, "not_found")
    return _general(row, ctx)


async def _slug_problem(conn: Any, ctx: Any, slug: str) -> str | None:
    """None when the slug may be used by this organization, else an error code."""
    try:
        validate_slug(slug)
    except InvalidSlug as error:
        return error.code
    if slug == ctx.org.slug:
        return None
    cur = await conn.execute("select crm_slug_exists(%s) as taken", (slug,))
    row = await cur.fetchone()
    return "slug_taken" if row and row["taken"] else None


@org_endpoint(
    router,
    "GET",
    "/settings/slug-availability",
    # Reveals only whether a slug is taken (as crm_slug_exists does); changing the slug
    # itself is owner-only.
    permission="org.settings.update",
    kind="read",
    isolation=NO_RECORD_INPUT,
    reason=OWN_ORG,
)
async def slug_availability(
    ctx: OrgContextDep, slug: Annotated[str, Query(max_length=60)] = ""
) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        problem = await _slug_problem(conn, ctx, slug)
    return {"available": problem is None, "reason": problem}


class SlugBody(BaseModel):
    slug: str = Field(max_length=60)


@org_endpoint(
    router,
    "PATCH",
    "/settings/slug",
    permission="org.slug.update",
    kind="write",
    isolation=NO_RECORD_INPUT,
    reason=OWN_ORG,
)
async def change_slug(ctx: OrgContextDep, body: SlugBody) -> dict[str, str]:
    slug = body.slug.strip()
    try:
        async with org_tx(ctx) as conn:
            problem = await _slug_problem(conn, ctx, slug)
            if problem:
                raise ApiError(409 if problem == "slug_taken" else 422, problem)
            if slug != ctx.org.slug:
                await conn.execute(
                    "update organizations set slug = %s, updated_by_user_id = %s where id = %s",
                    (slug, ctx.user.id, ctx.org.id),
                )
                await log_audit(
                    conn,
                    ctx,
                    "org.slug_changed",
                    target=("organization", ctx.org.id),
                    metadata={"from_slug": ctx.org.slug, "to_slug": slug},
                )
    except psycopg.errors.UniqueViolation:
        # Taken between the check and the update.
        raise ApiError(409, "slug_taken") from None
    return {"slug": slug}


@org_endpoint(
    router,
    "GET",
    "/settings/sections/{section}",
    permission="records.read",
    kind="read",
    isolation=NO_RECORD_INPUT,
    reason=OWN_ORG,
)
async def get_section(ctx: OrgContextDep, section: str) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        values = await sections.get_org_settings(conn, ctx, section)
    return values.model_dump(mode="json")


@org_endpoint(
    router,
    "PATCH",
    "/settings/sections/{section}",
    permission="records.read",
    kind="write",
    isolation=NO_RECORD_INPUT,
    reason=OWN_ORG,
)
async def update_section(
    ctx: OrgContextDep, section: str, body: Annotated[dict[str, Any], Body()]
) -> dict[str, Any]:
    # The section's own write permission is checked by update_org_settings.
    try:
        async with org_tx(ctx) as conn:
            values = await sections.update_org_settings(conn, ctx, section, body)
    except ValidationError as error:
        raise validation_error(error) from None
    return values.model_dump(mode="json")
