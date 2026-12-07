"""Sponsor return obligations (Motprestationer, #50).

What a partner organization owes its sponsors (a logo on the vehicle, social media posts,
an event, …), each with a deadline, an Ansvarig (an owner column, so a handover moves a
leaving member's open obligations, #31), a status and a link to the evidence.

- Only on deals in a sponsorship pipeline (crm.kunder.sponsorship.sponsorship_deal).
- Levererad sets `delivered_at` (today in the org's time zone unless given); leaving
  Levererad clears it.
- "Skapa från paket" copies the deal's package's default obligations (#49) once per deal:
  the unique index on (deal_id, source_package_item_id) makes it idempotent.
- The company is the deal's, joined, never stored.
- Listed through the generic record list (#38: `records/sponsor_obligation`) and the bulk
  endpoint (#44: Byt ansvarig, Ändra status). Created, deleted, restored and status
  changes show on the deal's and the company's history (child events).
"""

import re
from collections.abc import Mapping, Sequence
from datetime import date, timedelta
from typing import Any
from uuid import UUID
from zoneinfo import ZoneInfo

from psycopg import sql

from crm.auth.permissions import permissions_for
from crm.core import clock
from crm.core.errors import ApiError
from crm.entities import soft_delete as trash
from crm.entities.ownership import can_own_records
from crm.entities.registry import REGISTRY, EntityType, FieldSpec, Ownable
from crm.kunder.conflicts import FieldChange, update_fields
from crm.kunder.sponsorship import sponsorship_deal
from crm.kunder.timeline_children import ChildEvent, Description, register_child_timeline_source
from crm.tenant.context import OrgContext
from crm.tenant.scoped import insert_scoped
from crm.tenant.tx import Connection

ENTITY = "sponsor_obligation"
TABLE = "sponsor_obligations"
TYPES = ("logo_placement", "social_media_post", "event", "website_logo", "other")
STATUSES = ("planned", "in_progress", "delivered", "cancelled")
OPEN_STATUSES = ("planned", "in_progress")
EDITABLE = (
    "type",
    "description",
    "due_date",
    "status",
    "responsible_user_id",
    "delivered_at",
    "evidence_url",
    "notes",
)
_HTTPS = re.compile(r"^https://[^\s]+$")
_F = "fields.sponsor_obligation"
_BASICS = "sponsorship.obligationGroup"

COMPANY_SQL = sql.SQL(
    "(select d.company_id from deals d where d.id = t.deal_id"
    " and d.organization_id = t.organization_id)"
)
SEASON_SQL = sql.SQL(
    "(select d.season from deals d where d.id = t.deal_id"
    " and d.organization_id = t.organization_id)"
)

OBLIGATION = REGISTRY.register(
    EntityType(
        entity_type=ENTITY,
        table=TABLE,
        label_key="entities.sponsor_obligation",
        display_sql="description",
        href_template="/o/{org_slug}/motprestationer",
        fields={
            "description": FieldSpec(
                f"{_F}.description", "text", sortable=True, filterable=True, editable=True,
                editor="text", default_visible=True, width=240, group=_BASICS,
            ),
            "company_id": FieldSpec(
                f"{_F}.company", "relation", relation_to="company", filterable=True,
                computed=True, sql_expr=COMPANY_SQL, default_visible=True, width=200,
            ),
            "deal_id": FieldSpec(
                f"{_F}.deal", "relation", relation_to="deal", filterable=True,
                default_visible=True, width=200, group=_BASICS,
            ),
            "season": FieldSpec(
                f"{_F}.season", "text", sortable=True, filterable=True, computed=True,
                sql_expr=SEASON_SQL, default_visible=True, width=100,
            ),
            "type": FieldSpec(
                f"{_F}.type", "select", TYPES, sortable=True, filterable=True, editable=True,
                editor="select", default_visible=True, width=180, group=_BASICS,
            ),
            "due_date": FieldSpec(
                f"{_F}.due_date", "date", sortable=True, filterable=True, editable=True,
                editor="date", default_visible=True, width=130, group=_BASICS,
            ),
            "status": FieldSpec(
                f"{_F}.status", "select", STATUSES, sortable=True, filterable=True,
                editable=True, editor="select", default_visible=True, width=130, group=_BASICS,
            ),
            "responsible_user_id": FieldSpec(
                f"{_F}.responsible", "user", sortable=True, filterable=True, editable=True,
                editor="user", default_visible=True, width=180, group=_BASICS,
            ),
            "delivered_at": FieldSpec(
                f"{_F}.delivered_at", "date", sortable=True, filterable=True, group=_BASICS
            ),
            "evidence_url": FieldSpec(
                f"{_F}.evidence_url", "text", editable=True, editor="url", group=_BASICS
            ),
            "notes": FieldSpec(f"{_F}.notes", "longtext", editable=True, group=_BASICS),
        },
        ownable=Ownable(
            "responsible_user_id",
            label_key=f"{_F}.responsible.label",
            handover_condition="status in ('planned', 'in_progress')",
        ),
        parent_refs=(),
        soft_deletable=True,
        generic_trash=True,
    )
)  # fmt: skip


