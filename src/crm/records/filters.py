"""Typed filters for record lists (#38).

A filter is `{"field", "op", "value"}`. The operators a field takes follow from its
registry type (`filter_kind`); filters combine with AND. The same schema is reused by
saved views (#43), bulk actions (#44) and the kanban (#45); the TypeScript twin is
frontend/src/lib/filters.ts.

Every value is a bound parameter. Text matching is accent- and case-insensitive with
`%`, `_` and `\\` escaped, so a value is always literal. Ids are only ever compared with
rows of the caller's organization, so another org's id matches nothing. Relative dates
("i dag", "senaste 7 dagar") are resolved at query time in the org's time zone.

One filter is not a field: `{"field": "import_batch", "op": "is", "value": <batch id>}`
(#60, "Visa importerade kunder") keeps the records an import created or updated, resolved
in SQL through `import_rows.result_record_id` of the caller's organization.
"""

import re
from datetime import date, timedelta
from typing import Any, Literal
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from psycopg import sql
from pydantic import BaseModel, ConfigDict, Field

from crm.core import clock
from crm.core.errors import ApiError
from crm.entities.registry import EntityType, FieldSpec
from crm.tenant.context import OrgContext

Kind = Literal["text", "select", "tags", "number", "date", "user", "relation", "boolean"]

OPERATORS: dict[str, tuple[str, ...]] = {
    "text": ("contains", "not_contains", "is", "empty", "not_empty"),
    "select": ("any_of", "none_of", "empty", "not_empty"),
    "tags": ("any_of", "none_of", "empty", "not_empty"),
    "number": ("eq", "ne", "gt", "gte", "lt", "lte", "empty"),
    "date": ("is", "before", "after", "today", "overdue", "last_days", "next_days", "empty"),
    "user": ("is", "me", "empty", "inactive", "no_active"),
    "relation": ("is", "empty"),
    "boolean": ("true", "false"),
}
# Operators that take no value.
NO_VALUE = frozenset(
    {"empty", "not_empty", "today", "overdue", "me", "inactive", "no_active", "true", "false"}
)
# "Försenad" (before today in the org's time zone) only on deadline fields (FieldSpec.due).
DUE_ONLY = frozenset({"overdue"})
# Not for a field every row has a value in (FieldSpec.always_set).
EMPTY_OPS = frozenset({"empty", "not_empty"})

# The records an import wrote (#60): not a registry field.
IMPORT_BATCH = "import_batch"
IMPORTED_ENTITIES = frozenset({"company", "person", "deal"})

# Tag junctions per entity: (table, parent column).
TAG_JUNCTIONS = {"company": ("company_tags", "company_id"), "person": ("person_tags", "person_id")}

_TIMESTAMP = re.compile(r"_at$")


class Filter(BaseModel):
    model_config = ConfigDict(extra="forbid")

    field: str = Field(max_length=63)
    op: str = Field(max_length=20)
    value: Any = None


class FilterError(ApiError):
    def __init__(self, reason: str, field: str | None = None) -> None:
        super().__init__(400, "invalid_filter", details={"reason": reason, "field": field})


def filter_kind(spec: FieldSpec) -> Kind | None:
    """The filter (and sort) kind of a registry field; None if it cannot be filtered."""
    if spec.type in ("text", "longtext"):
        return "number" if spec.editor == "number" else "text"
    mapping: dict[str, Kind] = {
        "select": "select",
        "tags": "tags",
        "money": "number",
        "money_minor": "number",
        "date": "date",
        "user": "user",
        "relation": "relation",
        "boolean": "boolean",
    }
    return mapping.get(spec.type)


def column_expr(entity: EntityType, name: str, spec: FieldSpec) -> sql.Composable:
    """The field's SQL over the list query's row `t`."""
    if spec.sql_expr is not None:
        return spec.sql_expr
    return sql.SQL("t.{}").format(sql.Identifier(name))


def is_timestamp(name: str, spec: FieldSpec) -> bool:
    return spec.type == "date" and bool(_TIMESTAMP.search(name))


def org_zone(ctx: OrgContext) -> ZoneInfo:
    try:
        return ZoneInfo(ctx.org.time_zone or "Europe/Stockholm")
    except ZoneInfoNotFoundError:
        return ZoneInfo("Europe/Stockholm")


def escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _text(value: Any, field: str) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > 500:
        raise FilterError("value", field)
    return value.strip()


def _number(value: Any, field: str) -> float:
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise FilterError("value", field)
    return value


def _uuid(value: Any, field: str) -> UUID:
    try:
        return UUID(str(value))
    except ValueError:
        raise FilterError("value", field) from None


def _date(value: Any, field: str) -> date:
    try:
        return date.fromisoformat(str(value))
    except ValueError:
        raise FilterError("value", field) from None


