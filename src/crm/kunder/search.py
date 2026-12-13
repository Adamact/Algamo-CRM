"""Global record search for the ⌘K menu (#51): companies, contacts and deals.

    groups = await search(conn, ctx, "malmo")       # {"company": [...], "person": [...], ...}
    records = await resolve(conn, ctx, [id, ...])  # Senast besökta: ids of any type

Matching is accent- and case-insensitive (`malmo` finds Malmö):
- Företag on name, domain, Ort and org.nr (typed with or without its dash);
- Kontaktpersoner on name, phone digits (`070-123` also finds `+46 70 123 …`) and any
  email address;
- Affärer on name and the company's name.

It runs on each row's precomputed `search_vector` (migration 0034: the folded parts,
separated by chr(31), name first): under row-level security a LIKE cannot use an index,
so the per-row work must be cheap (#51: p95 under 150 ms with 5 000 companies, 15 000
contacts and 3 000 deals). Ranking: exact name, then name prefix, then trigram
similarity, then the most recently updated; at most five per type. Every query filters
on the organization explicitly on top of RLS and skips soft-deleted rows. Subtitles are
returned as parts (Ort, Status, Företag, Roll, Steg, Värde); the frontend formats them
(R5).
"""

import re
from collections.abc import Sequence
from typing import Any
from uuid import UUID

from psycopg import sql

from crm.tenant.context import OrgContext
from crm.tenant.tx import Connection

PER_GROUP = 5
MAX_QUERY = 200
MAX_RESOLVE = 20

_TABLE = {"company": "companies", "person": "people", "deal": "deals"}

# Per type: the columns the menu shows, over the row `t` (read for the hits only).
_SELECT = {
    "company": sql.SQL(
        "t.id, t.name, t.city, t.status,"
        " (select fo.label from field_options fo where fo.organization_id = t.organization_id"
        "  and fo.object_type = 'company' and fo.field_key = 'status' and fo.value = t.status"
        "  and fo.deleted_at is null limit 1) as status_label,"
        " (select fo.system_key from field_options fo where fo.organization_id = t.organization_id"
        "  and fo.object_type = 'company' and fo.field_key = 'status' and fo.value = t.status"
        "  and fo.deleted_at is null limit 1) as status_system_key"
    ),
    "person": sql.SQL(
        "t.id, trim(coalesce(t.first_name, '') || ' ' || coalesce(t.last_name, '')) as name,"
        " t.job_title,"
        " (select c.name from companies c where c.id = t.company_id"
        "  and c.organization_id = t.organization_id and c.deleted_at is null) as company_name"
    ),
    "deal": sql.SQL(
        "t.id, t.name, t.amount_minor, t.currency, t.amount_interval,"
        " (select s.name from pipeline_stages s where s.id = t.stage_id"
        "  and s.organization_id = t.organization_id) as stage_name,"
        " (select s.system_key from pipeline_stages s where s.id = t.stage_id"
        "  and s.organization_id = t.organization_id) as stage_system_key"
    ),
}

# The folded name: the first part of search_vector.
_NAME = sql.SQL("split_part(t.search_vector, chr(31), 1)")
_FOLD = sql.SQL("f_unaccent(lower(%s))")
_CONTAINS = sql.SQL("t.search_vector like '%%' || f_unaccent(lower(%s)) || '%%' escape '\\'")
_DIGITS = sql.SQL("t.search_vector like '%%' || %s || '%%'")


def _escape(text: str) -> str:
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _digits(text: str) -> str:
    return re.sub(r"\D", "", text)


