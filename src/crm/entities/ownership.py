"""Record ownership (Ansvarig, #30): how many records a member is responsible for.

Sums over the registry's entities with `ownable` set (the owner column), skipping
soft-deleted rows. 0 until the Kunder epic registers ownable entities.
"""

from uuid import UUID

from psycopg import sql

from crm.entities.registry import REGISTRY
from crm.tenant.context import OrgContext
from crm.tenant.tx import Connection


async def count_owned_records(conn: Connection, ctx: OrgContext, user_id: UUID) -> int:
    total = 0
    for entity in REGISTRY:
        if not entity.ownable:
            continue
        query = sql.SQL(
            "select count(*) as n from {} where organization_id = %s and {} = %s"
        ).format(sql.Identifier(entity.table), sql.Identifier(entity.ownable))
        if entity.soft_deletable:
            query += sql.SQL(" and deleted_at is null")
        cur = await conn.execute(query, (ctx.org.id, user_id))
        row = await cur.fetchone()
        total += int(row["n"]) if row else 0
    return total
