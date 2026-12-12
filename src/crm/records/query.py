"""The record list query (#38): search, typed filters, multi-key sort and keyset paging.

    page = await list_records(conn, ctx, "company", search="orebro",
                              filters=[Filter(field="status", op="any_of", value=["lead"])],
                              sort="name:asc", cursor=None, limit=50)

Only registry fields marked `sortable` / `filterable` are accepted; column SQL comes from
the registry (`sql_expr`, over the row alias `t`), values are bound, and the query filters
`organization_id` explicitly on top of RLS. Sorting: nulls last, text in Swedish order
(`sv-SE-x-icu`), a relation by the related record's name, `id` as the final tiebreaker.
The cursor holds the last row's sort values, so pages have no duplicates or gaps.
"""

import base64
import binascii
import json
import re
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, replace
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any
from uuid import UUID

from psycopg import sql

from crm.core.errors import ApiError
from crm.entities.registry import REGISTRY, DeferredSQL, EntityType, FieldSpec, RegistryError
from crm.kunder import companies, deals, obligations, people
from crm.records.filters import Filter, build_filter, column_expr, filter_kind, is_timestamp
from crm.tenant.context import OrgContext
from crm.tenant.tx import Connection

MAX_SORTS = 3
MAX_LIMIT = 200

Presenter = Callable[[Connection, OrgContext, Sequence[Any]], Awaitable[list[dict[str, Any]]]]


@dataclass(frozen=True)
class Listable:
    present: Presenter
    default_sort: str
    search: Callable[[str], tuple[sql.Composable, list[Any]]]


def _digits(text: str) -> str:
    return re.sub(r"\D", "", text)


def _like(expr: str) -> sql.Composable:
    return sql.SQL(expr + " like '%%' || f_unaccent(lower(%s)) || '%%' escape '\\'")


def _escape(text: str) -> str:
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _search_companies(q: str) -> tuple[sql.Composable, list[Any]]:
    parts = [_like("f_unaccent(lower(t.name))"), _like("f_unaccent(lower(coalesce(t.domain, '')))")]
    params: list[Any] = [_escape(q), _escape(q)]
    digits = _digits(q)
    if len(digits) >= 4:
        # Org.nr with or without its dash, also as a prefix.
        parts.append(sql.SQL("t.org_number like %s"))
        params.append(digits.removeprefix("16") if len(digits) == 12 else digits + "%")
    return sql.SQL("({})").format(sql.SQL(" or ").join(parts)), params


def _search_people(q: str) -> tuple[sql.Composable, list[Any]]:
    parts = [
        _like("f_unaccent(lower(coalesce(t.first_name, '') || ' ' || coalesce(t.last_name, '')))"),
        sql.SQL(
            "exists (select 1 from person_emails e where e.person_id = t.id"
            " and e.organization_id = t.organization_id and e.deleted_at is null"
            " and e.email like '%%' || lower(%s) || '%%' escape '\\')"
        ),
    ]
    params: list[Any] = [_escape(q), _escape(q)]
    digits = _digits(q)
    if len(digits) >= 3:
        # A leading 0 is the national prefix: "070 123" also finds +46 70 123 ….
        variants = [digits] + (["46" + digits[1:]] if digits.startswith("0") else [])
        for variant in variants:
            parts.append(
                sql.SQL(
                    "(regexp_replace(coalesce(t.phone, ''), '\\D', '', 'g') like '%%' || %s || '%%'"
                    " or regexp_replace(coalesce(t.mobile_phone, ''), '\\D', '', 'g')"
                    " like '%%' || %s || '%%')"
                )
            )
            params += [variant, variant]
    return sql.SQL("({})").format(sql.SQL(" or ").join(parts)), params


def _search_deals(q: str) -> tuple[sql.Composable, list[Any]]:
    parts = [
        _like("f_unaccent(lower(t.name))"),
        sql.SQL(
            "exists (select 1 from companies c where c.id = t.company_id"
            " and c.organization_id = t.organization_id"
            " and f_unaccent(lower(c.name)) like '%%' || f_unaccent(lower(%s)) || '%%' escape '\\')"
        ),
    ]
    return sql.SQL("({})").format(sql.SQL(" or ").join(parts)), [_escape(q), _escape(q)]


