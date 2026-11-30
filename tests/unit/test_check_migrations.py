import pytest

import check_migrations


def test_repository_migrations_pass() -> None:
    assert check_migrations.main([]) == 0


def test_contiguous_numbering_passes() -> None:
    paths = ["migrations/0001_baseline.sql", "migrations/0002_organizations.sql"]
    assert check_migrations.check_names(paths) == []


def test_gap_in_numbering_fails() -> None:
    paths = ["migrations/0001_baseline.sql", "migrations/0003_x.sql"]
    problems = check_migrations.check_names(paths)
    assert len(problems) == 1
    assert "0003_x.sql" in problems[0]
    assert "0002" in problems[0]


def test_duplicate_number_fails() -> None:
    paths = ["migrations/0001_baseline.sql", "migrations/0001_other.sql"]
    assert len(check_migrations.check_names(paths)) == 1


@pytest.mark.parametrize("name", ["1_x.sql", "0001-x.sql", "0001_X.sql", "0001_x.SQL"])
def test_bad_names_fail(name: str) -> None:
    assert check_migrations.check_names([f"migrations/{name}"]) != []


def test_added_migration_passes() -> None:
    assert check_migrations.check_diff("A\tmigrations/0002_x.sql\n") == []


@pytest.mark.parametrize(
    "line",
    [
        "M\tmigrations/0001_baseline.sql",
        "D\tmigrations/0001_baseline.sql",
        "R100\tmigrations/0001_baseline.sql\tmigrations/0002_baseline.sql",
    ],
)
def test_changing_a_merged_migration_fails(line: str) -> None:
    assert len(check_migrations.check_diff(line + "\n")) == 1


def test_non_sql_files_are_ignored() -> None:
    assert check_migrations.check_diff("D\tmigrations/.gitkeep\n") == []
