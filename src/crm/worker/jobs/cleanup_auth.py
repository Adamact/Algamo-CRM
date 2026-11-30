"""`cleanup_auth`: delete expired rows from the global auth tables (hourly).

- `oauth_states` whose `expires_at` has passed (#7),
- `auth_login_failures` older than 24 hours (#8),
- `user_sessions` that expired more than 30 days ago (#8).

Tables that do not exist yet are skipped, so the job is safe before #7/#8 have landed.
Idempotent: running it twice deletes nothing the second time.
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

# Tests run the job against their own schema.
SCHEMA_CTX_KEY = "auth_schema"


@dataclass(frozen=True)
class Rule:
    table: str
    column: str
    keep: timedelta


RULES = (
    Rule("oauth_states", "expires_at", timedelta(0)),
    Rule("auth_login_failures", "created_at", timedelta(hours=24)),
    Rule("user_sessions", "expires_at", timedelta(days=30)),
)


async def purge_expired(db: Database, now: datetime, *, schema: str = "public") -> dict[str, int]:
    """Delete expired rows per RULES, one transaction per table. Returns deleted counts."""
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
    return deleted


@job()
async def cleanup_auth(ctx: JobContext) -> dict[str, int]:
    deleted = await purge_expired(
        ctx["db"], clock.now(), schema=ctx.get(SCHEMA_CTX_KEY, "public")
    )
    logger.info("expired auth rows deleted", extra={"deleted": deleted})
    return deleted


functions = [cleanup_auth]
cron_jobs = [cron(cleanup_auth, name="cron:cleanup_auth", minute=17, second=0)]
