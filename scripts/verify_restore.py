#!/usr/bin/env python3
"""Verify a restored database against production, one organization at a time (#110).

    python scripts/verify_restore.py \\
        --restored "dbname=crm_drill_20261201 host=/var/run/postgresql" \\
        --production "dbname=crm host=/var/run/postgresql" \\
        --role crm_readonly --restore-point 2026-12-01T01:30:00Z \\
        --org <organization id> [--org <organization id> ...]

`deploy/backup/crm-restore.sh --verify` runs it after a restore drill. It reads as a role
that row-level security applies to (`crm_readonly`, #106), with `app.org_id` set to one
organization at a time, so it also proves that every organization's rows are reachable
through the policies. Passwords come from the environment or `~/.pgpass`, never from the
command line.

Checks (exit code 1 when one fails):

- the restored schema is at the code's latest migration;
- per organization and table: the restore holds at least the rows production had at the
  restore point (`created_at`, or `occurred_at` in the logs, `<= --restore-point`). More
  rows than that is a note, not a failure: rows are hard-deleted in production by a GDPR
  erasure or a retention job. Derived tables without such a column are only reported;
- per organization: SHA-256 checksums of random rows (10 by default) equal production's.
  A row production changed after the restore point is skipped. The hashes are computed
  inside each database and only hashes are compared: no value leaves a database, and
  nothing but table names, counts and times is printed;
- the latest audit-log time per organization is printed for both databases.

Without `--production` only the restored database is inspected (counts and migration
version), for a restore onto a new server.
"""

import argparse
import random
import sys
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import UUID

import psycopg
from psycopg import sql
from psycopg.rows import dict_row

DEFAULT_SAMPLE = 10
ROLE_RE = r"^[a-z_][a-z0-9_]*$"

Connection = psycopg.Connection[dict[str, Any]]


@dataclass(frozen=True)
class Table:
    name: str
    has_id: bool
    # The column that says when a row was written (`created_at`, or `occurred_at` in the
    # append-only logs); None for derived tables, whose counts are only reported.
    created_column: str | None
    has_updated_at: bool


@dataclass
class Report:
    lines: list[str] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.problems

    def render(self) -> str:
        out = list(self.lines)
        out += [f"NOTE: {note}" for note in self.notes]
        out += [f"PROBLEM: {problem}" for problem in self.problems]
        out.append(
            "verify-restore: OK" if self.ok else f"verify-restore: {len(self.problems)} problem(s)"
        )
        return "\n".join(out)


def connect(conninfo: str, role: str | None = None) -> Connection:
    """A read-only connection; with `role`, the session switches to it (a superuser
    connection then reads through row-level security like that role)."""
    conn = psycopg.connect(conninfo, row_factory=dict_row, autocommit=False)
    conn.execute("set default_transaction_read_only = on")
    # Timestamps render the same in both databases, so equal rows hash equally.
    conn.execute("set time zone 'UTC'")
    if role is not None:
        conn.execute(sql.SQL("set role {}").format(sql.Identifier(role)))
    conn.commit()
    return conn


@contextmanager
def org_scope(conn: Connection, org_id: UUID) -> Iterator[Connection]:
    """A transaction in which row-level security shows exactly one organization."""
    with conn.transaction():
        conn.execute("select set_config('app.org_id', %s, true)", (str(org_id),))
        yield conn


def org_tables(conn: Connection) -> list[Table]:
    """Every table with an `organization_id` column, with the columns the checks use."""
    with conn.transaction():
        rows = conn.execute(
            """
            select c.table_name,
                   bool_or(c.column_name = 'id') as has_id,
                   bool_or(c.column_name = 'created_at') as has_created_at,
                   bool_or(c.column_name = 'occurred_at') as has_occurred_at,
                   bool_or(c.column_name = 'updated_at') as has_updated_at
            from information_schema.columns c
            join information_schema.tables t
              on t.table_schema = c.table_schema and t.table_name = c.table_name
            where c.table_schema = 'public' and t.table_type = 'BASE TABLE'
            group by c.table_name
            having bool_or(c.column_name = 'organization_id')
            order by c.table_name
            """
        ).fetchall()
    return [
        Table(
            r["table_name"],
            r["has_id"],
            "created_at"
            if r["has_created_at"]
            else "occurred_at"
            if r["has_occurred_at"]
            else None,
            r["has_updated_at"],
        )
        for r in rows
    ]


