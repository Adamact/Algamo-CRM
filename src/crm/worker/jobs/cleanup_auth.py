"""`cleanup_auth`: delete expired rows from the global auth tables (hourly).

- `oauth_states` whose `expires_at` has passed (#7),
- `auth_login_failures` older than 24 hours (#8),
- `auth_login_locks` untouched for 24 hours (#107): the lock has ended and no longer doubles
  the next one,
- `user_sessions` that expired more than 30 days ago (#8). The app role may not delete
  sessions, so this goes through `purge_expired_sessions()` (migration 0003), which runs as
  the schema owner and never deletes a session that expired less than 30 days ago.
- The Claude connector (#391): authorization requests past their 10 minutes; through
  `crm_purge_mcp()` (migration 0088) codes and tokens that expired more than a day ago and
  registrations unused for a week; and grants with no usable refresh token left are
  revoked ('expired') in their organization, so the lists show live connections only.

Tables (and the function) that do not exist yet are skipped, so the job is safe before
#7 has landed. Idempotent: running it twice deletes nothing the second time.
"""

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta

from arq.cron import cron
from psycopg import sql
from psycopg.rows import tuple_row

from crm.core import clock
from crm.core.db import Database
from crm.worker.job import JobContext, job

logger = logging.getLogger("crm.worker.cleanup_auth")

# Tests run the table rules against their own schema.
SCHEMA_CTX_KEY = "auth_schema"

SESSION_RETENTION = timedelta(days=30)
SESSIONS_FUNCTION = "public.purge_expired_sessions(timestamptz)"


@dataclass(frozen=True)
class Rule:
    table: str
    column: str
    keep: timedelta


RULES = (
    Rule("oauth_states", "expires_at", timedelta(0)),
    Rule("auth_login_failures", "created_at", timedelta(hours=24)),
    Rule("auth_login_locks", "updated_at", timedelta(hours=24)),
    Rule("mcp_auth_requests", "expires_at", timedelta(0)),
)
MCP_FUNCTION = "public.crm_purge_mcp(timestamptz)"


async def purge_expired(db: Database, now: datetime, *, schema: str = "public") -> dict[str, int]:
    """Delete expired rows, one transaction per table. Returns deleted counts per table."""
    deleted: dict[str, int] = {}
    for rule in RULES:
        async with db.transaction() as conn, conn.cursor(row_factory=tuple_row) as cur:
            await cur.execute(
                "select to_regclass(%s) is not null",
                (sql.Identifier(schema, rule.table).as_string(conn),),
            )
            row = await cur.fetchone()
            if row is None or not row[0]:
                continue
            await cur.execute(
                sql.SQL("delete from {} where {} < %s").format(
                    sql.Identifier(schema, rule.table), sql.Identifier(rule.column)
                ),
                (now - rule.keep,),
            )
            deleted[rule.table] = cur.rowcount
    async with db.transaction() as conn, conn.cursor(row_factory=tuple_row) as cur:
        await cur.execute("select to_regprocedure(%s) is not null", (SESSIONS_FUNCTION,))
        row = await cur.fetchone()
        if row is not None and row[0]:
            await cur.execute(
                "select public.purge_expired_sessions(%s)", (now - SESSION_RETENTION,)
            )
            count = await cur.fetchone()
            deleted["user_sessions"] = int(count[0]) if count else 0
    deleted.update(await purge_mcp(db, now))
    return deleted


async def purge_mcp(db: Database, now: datetime) -> dict[str, int]:
    from crm.mcp.provider import revoke
    from crm.tenant.tx import mcp_tx

    async with db.transaction() as conn, conn.cursor(row_factory=tuple_row) as cur:
        await cur.execute("select to_regprocedure(%s) is not null", (MCP_FUNCTION,))
        row = await cur.fetchone()
        if row is None or not row[0]:
            return {}
        await cur.execute("select public.crm_purge_mcp(%s)", (now,))
        count = await cur.fetchone()
        await cur.execute("select * from public.crm_stale_mcp_grants(%s)", (now,))
        stale = await cur.fetchall()
    revoked = 0
    for org_id, grant_id in stale:
        async with mcp_tx(db, org_id, None) as conn:
            revoked += await revoke(conn, org_id, grant_id, reason="expired", actor_user_id=None)
    return {"mcp_tokens_and_clients": int(count[0]) if count else 0, "mcp_grants": revoked}


@job()
async def cleanup_auth(ctx: JobContext) -> dict[str, int]:
    deleted = await purge_expired(ctx["db"], clock.now(), schema=ctx.get(SCHEMA_CTX_KEY, "public"))
    logger.info("expired auth rows deleted", extra={"deleted": deleted})
    return deleted


functions = [cleanup_auth]
cron_jobs = [cron(cleanup_auth, name="cron:cleanup_auth", minute=17, second=0)]
