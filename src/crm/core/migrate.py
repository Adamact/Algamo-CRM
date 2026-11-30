"""Numbered SQL migrations: `crm db-migrate`, `crm db-migrate --check`, `crm db-status`.

Files are `migrations/NNNN_snake_case_name.sql`, numbered 0001, 0002, ... without gaps.
Each pending file runs in its own transaction as the schema-owner role and is recorded in
`schema_migrations` with its SHA-256 checksum. An applied file must never change: the runner
refuses to do anything when an applied file was edited or removed, or the numbering is broken.
"""

import hashlib
import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import psycopg
from psycopg.rows import tuple_row

FILENAME_RE = re.compile(r"^(?P<version>\d{4})_(?P<name>[a-z0-9_]+)\.sql$")
# pg_advisory_lock key shared by every `crm db-migrate` process ("crm_mig" in ASCII).
ADVISORY_LOCK_KEY = 0x63726D5F6D6967

_CREATE_TABLE = """
create table if not exists schema_migrations (
    version int primary key,
    name text not null,
    checksum text not null,
    applied_at timestamptz not null default now(),
    applied_by text not null default current_user
)
"""


class MigrationError(Exception):
    """The migrations directory or the database is in a state the runner refuses to touch."""


@dataclass(frozen=True)
class MigrationFile:
    version: int
    name: str
    path: Path
    checksum: str

    @property
    def filename(self) -> str:
        return self.path.name

    def read_sql(self) -> bytes:
        return self.path.read_bytes()


@dataclass(frozen=True)
class AppliedMigration:
    version: int
    name: str
    checksum: str
    applied_at: datetime
    applied_by: str

    @property
    def filename(self) -> str:
        return f"{self.version:04d}_{self.name}.sql"


def default_migrations_dir() -> Path:
    """`migrations/` in the repository checkout (src/crm/core/migrate.py -> repo root)."""
    repo_dir = Path(__file__).resolve().parents[3] / "migrations"
    return repo_dir if repo_dir.is_dir() else Path.cwd() / "migrations"


def file_checksum(path: Path) -> str:
    """SHA-256 of the file with line endings normalized, so a CRLF checkout matches."""
    return hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def discover(directory: Path) -> list[MigrationFile]:
    """All migration files in order. Raises MigrationError on bad names, duplicates or gaps."""
    if not directory.is_dir():
        raise MigrationError(f"migrations directory not found: {directory}")

    problems: list[str] = []
    by_version: dict[int, list[Path]] = {}
    for path in sorted(directory.iterdir()):
        if path.name.startswith(".") or path.name == "README.md":
            continue
        match = FILENAME_RE.fullmatch(path.name)
        if match is None:
            if path.suffix == ".py":
                problems.append(f"{path.name}: Python migrations are not supported (use SQL)")
            else:
                problems.append(f"{path.name}: name must match NNNN_snake_case_name.sql")
            continue
        by_version.setdefault(int(match["version"]), []).append(path)

    for version, paths in sorted(by_version.items()):
        if len(paths) > 1:
            names = ", ".join(p.name for p in paths)
            problems.append(f"duplicate migration number {version:04d}: {names}")

    expected = list(range(1, len(by_version) + 1))
    if sorted(by_version) != expected:
        missing = sorted(set(range(1, max(by_version, default=0) + 1)) - set(by_version))
        problems.append(
            "migration numbers must be contiguous from 0001; missing: "
            + ", ".join(f"{v:04d}" for v in missing)
        )

    if problems:
        raise MigrationError("invalid migrations directory:\n  - " + "\n  - ".join(problems))

    files = []
    for version, (path,) in sorted(by_version.items()):
        match = FILENAME_RE.fullmatch(path.name)
        assert match is not None  # noqa: S101 (checked above)
        files.append(MigrationFile(version, match["name"], path, file_checksum(path)))
    return files


def _read_applied(conn: psycopg.Connection) -> dict[int, AppliedMigration]:  # type: ignore[type-arg]
    with conn.cursor(row_factory=tuple_row) as cur:
        cur.execute("select to_regclass('public.schema_migrations') is not null")
        row = cur.fetchone()
        if row is None or not row[0]:
            return {}
        cur.execute(
            "select version, name, checksum, applied_at, applied_by"
            " from schema_migrations order by version"
        )
        return {r[0]: AppliedMigration(*r) for r in cur.fetchall()}


def plan(files: list[MigrationFile], applied: dict[int, AppliedMigration]) -> list[MigrationFile]:
    """The pending files. Raises MigrationError if applied history and files disagree."""
    by_version = {f.version: f for f in files}
    problems: list[str] = []
    for version, done in sorted(applied.items()):
        file = by_version.get(version)
        if file is None:
            problems.append(f"applied migration {done.filename} is missing from the directory")
        elif file.checksum != done.checksum:
            problems.append(
                f"applied migration {file.filename} was modified after it was applied; "
                "never edit an applied migration, add a new one"
            )
        elif file.name != done.name:
            problems.append(f"applied migration {done.filename} was renamed to {file.filename}")

    pending = [f for f in files if f.version not in applied]
    if pending and applied and pending[0].version < max(applied):
        problems.append(
            f"{pending[0].filename} is numbered before already applied migrations; "
            "renumber it after the latest applied one"
        )

    if problems:
        raise MigrationError("refusing to migrate:\n  - " + "\n  - ".join(problems))
    return pending


def migrate(
    conninfo: str, directory: Path, *, report: Callable[[str], None] = print
) -> list[MigrationFile]:
    """Apply all pending migrations under an advisory lock. Returns the files applied."""
    files = discover(directory)
    applied_now: list[MigrationFile] = []
    with psycopg.connect(conninfo, autocommit=True) as conn:
        # Session-level lock: concurrent deploys wait here instead of racing.
        conn.execute("select pg_advisory_lock(%s)", (ADVISORY_LOCK_KEY,))
        try:
            conn.execute(_CREATE_TABLE)
            pending = plan(files, _read_applied(conn))
            for file in pending:
                try:
                    with conn.transaction():
                        # No parameters: sent with the simple query protocol, so a file may
                        # contain many statements.
                        conn.execute(file.read_sql())
                        conn.execute(
                            "insert into schema_migrations (version, name, checksum)"
                            " values (%s, %s, %s)",
                            (file.version, file.name, file.checksum),
                        )
                except psycopg.Error as error:
                    detail = error.diag.message_primary or type(error).__name__
                    raise MigrationError(
                        f"{file.filename} failed and was rolled back: {detail}"
                    ) from error
                applied_now.append(file)
                report(f"applied {file.filename}")
        finally:
            conn.execute("select pg_advisory_unlock(%s)", (ADVISORY_LOCK_KEY,))
    return applied_now


def check(conninfo: str, directory: Path) -> list[MigrationFile]:
    """Validate files and checksums without applying or creating anything. Returns pending."""
    files = discover(directory)
    with psycopg.connect(conninfo, autocommit=True) as conn:
        return plan(files, _read_applied(conn))


def status(conninfo: str, directory: Path) -> tuple[list[AppliedMigration], list[MigrationFile]]:
    """Applied migrations (from the database) and pending files (validated)."""
    files = discover(directory)
    with psycopg.connect(conninfo, autocommit=True) as conn:
        applied = _read_applied(conn)
    return [applied[v] for v in sorted(applied)], plan(files, applied)
