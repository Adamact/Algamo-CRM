"""The deals kanban board (#45): a pipeline's stages as columns.

Per stage the board returns the count, the Årsvärde (the sum of `annualized_amount` in
the pipeline's currency; deals in other currencies are counted in `other_currency` and
left out of the sum) and the first cards ordered by `position`. Search and the #38 filters
apply exactly as on the list. Won and lost columns only hold deals closed in the last 90
days, and their cards are sent only with `show_closed`.

Moves go through `crm.kunder.deals.move_deal_to_stage` (#37).
"""

import base64
import json
from collections.abc import Sequence
from datetime import timedelta
from typing import Any
from uuid import UUID

from psycopg import sql

from crm.core import clock
from crm.core.errors import ApiError
from crm.kunder import deals
from crm.kunder.fractional import key_between
from crm.records.filters import Filter, build_filter
from crm.records.query import org_entity_for
from crm.tenant.context import OrgContext
from crm.tenant.tx import Connection

PAGE = 100
CLOSED_DAYS = 90
# Fractional keys longer than this are rewritten evenly for the stage (#45).
REBALANCE_LENGTH = 50

ANNUALIZED = sql.SQL(
    "case when t.amount_interval = 'monthly' then t.amount_minor * 12 else t.amount_minor end"
)


class InvalidCursor(ValueError):
    pass


def encode_cursor(position: str, row_id: UUID) -> str:
    raw = json.dumps([position, str(row_id)]).encode()
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def decode_cursor(cursor: str) -> tuple[str, UUID]:
    try:
        padded = cursor + "=" * (-len(cursor) % 4)
        position, row_id = json.loads(base64.urlsafe_b64decode(padded))
        return str(position), UUID(str(row_id))
    except (ValueError, TypeError):
        raise InvalidCursor(cursor) from None


async def _pipeline(
    conn: Connection, ctx: OrgContext, pipeline_id: UUID | None
) -> dict[str, Any] | None:
    """The named pipeline (404 if it is not this organization's), else the default one,
    else the first; None when the organization has no pipeline at all."""
    cur = await conn.execute(
        "select id, name, kind, currency, system_key from pipelines"
        " where organization_id = %(org)s"
        " and deleted_at is null and (id = %(id)s or %(id)s::uuid is null)"
        " order by is_default desc, position, id limit 1",
        {"org": ctx.org.id, "id": pipeline_id},
    )
    row = await cur.fetchone()
    if row is None and pipeline_id is not None:
        raise ApiError(404, "not_found")
    return dict(row) if row else None


async def _stages(conn: Connection, ctx: OrgContext, pipeline_id: UUID) -> list[dict]:
    cur = await conn.execute(
        "select id, key, name, category, probability, color, system_key from pipeline_stages"
        " where organization_id = %s and pipeline_id = %s and deleted_at is null"
        " order by position",
        (ctx.org.id, pipeline_id),
    )
    return [dict(row) for row in await cur.fetchall()]


async def _conditions(
    conn: Connection, ctx: OrgContext, search: str | None, filters: Sequence[Filter]
) -> tuple[list[sql.Composable], list[Any]]:
    """Search and filters as on the list (#38, with custom fields #47), over `t`."""
    entity, listable = await org_entity_for(conn, ctx, "deal")
    conditions: list[sql.Composable] = [
        sql.SQL("t.organization_id = %s"),
        sql.SQL("t.deleted_at is null"),
    ]
    params: list[Any] = [ctx.org.id]
    if search and search.strip():
        fragment, values = listable.search(search.strip()[:200])
        conditions.append(fragment)
        params += values
    for item in filters:
        fragment, values = build_filter(ctx, entity, item)
        conditions.append(fragment)
        params += values
    # Closed deals only from the last 90 days (open deals have no closed_at).
    conditions.append(sql.SQL("(t.closed_at is null or t.closed_at >= %s)"))
    params.append(clock.now() - timedelta(days=CLOSED_DAYS))
    return conditions, params


async def _cards(
    conn: Connection,
    ctx: OrgContext,
    stage_ids: list[UUID],
    conditions: list[sql.Composable],
    params: list[Any],
    after: tuple[str, UUID] | None = None,
) -> dict[UUID, tuple[list[dict], str | None]]:
    """The first PAGE cards per stage (after a cursor), and each column's next cursor."""
    if not stage_ids:
        return {}
    where = [*conditions, sql.SQL("t.stage_id = any(%s)")]
    values = [*params, stage_ids]
    if after is not None:
        where.append(sql.SQL("(t.position, t.id) > (%s, %s)"))
        values += [after[0], after[1]]
    cur = await conn.execute(
        sql.SQL(
            "select * from (select t.*, row_number() over (partition by t.stage_id"
            " order by t.position, t.id) as _n from deals t where {}) ranked"
            " where _n <= %s order by stage_id, position, id"
        ).format(sql.SQL(" and ").join(where)),
        [*values, PAGE + 1],
    )
    rows = [dict(row) for row in await cur.fetchall()]
    presented = {card["id"]: card for card in await deals.present(conn, ctx, rows)}
    latest = await latest_quotes(conn, ctx, [row["id"] for row in rows])
    for card in presented.values():
        card["latest_quote"] = latest.get(card["id"])
    out: dict[UUID, tuple[list[dict], str | None]] = {}
    for stage_id in stage_ids:
        mine = [row for row in rows if row["stage_id"] == stage_id]
        more = len(mine) > PAGE
        mine = mine[:PAGE]
        cursor = encode_cursor(mine[-1]["position"], mine[-1]["id"]) if more and mine else None
        out[stage_id] = ([presented[str(row["id"])] for row in mine], cursor)
    return out