def invalid(field: str, reason: str = "invalid") -> ApiError:
    return ApiError(422, "invalid_field", details={"field": field, "reason": reason})


def org_today(ctx: OrgContext) -> date:
    return clock.today(ZoneInfo(ctx.org.time_zone or "Europe/Stockholm"))


def _date(field: str, value: Any) -> date | None:
    if value is None or value == "" or isinstance(value, date):
        return value or None
    try:
        return date.fromisoformat(str(value))
    except ValueError:
        raise invalid(field) from None


async def clean(conn: Connection, ctx: OrgContext, values: Mapping[str, Any]) -> dict[str, Any]:
    unknown = set(values) - set(EDITABLE)
    if unknown:
        raise invalid(sorted(unknown)[0], "unknown")
    out: dict[str, Any] = {}
    for field, value in values.items():
        if field == "type":
            if value not in TYPES:
                raise invalid("type")
            out[field] = value
        elif field == "status":
            if value not in STATUSES:
                raise invalid("status")
            out[field] = value
        elif field == "description":
            text = str(value or "").strip()
            if not 1 <= len(text) <= 500:
                raise invalid("description", "required" if not text else "length")
            out[field] = text
        elif field in ("due_date", "delivered_at"):
            out[field] = _date(field, value)
        elif field == "responsible_user_id":
            if value in (None, ""):
                out[field] = None
                continue
            try:
                user = UUID(str(value))
            except ValueError:
                raise invalid(field) from None
            if not await can_own_records(conn, ctx, user):
                raise ApiError(422, "owner_not_assignable")
            out[field] = user
        elif field == "evidence_url":
            url = str(value or "").strip()
            if url and (not _HTTPS.match(url) or len(url) > 2000):
                raise invalid("evidence_url", "https")
            out[field] = url or None
        elif field == "notes":
            text = str(value or "").strip()
            if len(text) > 5000:
                raise invalid("notes", "length")
            out[field] = text or None
    return out


def _delivered(ctx: OrgContext, values: dict[str, Any], current: Mapping[str, Any] | None) -> None:
    """Levererad needs a delivery date (default today, org time zone); any other status
    has none."""
    status = values.get("status", current["status"] if current else "planned")
    if status == "delivered":
        if values.get("delivered_at") is None:
            values["delivered_at"] = (current or {}).get("delivered_at") or org_today(ctx)
    elif "status" in values or "delivered_at" in values:
        values["delivered_at"] = None


async def live_obligation(
    conn: Connection, ctx: OrgContext, obligation_id: UUID, *, deleted: bool = False
) -> dict[str, Any]:
    cur = await conn.execute(
        sql.SQL(
            "select * from sponsor_obligations where organization_id = %s and id = %s"
            " and deleted_at is {} null"
        ).format(sql.SQL("not" if deleted else "")),
        (ctx.org.id, obligation_id),
    )
    row = await cur.fetchone()
    if row is None:
        raise ApiError(404, "not_found")
    return dict(row)


async def create_obligation(
    conn: Connection, ctx: OrgContext, deal_id: UUID, values: Mapping[str, Any]
) -> dict[str, Any]:
    await sponsorship_deal(conn, ctx, deal_id)
    cleaned = await clean(conn, ctx, values)
    if "description" not in cleaned:
        raise invalid("description", "required")
    cleaned.setdefault("type", "other")
    _delivered(ctx, cleaned, None)
    # Ansvarig defaults to the creator (an owner column, #30) unless given (even as None).
    return dict(await insert_scoped(conn, ctx, TABLE, {**cleaned, "deal_id": deal_id}))