LISTABLE: dict[str, Listable] = {
    "company": Listable(companies.present, "name:asc", _search_companies),
    "person": Listable(people.present, "last_name:asc,first_name:asc", _search_people),
    "deal": Listable(deals.present, "name:asc", _search_deals),
    # Motprestationer (#50).
    "sponsor_obligation": Listable(obligations.present, "due_date:asc", obligations.search),
}


@dataclass(frozen=True)
class SortKey:
    field: str
    descending: bool
    expr: sql.Composable
    cast: str  # the SQL type of the cursor value


@dataclass(frozen=True)
class Page:
    rows: list[dict[str, Any]]
    next_cursor: str | None
    total_count: int


def entity_for(entity_type: str) -> tuple[EntityType, Listable]:
    try:
        entity = REGISTRY.get(entity_type)
    except RegistryError:
        raise ApiError(404, "not_found") from None
    listable = LISTABLE.get(entity_type)
    if listable is None:
        raise ApiError(404, "not_found")
    return entity, listable


async def org_entity_for(
    conn: Connection, ctx: OrgContext, entity_type: str
) -> tuple[EntityType, Listable]:
    """`entity_for` with this organization's custom fields (#47)."""
    from crm.kunder.custom_fields import org_entity

    _, listable = entity_for(entity_type)
    return await org_entity(conn, ctx, entity_type), listable


async def prepare_fields(
    conn: Connection, ctx: OrgContext, entity: EntityType, names: Sequence[str]
) -> EntityType:
    """The entity with the `DeferredSQL` of the named fields resolved for this request
    (#139). Only the fields a query filters or sorts on are resolved."""
    deferred = {
        name: spec
        for name in set(names)
        if (spec := entity.fields.get(name)) is not None and isinstance(spec.sql_expr, DeferredSQL)
    }
    if not deferred:
        return entity
    fields = dict(entity.fields)
    for name, spec in deferred.items():
        assert isinstance(spec.sql_expr, DeferredSQL)  # noqa: S101 - narrowed above
        fields[name] = replace(spec, sql_expr=await spec.sql_expr.resolve(conn, ctx))
    return replace(entity, fields=fields)


def _referenced(filters: Sequence[Filter], sort: str | None = None) -> list[str]:
    """The field names a list's filters and sort use."""
    names = [item.field for item in filters]
    for part in (sort or "").split(","):
        names.append(part.split(":", 1)[0].strip())
    return names


def _sort_expr(entity: EntityType, name: str, spec: FieldSpec) -> tuple[sql.Composable, str]:
    kind = filter_kind(spec)
    base = column_expr(entity, name, spec)
    if spec.relation_to == "pipeline_stage":
        # Stages sort in pipeline order, not by name.
        return (
            sql.SQL("(select s.position from pipeline_stages s where s.id = {})::numeric").format(
                base
            ),
            "numeric",
        )
    if spec.org_options is not None:
        # The organization's option order (Lead, Prospekt, Kund, …), not the value.
        return (
            sql.SQL(
                "(select fo.position from field_options fo"
                " where fo.organization_id = t.organization_id and fo.object_type = {}"
                " and fo.field_key = {} and fo.value = {} and fo.deleted_at is null"
                " limit 1)::numeric"
            ).format(
                sql.Literal(spec.org_options.object_type),
                sql.Literal(spec.org_options.field_key),
                base,
            ),
            "numeric",
        )
    if kind == "user":
        return (
            sql.SQL(
                '(select u.display_name::text from users u where u.id = {}) collate "sv-SE-x-icu"'
            ).format(base),
            "text",
        )
    if kind == "relation" and spec.relation_to and spec.sql_expr is None:
        target = REGISTRY.get(spec.relation_to)
        # The related record's name, e.g. the company of a contact.
        expr: sql.Composable = sql.SQL(
            "(select ({display})::text from {table} where {table}.id = t.{column})"
        ).format(
            display=sql.SQL(target.display_sql),  # type: ignore[arg-type]
            table=sql.Identifier(target.table),
            column=sql.Identifier(name),
        )
        return sql.SQL('{} collate "sv-SE-x-icu"').format(expr), "text"
    if kind in ("text", "select", "tags", "relation"):
        return sql.SQL('({})::text collate "sv-SE-x-icu"').format(base), "text"
    if kind == "number":
        return sql.SQL("({})::numeric").format(base), "numeric"
    if kind == "date":
        return base, "timestamptz" if is_timestamp(name, spec) else "date"
    if kind == "boolean":
        return base, "boolean"
    raise ApiError(400, "invalid_sort", details={"field": name})


