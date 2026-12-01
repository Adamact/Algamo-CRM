"""`crm secrets-reencrypt` (#108): re-encrypt every registered column with the newest key.

Rotation: prepend a new key to TOKEN_ENCRYPTION_KEYS → restart → `crm secrets-reencrypt`
→ remove the old key → restart (docs/secrets.md, Keyring).

- Runs as the runtime role crm_app, with RLS: org-scoped tables are walked organization
  by organization (`system_tx`), user-level ones user by user (`user_tx`), global ones
  in plain transactions. No BYPASSRLS needed.
- Batches of 500 rows, `FOR UPDATE SKIP LOCKED`, one transaction per batch: a token
  refresh holding its row is never blocked (that row is picked up by the next run).
- A value already encrypted with the newest key is left alone, so the command is
  idempotent and can be resumed after an interruption.
- Every value is decrypted with its binding first; one that belongs to another row or
  column, or cannot be decrypted at all, is counted as `failed` and left unchanged.
- One `security.reencrypt` audit row per run with counts per column; no values.
"""

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import Any
from uuid import UUID

from psycopg import sql

from crm.audit.service import log_platform_audit
from crm.core.db import Database
from crm.security.keyring import (
    EncryptedColumn,
    Keyring,
    KeyringError,
    encrypted_columns,
)
from crm.tenant.tx import Connection, system_tx, user_tx

logger = logging.getLogger("crm.security")

BATCH_SIZE = 500


@dataclass
class ColumnResult:
    rotated: int = 0
    current: int = 0
    failed: int = 0
    # Rows another transaction held (FOR UPDATE SKIP LOCKED); the next run takes them.
    skipped_locked: int = 0

    def as_dict(self) -> dict[str, int]:
        return {
            "rotated": self.rotated,
            "current": self.current,
            "failed": self.failed,
            "skipped_locked": self.skipped_locked,
        }


@dataclass
class ReencryptResult:
    dry_run: bool
    columns: dict[str, ColumnResult] = field(default_factory=dict)

    def as_metadata(self) -> dict[str, Any]:
        return {
            "dry_run": self.dry_run,
            "columns": {name: result.as_dict() for name, result in self.columns.items()},
        }


async def _scopes(db: Database, spec: EncryptedColumn) -> list[tuple[str, UUID | None]]:
    """The contexts in which crm_app can see the column's rows."""
    if spec.scope == "global":
        return [("global", None)]
    # The organization list comes through a definer function (names and ids only) and
    # users are a global table: no organization context is needed to list the scopes.
    async with db.transaction() as conn:
        if spec.scope == "org":
            cur = await conn.execute("select id from crm_admin_list_organizations()")
        else:
            cur = await conn.execute("select id from users order by id")
        return [(spec.scope, row["id"]) for row in await cur.fetchall()]


@asynccontextmanager
async def _tx(db: Database, scope: str, scope_id: UUID | None) -> AsyncIterator[Connection]:
    if scope == "org" and scope_id is not None:
        async with system_tx(db, scope_id) as conn:
            yield conn
    elif scope == "user" and scope_id is not None:
        async with user_tx(db, scope_id) as conn:
            yield conn
    else:
        async with db.transaction() as conn:
            yield conn


async def _column(
    db: Database, keyring: Keyring, spec: EncryptedColumn, *, dry_run: bool
) -> ColumnResult:
    result = ColumnResult()
    table, ident, column = (
        sql.Identifier(spec.table),
        sql.Identifier(spec.id_column),
        sql.Identifier(spec.column),
    )
    scope_filter = {
        "org": sql.SQL("and organization_id = %(scope)s"),
        "user": sql.SQL("and user_id = %(scope)s"),
        "global": sql.SQL(""),
    }[spec.scope]
    select = sql.SQL(
        "select {ident} as id, {column} as value from {table}"
        " where {column} is not null and {ident} > %(after)s {scope_filter}"
        " order by {ident} limit %(limit)s for update skip locked"
    ).format(ident=ident, column=column, table=table, scope_filter=scope_filter)
    update = sql.SQL("update {table} set {column} = %s where {ident} = %s").format(
        table=table, column=column, ident=ident
    )
    count = sql.SQL(
        "select count(*) as n from {table} where {column} is not null {scope_filter}"
    ).format(table=table, column=column, scope_filter=scope_filter)

    for scope, scope_id in await _scopes(db, spec):
        after: Any = "00000000-0000-0000-0000-000000000000"
        seen = 0
        while True:
            async with _tx(db, scope, scope_id) as conn:
                cur = await conn.execute(
                    select, {"after": after, "limit": BATCH_SIZE, "scope": scope_id}
                )
                rows = await cur.fetchall()
                for row in rows:
                    bind = spec.bind(row["id"])
                    try:
                        keyring.decrypt(row["value"], bind)
                    except KeyringError:
                        result.failed += 1
                        continue
                    if keyring.is_current(row["value"]):
                        result.current += 1
                        continue
                    result.rotated += 1
                    if not dry_run:
                        await conn.execute(update, (keyring.rotate(row["value"]), row["id"]))
                if len(rows) < BATCH_SIZE:
                    cur = await conn.execute(count, {"scope": scope_id})
                    total = (await cur.fetchone() or {"n": 0})["n"]
            seen += len(rows)
            if len(rows) < BATCH_SIZE:
                result.skipped_locked += max(total - seen, 0)
                break
            after = rows[-1]["id"]
    return result


async def reencrypt_all(
    db: Database, keyring: Keyring, *, dry_run: bool = False
) -> ReencryptResult:
    result = ReencryptResult(dry_run=dry_run)
    for spec in encrypted_columns():
        name = f"{spec.table}.{spec.column}"
        result.columns[name] = await _column(db, keyring, spec, dry_run=dry_run)
        logger.info(
            "secrets-reencrypt column done",
            extra={"column": name, **result.columns[name].as_dict()},
        )
    if not dry_run:
        async with db.transaction() as conn:
            await log_platform_audit(
                conn, "security.reencrypt", actor_user_id=None, metadata=result.as_metadata()
            )
    return result


async def history_exclusion_problems(conn: Connection) -> list[str]:
    """Registered encrypted columns that the table's history trigger does not exclude
    (secrets must never reach record_events). Tables without history are fine."""
    problems = []
    for spec in encrypted_columns():
        cur = await conn.execute(
            """
            select (string_to_array(encode(t.tgargs, 'escape'), '\\000'))[2] as excluded
            from pg_trigger t
            where t.tgrelid = to_regclass(%s) and t.tgname = 'crm_track_changes'
            """,
            (spec.table,),
        )
        row = await cur.fetchone()
        if row is None:
            continue
        excluded = set((row["excluded"] or "{}").strip("{}").split(",")) - {""}
        if spec.column not in excluded:
            problems.append(f"{spec.table}.{spec.column}")
    return problems
