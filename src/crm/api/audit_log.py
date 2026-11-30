"""The Granskningslogg (#27): an organization's audit log, read-only, for owners and admins.

- `GET  /api/o/{org_slug}/audit-log`: filters `from`, `to`, `actor`, `actions`,
  `include_requests`, `include_record_events`, plus `cursor`; 50 rows per page, newest first.
- `POST /api/o/{org_slug}/audit-log/export.csv` (the same filter as JSON): a CSV of up to
  20,000 rows. POST, not GET: it writes an `audit.exported` row, and GET requests never
  change state (#103; tests/integration/isolation/test_no_writes_on_get.py).

The API returns codes only (R5): the CSV holds action keys, outcome and actor-status codes
and the data itself (names, times in the organization's time zone); the page shows the
Swedish labels. Nothing here edits or deletes: the log is append-only (R4).
"""

import json
from collections.abc import Iterator
from datetime import date, datetime
from typing import Annotated, Any
from uuid import UUID
from zoneinfo import ZoneInfo

from fastapi import Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field

from crm.audit.actions import CATALOG
from crm.audit.query import (
    EXPORT_MAX_ROWS,
    PAGE_SIZE,
    AuditFilter,
    AuditRow,
    InvalidCursor,
    decode_cursor,
    encode_cursor,
    item_json,
    load_rows,
    resolve_actors,
    resolve_targets,
)
from crm.audit.service import log_audit
from crm.common.csv_safe import csv_lines
from crm.core.errors import ApiError
from crm.tenant.context import OrgContextDep
from crm.tenant.endpoints import NO_RECORD_INPUT, org_endpoint
from crm.tenant.routing import org_router
from crm.tenant.tx import org_tx

router = org_router(tags=["audit-log"])

_REASON = "reads the caller's own organization only; filters are dates, codes and a user id"


def _filter(
    date_from: date | None,
    date_to: date | None,
    actor: UUID | None,
    actions: list[str] | None,
    include_requests: bool,
    include_record_events: bool,
) -> AuditFilter:
    unknown = [action for action in actions or () if action not in CATALOG]
    if unknown:
        raise ApiError(422, "validation_error", details={"field": "actions"})
    if date_from and date_to and date_from > date_to:
        raise ApiError(422, "validation_error", details={"field": "to"})
    return AuditFilter(
        date_from=date_from,
        date_to=date_to,
        actor=actor,
        actions=tuple(sorted(set(actions or ()))),
        include_requests=include_requests,
        include_record_events=include_record_events,
    )


@org_endpoint(
    router,
    "GET",
    "/audit-log",
    permission="audit.read",
    kind="list",
    isolation=NO_RECORD_INPUT,
    reason=_REASON,
)
async def audit_log(
    ctx: OrgContextDep,
    date_from: Annotated[date | None, Query(alias="from")] = None,
    date_to: Annotated[date | None, Query(alias="to")] = None,
    actor: UUID | None = None,
    actions: Annotated[list[str] | None, Query(max_length=50)] = None,
    include_requests: bool = False,
    include_record_events: bool = False,
    cursor: Annotated[str | None, Query(max_length=200)] = None,
) -> dict[str, Any]:
    flt = _filter(date_from, date_to, actor, actions, include_requests, include_record_events)
    try:
        position = decode_cursor(cursor) if cursor else None
    except InvalidCursor:
        raise ApiError(400, "invalid_cursor") from None

    async with org_tx(ctx) as conn:
        rows = await load_rows(
            conn, ctx.org.id, ctx.org.time_zone, flt, cursor=position, limit=PAGE_SIZE + 1
        )
        page = rows[:PAGE_SIZE]
        users = await resolve_actors(conn, ctx.org.id, page)
        targets = await resolve_targets(conn, ctx.org.id, ctx.org.slug, page)

    more = len(rows) > PAGE_SIZE
    return {
        "items": [item_json(row, users, targets) for row in page],
        "next_cursor": encode_cursor(page[-1].occurred_at, page[-1].id) if more else None,
    }


class ExportFilter(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    date_from: date | None = Field(default=None, alias="from")
    date_to: date | None = Field(default=None, alias="to")
    actor: UUID | None = None
    actions: list[str] = Field(default_factory=list, max_length=50)
    include_requests: bool = False
    include_record_events: bool = False


CSV_HEADER = (
    "occurred_at",
    "actor",
    "actor_type",
    "actor_status",
    "action",
    "outcome",
    "target_type",
    "target_id",
    "target_name",
    "target_state",
    "http_method",
    "route",
    "status_code",
    "details",
)


def _actor_status(actor: dict[str, Any]) -> str:
    if actor["type"] != "user":
        return ""
    if actor["unknown"]:
        return "former_member"
    return "inactive" if actor["inactive"] else "active"


def _csv_row(item: dict[str, Any], zone: ZoneInfo) -> list[Any]:
    when = datetime.fromisoformat(item["occurred_at"]).astimezone(zone)
    actor = item["actor"]
    target = item["target"] or {}
    request = item.get("request") or {}
    if item["kind"] == "record":
        details: Any = ", ".join(field["field"] for field in item.get("fields") or [])
        action = f"record.{item['action']}"
    else:
        details = json.dumps(item["metadata"], ensure_ascii=False) if item["metadata"] else ""
        action = item["action"]
    return [
        when.strftime("%Y-%m-%d %H:%M:%S"),
        actor["name"] or "",
        actor["type"],
        _actor_status(actor),
        action,
        item["outcome"],
        target.get("type"),
        target.get("id"),
        target.get("name"),
        target.get("state") if target else None,
        request.get("method"),
        request.get("route"),
        request.get("status_code"),
        details,
    ]


@org_endpoint(
    router,
    "POST",
    "/audit-log/export.csv",
    permission="audit.read",
    kind="list",
    isolation=NO_RECORD_INPUT,
    reason=_REASON,
)
async def export_audit_log(ctx: OrgContextDep, body: ExportFilter) -> StreamingResponse:
    flt = _filter(
        body.date_from,
        body.date_to,
        body.actor,
        body.actions,
        body.include_requests,
        body.include_record_events,
    )
    async with org_tx(ctx) as conn:
        rows: list[AuditRow] = await load_rows(
            conn, ctx.org.id, ctx.org.time_zone, flt, limit=EXPORT_MAX_ROWS + 1
        )
        truncated = len(rows) > EXPORT_MAX_ROWS
        rows = rows[:EXPORT_MAX_ROWS]
        users = await resolve_actors(conn, ctx.org.id, rows)
        targets = await resolve_targets(conn, ctx.org.id, ctx.org.slug, rows)
        # In the same transaction: no export without its audit row.
        await log_audit(
            conn,
            ctx,
            "audit.exported",
            metadata={
                "row_count": len(rows),
                "format": "csv",
                "truncated": truncated,
                "filter": flt.as_metadata(),
            },
        )

    zone = ZoneInfo(ctx.org.time_zone)
    items = [item_json(row, users, targets) for row in rows]

    def lines() -> Iterator[str]:
        yield from csv_lines(CSV_HEADER, (_csv_row(item, zone) for item in items))

    filename = f"granskningslogg-{ctx.org.slug}-{date.today().isoformat()}.csv"
    return StreamingResponse(
        (line.encode("utf-8") for line in lines()),
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "X-CRM-Export-Truncated": "true" if truncated else "false",
            "X-CRM-Export-Rows": str(len(rows)),
            "Cache-Control": "no-store",
        },
    )