def parse_sort(entity: EntityType, sort: str) -> list[SortKey]:
    keys: list[SortKey] = []
    for part in [p for p in sort.split(",") if p.strip()]:
        field, _, direction = part.strip().partition(":")
        spec = entity.fields.get(field)
        if spec is None or not spec.sortable or direction not in ("", "asc", "desc"):
            raise ApiError(400, "invalid_sort", details={"field": field})
        expr, cast = _sort_expr(entity, field, spec)
        keys.append(SortKey(field, direction == "desc", expr, cast))
    if len(keys) > MAX_SORTS or len({k.field for k in keys}) != len(keys):
        raise ApiError(400, "invalid_sort", details={"field": None})
    return keys


def _json_value(value: Any) -> Any:
    if isinstance(value, datetime | date):
        return value.isoformat()
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, UUID):
        return str(value)
    return value


def encode_cursor(values: list[Any], row_id: UUID) -> str:
    raw = json.dumps({"v": [_json_value(v) for v in values], "id": str(row_id)})
    return base64.urlsafe_b64encode(raw.encode()).rstrip(b"=").decode()


def decode_cursor(cursor: str, keys: list[SortKey]) -> tuple[list[Any], UUID]:
    try:
        raw = json.loads(base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4)))
        values, row_id = raw["v"], UUID(raw["id"])
    except (binascii.Error, ValueError, KeyError, TypeError, AttributeError):
        raise ApiError(400, "invalid_cursor") from None
    if not isinstance(values, list) or len(values) != len(keys):
        raise ApiError(400, "invalid_cursor")
    if not all(_cursor_value_ok(value, key.cast) for value, key in zip(values, keys, strict=True)):
        raise ApiError(400, "invalid_cursor")
    return values, row_id


def _cursor_value_ok(value: Any, cast: str) -> bool:
    """Whether a decoded cursor value can be bound as `%s::<cast>`. The cursor comes from
    the client, so a value of the wrong type must be refused here, not fail in the query."""
    if value is None:
        return True
    if cast == "boolean":
        return isinstance(value, bool)
    if isinstance(value, bool):
        return False
    if cast == "numeric":
        if not isinstance(value, str | int | float):
            return False
        try:
            number = Decimal(str(value))
        except InvalidOperation:
            return False
        # Finite and within what a numeric column can hold.
        return number.is_finite() and -50 < number.adjusted() < 50
    if not isinstance(value, str) or chr(0) in value:
        return False
    try:
        if cast == "date":
            date.fromisoformat(value)
        elif cast == "timestamptz":
            datetime.fromisoformat(value)
    except ValueError:
        return False
    return True


def _after(
    keys: list[SortKey], values: list[Any], row_id: UUID
) -> tuple[sql.Composable, list[Any]]:
    """Rows strictly after the cursor in (keys..., id) order, nulls last."""
    alternatives: list[sql.Composable] = []
    params: list[Any] = []
    equal: list[sql.Composable] = []
    equal_params: list[Any] = []
    for key, value in zip(keys, values, strict=True):
        cast = sql.SQL(key.cast)
        if value is None:
            # Nulls come last: after a null only other nulls (decided by later keys).
            equal.append(sql.SQL("{} is null").format(key.expr))
            continue
        later = sql.SQL("{} {} %s::{}").format(
            key.expr, sql.SQL("<" if key.descending else ">"), cast
        )
        later = sql.SQL("({} or {} is null)").format(later, key.expr)
        alternatives.append(sql.SQL(" and ").join([*equal, later]) if equal else later)
        params += [*equal_params, value]
        equal.append(sql.SQL("{} = %s::{}").format(key.expr, cast))
        equal_params.append(value)
    last = sql.SQL("t.id > %s")
    alternatives.append(sql.SQL(" and ").join([*equal, last]) if equal else last)
    params += [*equal_params, row_id]
    return sql.SQL("({})").format(
        sql.SQL(" or ").join(sql.SQL("({})").format(a) for a in alternatives)
    ), params


