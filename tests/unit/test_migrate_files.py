from pathlib import Path

import pytest

from crm.core.migrate import (
    MigrationError,
    default_migrations_dir,
    discover,
    file_checksum,
    plan,
)


def _write(directory: Path, *names: str) -> None:
    for name in names:
        (directory / name).write_text("select 1;\n", encoding="utf-8")


def test_repository_migrations_are_valid() -> None:
    files = discover(default_migrations_dir())

    assert files[0].filename == "0001_baseline.sql"
    assert [f.version for f in files] == list(range(1, len(files) + 1))


def test_discover_orders_files_and_ignores_dotfiles(tmp_path: Path) -> None:
    _write(tmp_path, "0002_second.sql", "0001_first.sql", ".gitkeep")

    assert [f.filename for f in discover(tmp_path)] == ["0001_first.sql", "0002_second.sql"]


@pytest.mark.parametrize(
    ("names", "message"),
    [
        (["0001_a.sql", "0003_c.sql"], "missing: 0002"),
        (["0002_b.sql"], "missing: 0001"),
        (["0001_a.sql", "0001_b.sql"], "duplicate migration number 0001"),
        (["0001_a.sql", "0002-bad name.sql"], "must match"),
        (["0001_a.sql", "1_short.sql"], "must match"),
        (["0001_a.sql", "0002_Upper.sql"], "must match"),
        (["0001_a.sql", "0002_backfill.py"], "Python migrations are not supported"),
    ],
)
def test_discover_rejects_bad_directories(tmp_path: Path, names: list[str], message: str) -> None:
    _write(tmp_path, *names)

    with pytest.raises(MigrationError, match=message):
        discover(tmp_path)


def test_checksum_ignores_crlf_line_endings(tmp_path: Path) -> None:
    lf = tmp_path / "lf.sql"
    crlf = tmp_path / "crlf.sql"
    lf.write_bytes(b"select 1;\nselect 2;\n")
    crlf.write_bytes(b"select 1;\r\nselect 2;\r\n")

    assert file_checksum(lf) == file_checksum(crlf)


def test_plan_without_database_state_returns_everything(tmp_path: Path) -> None:
    _write(tmp_path, "0001_a.sql", "0002_b.sql")
    files = discover(tmp_path)

    assert plan(files, {}) == files