def _days(value: Any, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= 3650:
        raise FilterError("value", field)
    return value


def _strings(value: Any, field: str) -> list[str]:
    if not isinstance(value, list) or not value or len(value) > 100:
        raise FilterError("value", field)
    if not all(isinstance(v, str) and 0 < len(v) <= 100 for v in value):
        raise FilterError("value", field)
    return value


def build_filter(
    ctx: OrgContext, entity: EntityType, item: Filter
) -> tuple[sql.Composable, list[Any]]:
    """`(where fragment, params)` for one filter, or 400 `invalid_filter`."""
    if item.field == IMPORT_BATCH:
        return _imported(entity, item)
    spec = entity.fields.get(item.field)
    if spec is None or not spec.filterable:
        raise FilterError("field", item.field)
    kind = filter_kind(spec)
    if kind is None or item.op not in OPERATORS[kind]:
        raise FilterError("operator", item.field)
    if item.op in DUE_ONLY and not spec.due:
        raise FilterError("operator", item.field)
    if item.op in EMPTY_OPS and spec.always_set:
        raise FilterError("operator", item.field)
    if item.op in NO_VALUE and item.value not in (None, "", []):
        raise FilterError("value", item.field)
    expr = column_expr(entity, item.field, spec)
    op, value, field = item.op, item.value, item.field

    if op == "empty":
        if kind == "tags":
            return _tags_exist(entity, field, negate=True), []
        if kind == "text":
            return sql.SQL("coalesce({}::text, '') = ''").format(expr), []
        if spec.empty_condition is not None:
            return sql.SQL("({} is null and {})").format(expr, spec.empty_condition), []
        return sql.SQL("{} is null").format(expr), []
    if op == "not_empty":
        if kind == "tags":
            return _tags_exist(entity, field), []
        if kind == "text":
            return sql.SQL("coalesce({}::text, '') <> ''").format(expr), []
        return sql.SQL("{} is not null").format(expr), []

    if kind == "text":
        text = _text(value, field)
        normalized = sql.SQL("f_unaccent(lower(coalesce({}::text, '')))").format(expr)
        if op == "is":
            return sql.SQL("{} = f_unaccent(lower(%s))").format(normalized), [text]
        like = sql.SQL("{} like '%%' || f_unaccent(lower(%s)) || '%%' escape '\\'").format(
            normalized
        )
        if op == "contains":
            return like, [escape_like(text)]
        return sql.SQL("not ({})").format(like), [escape_like(text)]

    if kind == "select":
        values = _strings(value, field)
        if op == "any_of":
            return sql.SQL("{} = any(%s::text[])").format(expr), [values]
        return sql.SQL("({} is null or not ({} = any(%s::text[])))").format(expr, expr), [values]

    if kind == "tags":
        ids = [_uuid(v, field) for v in _strings(value, field)]
        return _tags_exist(entity, field, ids=True, negate=op == "none_of"), [ids]

    if kind == "number":
        number = _number(value, field)
        symbol = {"eq": "=", "ne": "<>", "gt": ">", "gte": ">=", "lt": "<", "lte": "<="}[op]
        fragment = sql.SQL("{} " + symbol + " %s::numeric").format(expr)
        if op == "ne":
            fragment = sql.SQL("({} is null or {})").format(expr, fragment)
        return fragment, [number]

    if kind == "date":
        day = (
            sql.SQL("({} at time zone %s)::date").format(expr)
            if is_timestamp(field, spec)
            else sql.SQL("{}::date").format(expr)
        )
        zone = org_zone(ctx)
        zone_param = [str(zone.key)] if is_timestamp(field, spec) else []
        today = clock.today(zone)
        if op == "today":
            return sql.SQL("{} = %s").format(day), [*zone_param, today]
        if op == "overdue":
            return sql.SQL("{} < %s").format(day), [*zone_param, today]
        if op in ("last_days", "next_days"):
            days = _days(value, field)
            low, high = (
                (today - timedelta(days=days), today)
                if op == "last_days"
                else (today, today + timedelta(days=days))
            )
            return sql.SQL("{} between %s and %s").format(day), [*zone_param, low, high]
        symbol = {"is": "=", "before": "<", "after": ">"}[op]
        return sql.SQL("{} " + symbol + " %s").format(day), [*zone_param, _date(value, field)]

    if kind == "user":
        if op == "me":
            return sql.SQL("{} = %s").format(expr), [ctx.user.id]
        if op == "no_active":
            # Nobody active is responsible (#50 "Utan aktiv ansvarig"): empty, or "inactive".
            return (
                sql.SQL(
                    "({expr} is null or {expr} in (select m.user_id from memberships m"
                    " where m.organization_id = %s"
                    " and (m.status <> 'active' or m.role = 'read_only')))"
                ).format(expr=expr),
                [ctx.org.id],
            )
        if op == "inactive":
            # The owner can no longer work with the record (#30): deactivated or Läsare.
            return (
                sql.SQL(
                    "{} in (select m.user_id from memberships m where m.organization_id = %s"
                    " and (m.status <> 'active' or m.role = 'read_only'))"
                ).format(expr),
                [ctx.org.id],
            )
        return sql.SQL("{} = %s").format(expr), [_uuid(value, field)]

    if kind == "relation":
        return sql.SQL("{} = %s").format(expr), [_uuid(value, field)]

    # boolean
    return sql.SQL("{} is true" if op == "true" else "{} is not true").format(expr), []


def _imported(entity: EntityType, item: Filter) -> tuple[sql.Composable, list[Any]]:
    if entity.entity_type not in IMPORTED_ENTITIES:
        raise FilterError("field", item.field)
    if item.op != "is":
        raise FilterError("operator", item.field)
    fragment = sql.SQL(
        "exists (select 1 from import_rows ir where ir.organization_id = t.organization_id"
        " and ir.batch_id = %s and ir.result_record_id = t.id and ir.status = 'committed')"
    )
    return fragment, [_uuid(item.value, item.field)]


def _tags_exist(
    entity: EntityType, field: str, *, ids: bool = False, negate: bool = False
) -> sql.Composable:
    junction = TAG_JUNCTIONS.get(entity.entity_type)
    if junction is None:
        raise FilterError("field", field)
    table, parent = junction
    tag_condition = sql.SQL(" and l.tag_id = any(%s::uuid[])" if ids else "")
    fragment = sql.SQL(
        "exists (select 1 from {table} l where l.{parent} = t.id"
        " and l.organization_id = t.organization_id and l.deleted_at is null{tags})"
    ).format(table=sql.Identifier(table), parent=sql.Identifier(parent), tags=tag_condition)
    return sql.SQL("not {}").format(fragment) if negate else fragment
