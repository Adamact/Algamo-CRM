"""Inställningar → Arbetsdagar (#86): working weekdays, afton rules and the
organization's own non-working periods.

GET    /api/o/{org_slug}/settings/calendar                       every member
PUT    /api/o/{org_slug}/settings/calendar                       org.settings.update
GET    /api/o/{org_slug}/settings/calendar/ranges?include_deleted=true
POST   /api/o/{org_slug}/settings/calendar/ranges                org.settings.update
PATCH  /api/o/{org_slug}/settings/calendar/ranges/{range_id}     org.settings.update
DELETE /api/o/{org_slug}/settings/calendar/ranges/{range_id}     soft delete
POST   /api/o/{org_slug}/settings/calendar/ranges/{range_id}/restore
"""

from typing import Annotated, Any
from uuid import UUID

from fastapi import Query, Response

from crm.auth.permissions import can
from crm.calendar import AFTON_KEYS
from crm.calendar import org_calendar as service
from crm.calendar.org_calendar import CalendarSettings, CalendarSettingsInput, RangeInput
from crm.tenant.context import OrgContext, OrgContextDep
from crm.tenant.endpoints import NO_RECORD_INPUT, org_endpoint
from crm.tenant.routing import org_router
from crm.tenant.tx import Connection, org_tx

router = org_router(tags=["settings"])

OWN_ORG = "acts only on the caller's own organization's settings; no record ids as input"


def other_org_range(f: Any) -> dict[str, Any]:
    return {"path": {"range_id": f.b.non_working_range.id}}


def other_org_range_patch(f: Any) -> dict[str, Any]:
    return {
        "path": {"range_id": f.b.non_working_range.id},
        "json": {"start_date": "2026-07-06", "end_date": "2026-07-31", "label": "Semester"},
    }


async def user_ref(conn: Connection, user_id: UUID | None) -> dict[str, str] | None:
    if user_id is None:
        return None
    cur = await conn.execute("select display_name from users where id = %s", (user_id,))
    row = await cur.fetchone()
    return {"id": str(user_id), "name": row["display_name"] if row else ""}


async def _settings(conn: Connection, ctx: OrgContext, value: CalendarSettings) -> dict[str, Any]:
    return {
        "id": str(value.id) if value.id else None,
        "time_zone": value.time_zone,
        "working_weekdays": list(value.working_weekdays),
        "afton_rules": {key: value.afton_rules[key] for key in AFTON_KEYS},
        "updated_at": value.updated_at.isoformat() if value.updated_at else None,
        "updated_by": await user_ref(conn, value.updated_by_user_id),
        "can_edit": can(ctx, "org.settings.update"),
    }


def _range(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": str(row["id"]),
        "start_date": row["start_date"].isoformat(),
        "end_date": row["end_date"].isoformat(),
        "label": row["label"],
        "deleted_at": row["deleted_at"].isoformat() if row["deleted_at"] else None,
    }


@org_endpoint(
    router,
    "GET",
    "/settings/calendar",
    permission="records.read",
    kind="read",
    isolation=NO_RECORD_INPUT,
    reason=OWN_ORG,
)
async def get_calendar_settings(ctx: OrgContextDep) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        return await _settings(conn, ctx, await service.calendar_settings(conn, ctx.org.id))


@org_endpoint(
    router,
    "PUT",
    "/settings/calendar",
    permission="org.settings.update",
    kind="write",
    isolation=NO_RECORD_INPUT,
    reason=OWN_ORG,
)
async def save_calendar_settings(ctx: OrgContextDep, body: CalendarSettingsInput) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        value = await service.update_calendar_settings(conn, ctx, body)
        return await _settings(conn, ctx, value)


@org_endpoint(
    router,
    "GET",
    "/settings/calendar/ranges",
    permission="records.read",
    kind="list",
    isolation=NO_RECORD_INPUT,
    reason=OWN_ORG,
)
async def list_ranges(
    ctx: OrgContextDep, include_deleted: Annotated[bool, Query()] = False
) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        rows = await service.list_ranges(conn, ctx.org.id, include_deleted=include_deleted)
    return {"ranges": [_range(row) for row in rows]}


@org_endpoint(
    router,
    "POST",
    "/settings/calendar/ranges",
    permission="org.settings.update",
    kind="write",
    isolation=NO_RECORD_INPUT,
    reason="creates a range in the caller's own organization; no record ids as input",
)
async def create_range(ctx: OrgContextDep, body: RangeInput, response: Response) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        row = await service.create_range(conn, ctx, body)
    response.status_code = 201
    return {"range": _range(row)}


@org_endpoint(
    router, "PATCH", "/settings/calendar/ranges/{range_id}", permission="org.settings.update",
    kind="write", isolation=other_org_range_patch,
)  # fmt: skip
async def update_range(ctx: OrgContextDep, range_id: UUID, body: RangeInput) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        row = await service.update_range(conn, ctx, range_id, body)
    return {"range": _range(row)}


@org_endpoint(
    router, "DELETE", "/settings/calendar/ranges/{range_id}", permission="org.settings.update",
    kind="write", isolation=other_org_range,
)  # fmt: skip
async def delete_range(ctx: OrgContextDep, range_id: UUID) -> Response:
    async with org_tx(ctx) as conn:
        await service.delete_range(conn, ctx, range_id)
    return Response(status_code=204)


@org_endpoint(
    router, "POST", "/settings/calendar/ranges/{range_id}/restore",
    permission="org.settings.update", kind="write", isolation=other_org_range,
)  # fmt: skip
async def restore_range(ctx: OrgContextDep, range_id: UUID) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        row = await service.restore_range(conn, ctx, range_id)
    return {"range": _range(row)}