def _match(entity_type: str, q: str, org_id: UUID) -> tuple[sql.Composable, list[Any]]:
    """The type's match condition over the row `t`, and its parameters."""
    text = _escape(q)
    digits = _digits(q)
    parts: list[sql.Composable] = [_CONTAINS]
    params: list[Any] = [text]
    if entity_type == "company" and len(digits) >= 4:
        # Org.nr with or without its dash; a 12-digit one may carry the "16" prefix.
        parts.append(_DIGITS)
        params.append(digits.removeprefix("16") if len(digits) == 12 else digits)
    elif entity_type == "person":
        if len(digits) >= 3:
            # A leading 0 is the national prefix: "070 123" also finds +46 70 123 ….
            for variant in [digits] + (["46" + digits[1:]] if digits.startswith("0") else []):
                parts.append(_DIGITS)
                params.append(variant)
        parts.append(
            sql.SQL(
                "t.id in (select e.person_id from person_emails e"
                " where e.organization_id = %s and e.deleted_at is null"
                " and e.email like '%%' || lower(%s) || '%%' escape '\\')"
            )
        )
        params += [org_id, text]
    elif entity_type == "deal":
        parts.append(
            sql.SQL(
                "t.company_id in (select c.id from companies c"
                " where c.organization_id = %s and c.deleted_at is null"
                " and split_part(c.search_vector, chr(31), 1)"
                " like '%%' || f_unaccent(lower(%s)) || '%%' escape '\\')"
            )
        )
        params += [org_id, text]
    return sql.SQL("({})").format(sql.SQL(" or ").join(parts)), params


def _item(entity_type: str, row: dict[str, Any]) -> dict[str, Any]:
    item: dict[str, Any] = {"entity_type": entity_type, "id": str(row["id"]), "name": row["name"]}
    if entity_type == "company":
        item |= {
            "city": row["city"],
            "status": row["status_label"] or row["status"],
            # A system-defined value, named in the reader's language (#134).
            "status_system_key": row["status_system_key"],
        }
    elif entity_type == "person":
        item |= {"company": row["company_name"], "job_title": row["job_title"]}
    else:
        item |= {
            "stage": row["stage_name"],
            "stage_system_key": row["stage_system_key"],
            "amount_minor": row["amount_minor"],
            "currency": row["currency"],
            "amount_interval": row["amount_interval"],
        }
    return item


async def _search_type(
    conn: Connection, ctx: OrgContext, entity_type: str, q: str
) -> list[dict[str, Any]]:
    table = sql.Identifier(_TABLE[entity_type])
    match, match_params = _match(entity_type, q, ctx.org.id)
    # Rank and limit the matches first; the subtitle columns are read for the hits only.
    statement = sql.SQL(
        "with hit as ("
        " select t.id, row_number() over (order by"
        "   case when {name} = {fold} then 0"
        "        when {name} like {fold} || '%%' escape '\\' then 1 else 2 end,"
        "   similarity({name}, {fold}) desc, t.updated_at desc, t.id) as rank"
        " from {table} t"
        " where t.organization_id = %s and t.deleted_at is null and {match}"
        " order by rank limit %s)"
        " select {columns} from hit join {table} t on t.id = hit.id"
        " where t.organization_id = %s order by hit.rank"
    ).format(
        name=_NAME,
        fold=_FOLD,
        table=table,
        match=match,
        columns=_SELECT[entity_type],
    )
    params = [q, _escape(q), q, ctx.org.id, *match_params, PER_GROUP, ctx.org.id]
    cur = await conn.execute(statement, params)
    return [_item(entity_type, dict(row)) for row in await cur.fetchall()]


async def search(conn: Connection, ctx: OrgContext, q: str) -> dict[str, list[dict[str, Any]]]:
    """At most PER_GROUP matches per type; an empty query finds nothing."""
    q = q.strip()[:MAX_QUERY]
    if not q:
        return {entity_type: [] for entity_type in _TABLE}
    return {entity_type: await _search_type(conn, ctx, entity_type, q) for entity_type in _TABLE}


async def resolve(conn: Connection, ctx: OrgContext, ids: Sequence[UUID]) -> list[dict[str, Any]]:
    """The live records of this organization among `ids`, in the order asked; ids of other
    organizations, deleted records and unknown ids are simply left out."""
    wanted = list(dict.fromkeys(ids))[:MAX_RESOLVE]
    if not wanted:
        return []
    found: dict[str, dict[str, Any]] = {}
    for entity_type, table in _TABLE.items():
        cur = await conn.execute(
            sql.SQL(
                "select {columns} from {table} t"
                " where t.organization_id = %s and t.deleted_at is null and t.id = any(%s)"
            ).format(columns=_SELECT[entity_type], table=sql.Identifier(table)),
            (ctx.org.id, wanted),
        )
        for row in await cur.fetchall():
            found[str(row["id"])] = _item(entity_type, dict(row))
    return [found[str(i)] for i in wanted if str(i) in found]