async def update_obligation_fields(
    conn: Connection,
    ctx: OrgContext,
    obligation_id: UUID,
    changes: Sequence[tuple[str, Any, Any]],
) -> dict[str, Any]:
    """Inline edit: `(field, expected, value)` per changed field (409 on a conflict)."""
    current = await live_obligation(conn, ctx, obligation_id)
    await sponsorship_deal(conn, ctx, current["deal_id"])
    cleaned = await clean(conn, ctx, {field: value for field, _, value in changes})
    expected = {field: exp for field, exp, _ in changes}
    _delivered(ctx, cleaned, current)
    field_changes = [
        FieldChange(field, expected.get(field, current[field]), value)
        for field, value in cleaned.items()
        if field in expected or value != current[field]
    ]
    if not field_changes:
        return current
    return await update_fields(conn, ctx, TABLE, obligation_id, field_changes)


async def delete_obligation(conn: Connection, ctx: OrgContext, obligation_id: UUID) -> None:
    await live_obligation(conn, ctx, obligation_id)
    await conn.execute(
        "update sponsor_obligations set deleted_at = now(), deleted_by_user_id = %s,"
        " updated_by_user_id = %s where organization_id = %s and id = %s",
        (ctx.user.id, ctx.user.id, ctx.org.id, obligation_id),
    )


async def restore_obligation(
    conn: Connection, ctx: OrgContext, obligation_id: UUID
) -> dict[str, Any]:
    row = await live_obligation(conn, ctx, obligation_id, deleted=True)
    trash.ensure_may_restore(ctx, row["deleted_by_user_id"])
    if row["source_package_item_id"] is not None:
        cur = await conn.execute(
            "select 1 from sponsor_obligations where organization_id = %s and deal_id = %s"
            " and source_package_item_id = %s and deleted_at is null",
            (ctx.org.id, row["deal_id"], row["source_package_item_id"]),
        )
        if await cur.fetchone():
            raise ApiError(409, "obligation_copied_again")
    await conn.execute(
        "update sponsor_obligations set deleted_at = null, deleted_by_user_id = null,"
        " updated_by_user_id = %s where organization_id = %s and id = %s",
        (ctx.user.id, ctx.org.id, obligation_id),
    )
    return await live_obligation(conn, ctx, obligation_id)


def default_season_start(season: str | None, today: date) -> date:
    """1 September of the season's first year (`2026/27` -> 2026-09-01); without a season,
    1 September of this year."""
    if season and re.match(r"^\d{4}/\d{2}$", season):
        return date(int(season[:4]), 9, 1)
    return date(today.year, 9, 1)


async def create_from_package(
    conn: Connection, ctx: OrgContext, deal_id: UUID, season_start: date
) -> list[dict[str, Any]]:
    """Copy the deal's package's default obligations; items already copied are skipped.
    Returns the obligations created now."""
    await sponsorship_deal(conn, ctx, deal_id)
    cur = await conn.execute(
        "select p.default_obligations, d.owner_user_id from deals d"
        " join sponsorship_packages p on p.id = d.sponsorship_package_id"
        " and p.organization_id = d.organization_id"
        " where d.organization_id = %s and d.id = %s",
        (ctx.org.id, deal_id),
    )
    row = await cur.fetchone()
    if row is None:
        raise invalid("sponsorship_package_id", "required")
    created = []
    for item in row["default_obligations"] or []:
        offset = item.get("due_offset_days")
        due = season_start + timedelta(days=int(offset)) if offset is not None else None
        kind = item.get("type") if item.get("type") in TYPES else "other"
        cur = await conn.execute(
            "insert into sponsor_obligations (organization_id, deal_id, type, description,"
            " due_date, responsible_user_id, source_package_item_id, created_by_user_id,"
            " updated_by_user_id) values (%s, %s, %s, %s, %s, %s, %s, %s, %s)"
            " on conflict (deal_id, source_package_item_id)"
            " where source_package_item_id is not null and deleted_at is null do nothing"
            " returning *",
            (
                ctx.org.id,
                deal_id,
                kind,
                str(item.get("description") or "").strip()[:500] or "-",
                due,
                row["owner_user_id"],
                item.get("id"),
                ctx.user.id,
                ctx.user.id,
            ),
        )
        inserted = await cur.fetchone()
        if inserted is not None:
            created.append(dict(inserted))
    return created


async def list_for_deal(conn: Connection, ctx: OrgContext, deal_id: UUID) -> list[dict[str, Any]]:
    cur = await conn.execute(
        "select t.* from sponsor_obligations t where t.organization_id = %s and t.deal_id = %s"
        " and t.deleted_at is null order by t.due_date nulls last, t.created_at, t.id",
        (ctx.org.id, deal_id),
    )
    return await present(conn, ctx, list(await cur.fetchall()))


