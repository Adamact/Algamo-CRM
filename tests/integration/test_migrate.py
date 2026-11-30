import re
import shutil
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import psycopg
import pytest

from crm.cli import main
from crm.core import migrate

from .conftest import HarnessDatabase

pytestmark = pytest.mark.integration

# The repository's migrations; test-only migrations are numbered after them.
REPO_FILES = sorted(p.name for p in migrate.default_migrations_dir().glob("*.sql"))
REPO_VERSIONS = list(range(1, len(REPO_FILES) + 1))


def _extra(offset: int, slug: str) -> str:
    """File name of the `offset`-th test-only migration after the repository's."""
    return f"{len(REPO_FILES) + offset:04d}_{slug}.sql"


def _copy_repo_migrations(target: Path) -> Path:
    target.mkdir()
    for path in migrate.default_migrations_dir().glob("*.sql"):
        shutil.copy(path, target / path.name)
    return target


def _versions(url: str) -> list[int]:
    with psycopg.connect(url) as conn:
        rows = conn.execute("select version from schema_migrations order by version").fetchall()
    return [r[0] for r in rows]


def test_cli_migrate_is_idempotent_and_status_lists_applied(
    empty_database: HarnessDatabase,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("MIGRATION_DATABASE_URL", empty_database.owner_url)

    assert main(["db-migrate"]) == 0
    assert "applied 0001_baseline.sql" in capsys.readouterr().out

    assert main(["db-migrate"]) == 0
    assert capsys.readouterr().out.strip() == "database is up to date"

    assert main(["db-status"]) == 0
    assert "applied  0001_baseline.sql" in capsys.readouterr().out

    assert main(["db-migrate", "--check"]) == 0
    assert _versions(empty_database.owner_url) == REPO_VERSIONS


def test_cli_requires_migration_database_url(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv("MIGRATION_DATABASE_URL")

    assert main(["db-migrate"]) == 2
    assert "MIGRATION_DATABASE_URL" in capsys.readouterr().err


def test_check_lists_pending_without_applying(
    empty_database: HarnessDatabase, tmp_path: Path
) -> None:
    directory = _copy_repo_migrations(tmp_path / "m")

    pending = migrate.check(empty_database.owner_url, directory)

    assert [f.filename for f in pending] == REPO_FILES
    with psycopg.connect(empty_database.owner_url) as conn:
        row = conn.execute("select to_regclass('public.schema_migrations')").fetchone()
    assert row == (None,)


def test_edited_applied_migration_blocks_migrate_and_check(
    empty_database: HarnessDatabase,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    directory = _copy_repo_migrations(tmp_path / "m")
    migrate.migrate(empty_database.owner_url, directory, report=lambda _: None)
    (directory / _extra(1, "next")).write_text("create table next_probe (id int);\n")
    baseline = directory / "0001_baseline.sql"
    baseline.write_text(baseline.read_text(encoding="utf-8") + "\n-- edited\n", encoding="utf-8")

    with pytest.raises(migrate.MigrationError, match="was modified"):
        migrate.migrate(empty_database.owner_url, directory)
    with pytest.raises(migrate.MigrationError, match="was modified"):
        migrate.check(empty_database.owner_url, directory)

    monkeypatch.setenv("MIGRATION_DATABASE_URL", empty_database.owner_url)
    assert main(["db-migrate", "--dir", str(directory)]) == 1
    assert main(["db-migrate", "--check", "--dir", str(directory)]) == 1
    assert "never edit an applied migration" in capsys.readouterr().err
    # The extra migration was not applied.
    assert _versions(empty_database.owner_url) == REPO_VERSIONS


def test_missing_applied_migration_is_rejected(
    empty_database: HarnessDatabase, tmp_path: Path
) -> None:
    directory = _copy_repo_migrations(tmp_path / "m")
    extra = _extra(1, "next")
    (directory / extra).write_text("select 1;\n")
    migrate.migrate(empty_database.owner_url, directory, report=lambda _: None)
    (directory / extra).unlink()

    with pytest.raises(migrate.MigrationError, match=re.escape(f"{extra} is missing")):
        migrate.migrate(empty_database.owner_url, directory)


def test_numbering_gap_is_rejected_before_connecting(tmp_path: Path) -> None:
    directory = _copy_repo_migrations(tmp_path / "m")
    (directory / _extra(2, "skipped")).write_text("select 1;\n")

    # An unreachable URL proves nothing is attempted against a database.
    with pytest.raises(migrate.MigrationError, match=f"missing: {len(REPO_FILES) + 1:04d}"):
        migrate.migrate("postgresql://nobody@127.0.0.1:1/none", directory)


def test_failing_migration_is_rolled_back(empty_database: HarnessDatabase, tmp_path: Path) -> None:
    directory = _copy_repo_migrations(tmp_path / "m")
    broken = _extra(1, "broken")
    (directory / broken).write_text(
        "create table half_done (id int);\nselect * from no_such_table;\n"
    )

    with pytest.raises(migrate.MigrationError, match=re.escape(f"{broken} failed")):
        migrate.migrate(empty_database.owner_url, directory, report=lambda _: None)

    assert _versions(empty_database.owner_url) == REPO_VERSIONS
    with psycopg.connect(empty_database.owner_url) as conn:
        row = conn.execute("select to_regclass('public.half_done')").fetchone()
    assert row == (None,)


def test_concurrent_migrate_applies_each_migration_once(
    empty_database: HarnessDatabase, tmp_path: Path
) -> None:
    directory = _copy_repo_migrations(tmp_path / "m")
    # Not idempotent: running either probe twice would fail or double-insert.
    probe, probe_row = _extra(1, "probe"), _extra(2, "probe_row")
    (directory / probe).write_text(
        "create table concurrency_probe (n int);\nselect pg_sleep(0.5);\n"
    )
    (directory / probe_row).write_text("insert into concurrency_probe values (1);\n")

    def run() -> list[str]:
        applied = migrate.migrate(empty_database.owner_url, directory, report=lambda _: None)
        return [f.filename for f in applied]

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: run(), range(2)))

    assert sorted(results, key=len) == [[], [*REPO_FILES, probe, probe_row]]
    last = len(REPO_FILES)
    assert _versions(empty_database.owner_url) == [*REPO_VERSIONS, last + 1, last + 2]
    with psycopg.connect(empty_database.owner_url) as conn:
        row = conn.execute("select count(*) from concurrency_probe").fetchone()
    assert row == (1,)