def count_rows(conn: Connection, table: Table, created_until: datetime | None = None) -> int:
    query = sql.SQL("select count(*) as n from {}").format(sql.Identifier(table.name))
    params: tuple[Any, ...] = ()
    if created_until is not None and table.created_column is not None:
        query += sql.SQL(" where {} <= %s").format(sql.Identifier(table.created_column))
        params = (created_until,)
    row = conn.execute(query, params).fetchone()
    return int(row["n"]) if row else 0


def latest_audit(conn: Connection) -> datetime | None:
    row = conn.execute("select max(occurred_at) as latest from audit_log").fetchone()
    return row["latest"] if row else None


def random_ids(conn: Connection, table: Table, limit: int) -> list[str]:
    query = sql.SQL("select id::text as id from {} order by random() limit %s").format(
        sql.Identifier(table.name)
    )
    return [row["id"] for row in conn.execute(query, (limit,)).fetchall()]


def row_hashes(conn: Connection, table: Table, ids: Sequence[str]) -> dict[str, dict[str, Any]]:
    """`{id: {"hash": ..., "updated_at": ...}}`: the SHA-256 of each row's JSON form,
    computed by the database. Only the hash and the change time leave it."""
    if not ids:
        return {}
    changed = sql.SQL("t.updated_at") if table.has_updated_at else sql.SQL("null::timestamptz")
    query = sql.SQL(
        "select t.id::text as id,"
        " encode(sha256(convert_to(to_jsonb(t)::text, 'UTF8')), 'hex') as hash,"
        " {changed} as updated_at"
        " from {table} t where t.id::text = any(%s)"
    ).format(changed=changed, table=sql.Identifier(table.name))
    return {row["id"]: row for row in conn.execute(query, (list(ids),)).fetchall()}


def latest_migration(migrations_dir: Path) -> int:
    versions = [
        int(path.name[:4])
        for path in migrations_dir.glob("[0-9][0-9][0-9][0-9]_*.sql")
        if path.name[:4].isdigit()
    ]
    if not versions:
        raise SystemExit(f"verify-restore: no migrations in {migrations_dir}")
    return max(versions)


def check_migrations(restored: Connection, migrations_dir: Path, report: Report) -> None:
    expected = latest_migration(migrations_dir)
    try:
        with restored.transaction():
            row = restored.execute(
                "select max(version) as version from schema_migrations"
            ).fetchone()
    except psycopg.Error as error:
        report.problems.append(f"schema_migrations is not readable ({error.sqlstate})")
        return
    version = row["version"] if row else None
    report.lines.append(f"migrations: restored at {version}, code at {expected}")
    if version != expected:
        report.problems.append(
            f"the restored schema is at migration {version}, the code at {expected}"
            " (run `crm db-migrate` on the restored database, or deploy the matching code)"
        )


def _stamp(value: datetime | None) -> str:
    return value.astimezone(UTC).strftime("%Y-%m-%d %H:%M:%S UTC") if value else "none"