async def present(
    conn: Connection, ctx: OrgContext, rows: Sequence[Mapping[str, Any]]
) -> list[dict[str, Any]]:
    deal_ids = list({row["deal_id"] for row in rows})
    cur = await conn.execute(
        "select d.id, d.name, d.season, d.deleted_at is not null as deleted,"
        " c.id as company_id, c.name as company_name, c.deleted_at is not null as company_deleted"
        " from deals d left join companies c"
        " on c.id = d.company_id and c.organization_id = d.organization_id"
        " where d.organization_id = %s and d.id = any(%s)",
        (ctx.org.id, deal_ids),
    )
    deals = {r["id"]: dict(r) for r in await cur.fetchall()}
    user_ids = list({row["responsible_user_id"] for row in rows if row["responsible_user_id"]})
    cur = await conn.execute(
        "select u.id, u.display_name, m.status, m.role from users u"
        " left join memberships m on m.user_id = u.id and m.organization_id = %s"
        " where u.id = any(%s)",
        (ctx.org.id, user_ids),
    )
    owners = {
        o["id"]: {
            "id": str(o["id"]),
            "name": o["display_name"],
            "active": o["status"] == "active",
            "read_only": o["role"] is not None
            and "records.write" not in permissions_for(o["role"]),
        }
        for o in await cur.fetchall()
    }
    today = org_today(ctx)
    out = []
    for row in rows:
        deal = deals.get(row["deal_id"], {})
        due = row["due_date"]
        out.append(
            {
                "id": str(row["id"]),
                "name": row["description"],
                "description": row["description"],
                "type": row["type"],
                "status": row["status"],
                "due_date": due.isoformat() if due else None,
                "overdue": bool(due and due < today and row["status"] in OPEN_STATUSES),
                "delivered_at": row["delivered_at"].isoformat() if row["delivered_at"] else None,
                "evidence_url": row["evidence_url"],
                "notes": row["notes"],
                "deal_id": str(row["deal_id"]),
                "deal": {
                    "id": str(row["deal_id"]),
                    "name": deal.get("name"),
                    "deleted": deal.get("deleted", False),
                },
                "season": deal.get("season"),
                "company_id": str(deal["company_id"]) if deal.get("company_id") else None,
                "company": {
                    "id": str(deal["company_id"]),
                    "name": deal["company_name"],
                    "deleted": deal["company_deleted"],
                }
                if deal.get("company_id")
                else None,
                "responsible_user_id": str(row["responsible_user_id"])
                if row["responsible_user_id"]
                else None,
                "owner": owners.get(row["responsible_user_id"]),
                "source_package_item_id": str(row["source_package_item_id"])
                if row["source_package_item_id"]
                else None,
                "created_at": row["created_at"].isoformat(),
                "updated_at": row["updated_at"].isoformat(),
                "deleted_at": row["deleted_at"].isoformat() if row["deleted_at"] else None,
            }
        )
    return out


def search(q: str) -> tuple[sql.Composable, list[Any]]:
    """The list's search (#38): the description, the deal's or its company's name."""
    escaped = q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    like = sql.SQL("like '%%' || f_unaccent(lower(%s)) || '%%' escape '\\'")
    return (
        sql.SQL(
            "(f_unaccent(lower(t.description)) {like} or exists (select 1 from deals d"
            " left join companies c on c.id = d.company_id"
            " and c.organization_id = d.organization_id"
            " where d.id = t.deal_id and d.organization_id = t.organization_id"
            " and (f_unaccent(lower(d.name)) {like}"
            " or f_unaccent(lower(coalesce(c.name, ''))) {like})))"
        ).format(like=like),
        [escaped, escaped, escaped],
    )


# --- history on the deal and its company ------------------------------------------------------

_ACTION_KEYS = {
    "created": "kunder.child.obligationAdded",
    "deleted": "kunder.child.obligationRemoved",
    "restored": "kunder.child.obligationRestored",
}


async def _describe(conn: Connection, event: ChildEvent) -> Description | None:
    row = event.snapshot or event.child
    params = {"description": row["description"]}
    if event.change is not None:
        _, _, new = event.change
        if new not in STATUSES:
            return None
        return Description(f"kunder.child.obligationStatus.{new}", params)
    key = _ACTION_KEYS.get(event.action)
    return Description(key, params) if key else None


register_child_timeline_source(ENTITY, "deal", "deal_id", _describe, fields=("status",))
register_child_timeline_source(
    ENTITY,
    "company",
    "deal_id",
    _describe,
    parent_sql="(select d.company_id from deals d where d.id = c.deal_id"
    " and d.organization_id = c.organization_id)",
    fields=("status",),
)