async def latest_quotes(
    conn: Connection, ctx: OrgContext, deal_ids: Sequence[UUID]
) -> dict[str, dict[str, Any]]:
    """Each deal's latest live quote (#121): the card shows its status badge and amount."""
    if not deal_ids:
        return {}
    cur = await conn.execute(
        "select distinct on (deal_id) deal_id, id, quote_number, status, amount_minor,"
        " currency, billing_period from quotes where organization_id = %s and deal_id = any(%s)"
        " and deleted_at is null order by deal_id, created_at desc, id desc",
        (ctx.org.id, list(deal_ids)),
    )
    return {
        str(row["deal_id"]): {
            "id": str(row["id"]),
            "quote_number": row["quote_number"],
            "status": row["status"],
            "amount_minor": row["amount_minor"],
            "currency": str(row["currency"]).strip(),
            "billing_period": row["billing_period"],
        }
        for row in await cur.fetchall()
    }


async def board(
    conn: Connection,
    ctx: OrgContext,
    *,
    pipeline_id: UUID | None,
    search: str | None,
    filters: Sequence[Filter],
    show_closed: bool,
) -> dict[str, Any]:
    pipeline = await _pipeline(conn, ctx, pipeline_id)
    if pipeline is None:
        return {
            "pipeline": None,
            "show_closed": show_closed,
            "closed_days": CLOSED_DAYS,
            "columns": [],
        }
    stages = await _stages(conn, ctx, pipeline["id"])
    conditions, params = await _conditions(conn, ctx, search, filters)
    cur = await conn.execute(
        sql.SQL(
            "select t.stage_id, count(*) as n,"
            " coalesce(sum({annualized}) filter (where t.currency = %s), 0) as total,"
            " count(*) filter (where t.currency <> %s) as other_currency"
            " from deals t where {where} and t.pipeline_id = %s group by t.stage_id"
        ).format(annualized=ANNUALIZED, where=sql.SQL(" and ").join(conditions)),
        [pipeline["currency"], pipeline["currency"], *params, pipeline["id"]],
    )
    sums = {row["stage_id"]: dict(row) for row in await cur.fetchall()}
    visible = [s["id"] for s in stages if show_closed or s["category"] not in ("won", "lost")]
    cards = await _cards(conn, ctx, visible, conditions, params)
    columns = []
    for stage in stages:
        stats = sums.get(stage["id"], {})
        stage_cards, cursor = cards.get(stage["id"], ([], None))
        columns.append(
            {
                "stage": {
                    "id": str(stage["id"]),
                    "key": stage["key"],
                    "name": stage["name"],
                    "system_key": stage["system_key"],
                    "category": stage["category"],
                    "probability": stage["probability"],
                    "color": stage["color"],
                },
                "count": int(stats.get("n", 0)),
                "annualized_minor": int(stats.get("total", 0)),
                "other_currency": int(stats.get("other_currency", 0)),
                "cards": stage_cards,
                "next_cursor": cursor,
            }
        )
    return {
        "pipeline": {
            "id": str(pipeline["id"]),
            "name": pipeline["name"],
            "system_key": pipeline["system_key"],
            "kind": pipeline["kind"],
            "currency": pipeline["currency"],
        },
        "show_closed": show_closed,
        "closed_days": CLOSED_DAYS,
        "columns": columns,
    }


async def column(
    conn: Connection,
    ctx: OrgContext,
    stage_id: UUID,
    *,
    cursor: str | None,
    search: str | None,
    filters: Sequence[Filter],
) -> dict[str, Any]:
    """`Visa fler` in one column: the next cards after `cursor` (none: the first ones)."""
    cur = await conn.execute(
        "select 1 from pipeline_stages where organization_id = %s and id = %s"
        " and deleted_at is null",
        (ctx.org.id, stage_id),
    )
    if await cur.fetchone() is None:  # another organization's stage, or none
        raise ApiError(404, "not_found")
    try:
        after = decode_cursor(cursor) if cursor else None
    except InvalidCursor:
        raise ApiError(400, "invalid_cursor") from None
    conditions, params = await _conditions(conn, ctx, search, filters)
    cards, next_cursor = (await _cards(conn, ctx, [stage_id], conditions, params, after))[stage_id]
    return {"cards": cards, "next_cursor": next_cursor}


async def rebalance_stage(conn: Connection, ctx: OrgContext, stage_id: UUID) -> int:
    """Rewrite a stage's position keys evenly (same order); position has no history."""
    cur = await conn.execute(
        "select id from deals where organization_id = %s and stage_id = %s"
        " and deleted_at is null order by position, id",
        (ctx.org.id, stage_id),
    )
    ids = [row["id"] for row in await cur.fetchall()]
    key: str | None = None
    for deal_id in ids:
        key = key_between(key, None)
        await conn.execute(
            "update deals set position = %s where organization_id = %s and id = %s",
            (key, ctx.org.id, deal_id),
        )
    return len(ids)