def verify_org(
    restored: Connection,
    production: Connection | None,
    org_id: UUID,
    tables: Sequence[Table],
    report: Report,
    *,
    restore_point: datetime | None,
    sample: int,
    rng: random.Random,
) -> None:
    report.lines.append(f"organization {org_id}")
    candidates: list[tuple[Table, str]] = []
    with org_scope(restored, org_id):
        restored_counts = {table.name: count_rows(restored, table) for table in tables}
        restored_audit = latest_audit(restored)
        for table in tables:
            if table.has_id and restored_counts[table.name]:
                candidates += [(table, row_id) for row_id in random_ids(restored, table, sample)]
    total = sum(restored_counts.values())
    if production is None:
        report.lines.append(f"  rows: {total} in {len(tables)} tables")
        report.lines.append(f"  latest audit entry: {_stamp(restored_audit)}")
        return

    with org_scope(production, org_id):
        expected = {table.name: count_rows(production, table, restore_point) for table in tables}
        production_audit = latest_audit(production)
    report.lines.append(
        f"  rows: {total} restored, {sum(expected.values())} in production at the restore point"
    )
    report.lines.append(
        f"  latest audit entry: restored {_stamp(restored_audit)},"
        f" production {_stamp(production_audit)}"
    )
    for table in tables:
        have, want = restored_counts[table.name], expected[table.name]
        if have != want and (table.created_column is None or restore_point is None):
            # No time to count production at the restore point: reported, not judged.
            report.notes.append(
                f"{org_id}: {table.name} has {have} rows in the restore, production has {want}"
                " now (the table has no creation time to compare at the restore point)"
            )
        elif have < want:
            report.problems.append(
                f"{org_id}: {table.name} has {have} rows in the restore, production had {want}"
            )
        elif have > want:
            report.notes.append(
                f"{org_id}: {table.name} has {have} rows in the restore, production has {want}"
                " (deleted or erased since the backup?)"
            )

    chosen = rng.sample(candidates, min(sample, len(candidates)))
    by_table: dict[str, tuple[Table, list[str]]] = {}
    for table, row_id in chosen:
        by_table.setdefault(table.name, (table, []))[1].append(row_id)
    compared = skipped = 0
    for table, ids in by_table.values():
        with org_scope(restored, org_id):
            ours = row_hashes(restored, table, ids)
        with org_scope(production, org_id):
            theirs = row_hashes(production, table, ids)
        for row_id in ids:
            mine, live = ours.get(row_id), theirs.get(row_id)
            if mine is None:
                continue  # sampled a moment ago; cannot vanish from a restored database
            changed_at = live["updated_at"] if live else None
            if live is None or (
                restore_point is not None and changed_at is not None and changed_at > restore_point
            ):
                skipped += 1  # erased or changed in production after the restore point
                continue
            compared += 1
            if mine["hash"] != live["hash"]:
                report.problems.append(
                    f"{org_id}: a sampled row of {table.name} differs from production"
                )
    report.lines.append(
        f"  checksums: {compared} sampled rows compared, {skipped} skipped (changed since)"
    )
    if not candidates:
        report.notes.append(f"{org_id}: no rows to sample (an empty organization, or a wrong id?)")


def verify(
    restored: Connection,
    production: Connection | None,
    org_ids: Sequence[UUID],
    migrations_dir: Path,
    *,
    restore_point: datetime | None = None,
    sample: int = DEFAULT_SAMPLE,
    seed: int | None = None,
) -> Report:
    report = Report()
    check_migrations(restored, migrations_dir, report)
    tables = org_tables(restored)
    if not tables:
        report.problems.append("the restored database has no organization tables")
        return report
    rng = random.Random(seed)  # noqa: S311 - sampling rows, not a secret
    for org_id in org_ids:
        verify_org(
            restored,
            production,
            org_id,
            tables,
            report,
            restore_point=restore_point,
            sample=sample,
            rng=rng,
        )
    return report


def _timestamp(value: str) -> datetime:
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as error:
        raise argparse.ArgumentTypeError(f"not an ISO 8601 time: {value}") from error
    if parsed.tzinfo is None:
        raise argparse.ArgumentTypeError("the restore point needs a time zone, e.g. ...Z")
    return parsed


def _role(value: str) -> str:
    import re

    if not re.fullmatch(ROLE_RE, value):
        raise argparse.ArgumentTypeError("not a role name")
    return value


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n")[0])
    parser.add_argument("--restored", required=True, help="conninfo of the restored database")
    parser.add_argument("--production", help="conninfo of production (omit to inspect only)")
    parser.add_argument("--role", type=_role, help="switch to this role after connecting")
    parser.add_argument("--org", action="append", type=UUID, required=True, dest="orgs")
    parser.add_argument("--restore-point", type=_timestamp, help="when the dump was taken")
    parser.add_argument("--sample", type=int, default=DEFAULT_SAMPLE)
    parser.add_argument(
        "--migrations", type=Path, default=Path(__file__).resolve().parents[1] / "migrations"
    )
    args = parser.parse_args(argv)
    if args.production and args.restore_point is None:
        parser.error("--restore-point is required with --production")

    restored = connect(args.restored, args.role)
    production = connect(args.production, args.role) if args.production else None
    try:
        report = verify(
            restored,
            production,
            args.orgs,
            args.migrations,
            restore_point=args.restore_point,
            sample=args.sample,
        )
    finally:
        restored.close()
        if production is not None:
            production.close()
    print(report.render())
    return 0 if report.ok else 1


if __name__ == "__main__":
    sys.exit(main())