def _where(
    ctx: OrgContext,
    entity: EntityType,
    listable: Listable,
    search: str | None,
    filters: Sequence[Filter],
    ids: Sequence[UUID] | None = None,
) -> tuple[sql.Composable, list[Any]]:
    """The list's WHERE over the row alias `t`: organization, live rows, search, filters
    and, for "Exportera markerade" (#64), the selected ids."""
    conditions: list[sql.Composable] = [sql.SQL("t.organization_id = %s")]
    params: list[Any] = [ctx.org.id]
    if entity.soft_deletable:
        conditions.append(sql.SQL("t.deleted_at is null"))
    if ids is not None:
        conditions.append(sql.SQL("t.id = any(%s)"))
        params.append(list(ids))
    if search and search.strip():
        fragment, values = listable.search(search.strip()[:200])
        conditions.append(fragment)
        params += values
    for item in filters:
        fragment, values = build_filter(ctx, entity, item)
        conditions.append(fragment)
        params += values
    return sql.SQL(" and ").join(conditions), params


async def matching_ids(
    conn: Connection,
    ctx: OrgContext,
    entity_type: str,
    *,
    search: str | None,
    filters: Sequence[Filter],
    limit: int,
) -> list[UUID]:
    """The ids of every live row the list would show (bulk "Markera alla som matchar",
    #44), in id order, at most `limit` + 1 so the caller can tell it went over."""
    entity, listable = await org_entity_for(conn, ctx, entity_type)
    entity = await prepare_fields(conn, ctx, entity, _referenced(filters))
    where, params = _where(ctx, entity, listable, search, filters)
    cur = await conn.execute(
        sql.SQL("select t.id from {} t where {} order by t.id limit %s").format(
            sql.Identifier(entity.table), where
        ),
        [*params, limit + 1],
    )
    return [row["id"] for row in await cur.fetchall()]


async def list_records(
    conn: Connection,
    ctx: OrgContext,
    entity_type: str,
    *,
    search: str | None,
    filters: Sequence[Filter],
    sort: str | None,
    cursor: str | None,
    limit: int,
    ids: Sequence[UUID] | None = None,
) -> Page:
    entity, listable = await org_entity_for(conn, ctx, entity_type)
    entity = await prepare_fields(
        conn, ctx, entity, _referenced(filters, sort or listable.default_sort)
    )
    keys = parse_sort(entity, sort or listable.default_sort)
    where, params = _where(ctx, entity, listable, search, filters, ids)
    table = sql.Identifier(entity.table)

    cur = await conn.execute(
        sql.SQL("select count(*) as n from {} t where {}").format(table, where), params
    )
    total = await cur.fetchone()

    page_conditions, page_params = [where], list(params)
    if cursor:
        values, row_id = decode_cursor(cursor, keys)
        fragment, values_params = _after(keys, values, row_id)
        page_conditions.append(fragment)
        page_params += values_params
    order = sql.SQL(", ").join(
        [
            sql.SQL("{} {} nulls last").format(k.expr, sql.SQL("desc" if k.descending else "asc"))
            for k in keys
        ]
        + [sql.SQL("t.id")]
    )
    selected = sql.SQL(", ").join(
        sql.SQL("{} as {}").format(k.expr, sql.Identifier(f"_k{i}")) for i, k in enumerate(keys)
    )
    limit = max(1, min(limit, MAX_LIMIT))
    cur = await conn.execute(
        sql.SQL("select t.*, {} from {} t where {} order by {} limit %s").format(
            selected, table, sql.SQL(" and ").join(page_conditions), order
        ),
        [*page_params, limit + 1],
    )
    rows = await cur.fetchall()
    more = len(rows) > limit
    rows = rows[:limit]
    next_cursor = (
        encode_cursor([rows[-1][f"_k{i}"] for i in range(len(keys))], rows[-1]["id"])
        if more and rows
        else None
    )
    return Page(
        rows=await listable.present(conn, ctx, rows),
        next_cursor=next_cursor,
        total_count=int(total["n"]) if total else 0,
    )
