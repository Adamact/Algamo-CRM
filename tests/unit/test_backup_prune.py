"""Retention of the Storage Box backups (deploy/backup/prune.py, stdlib-only script)."""

import importlib.util
import io
import sys
from datetime import datetime, timedelta
from pathlib import Path
from types import ModuleType

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "deploy" / "backup" / "prune.py"


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("crm_backup_prune", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


prune = _load()


NOW = datetime(2026, 11, 30, 14, 40)


def twice_daily(days: int, last: datetime = datetime(2026, 11, 30, 13, 35)) -> list[str]:
    """Two backups a day (01:35 and 13:35 UTC), the newest at `last`."""
    return [f"crm-{(last - timedelta(hours=12 * i)):%Y%m%d-%H%M}.dump.age" for i in range(days * 2)]


def test_exactly_the_dumps_younger_than_30_days_are_kept() -> None:
    names = twice_daily(60)

    deleted = prune.select_delete(names, max_age_days=30, now=NOW)

    kept = set(names) - set(deleted)
    cutoff = NOW - timedelta(days=30)
    assert kept == {n for n in names if prune.parse(n) > cutoff}
    assert len(kept) == 60  # two a day for 30 days
    assert all(prune.parse(n) <= cutoff for n in deleted)
    # Nothing survives as a weekly or monthly copy: erased data leaves the backups.
    assert max(prune.parse(n) for n in deleted) == datetime(2026, 10, 31, 13, 35)


def test_a_dump_exactly_30_days_old_is_deleted() -> None:
    names = [
        "crm-20261031-1440.dump.age",
        "crm-20261031-1441.dump.age",
        "crm-20261130-1335.dump.age",
    ]

    assert prune.select_delete(names, 30, NOW) == ["crm-20261031-1440.dump.age"]


def test_the_newest_backup_stays_even_when_the_job_has_stopped() -> None:
    names = ["crm-20260801-0135.dump.age", "crm-20260802-0135.dump.age"]

    assert prune.select_delete(names, 30, NOW) == ["crm-20260801-0135.dump.age"]


def test_files_archives_are_pruned_with_the_dumps_and_keep_their_own_newest() -> None:
    names = [
        "crm-20260801-0135.dump.age",
        "crm-20260801-0135.files.tar.age",
        "crm-20260802-0135.dump.age",
        "crm-20260702-0135.files.tar.age",
    ]

    # The newest dump and the newest files archive both stay, even when both are old.
    assert prune.select_delete(names, 30, NOW) == [
        "crm-20260702-0135.files.tar.age",
        "crm-20260801-0135.dump.age",
    ]


def test_foreign_files_are_never_deleted() -> None:
    names = ["crm-20260101-0235.dump.age", "notes.txt", "crm-latest.dump.age", "crm-2026.age"]

    assert prune.select_delete(names, 1, NOW) == []
    assert prune.select_delete([*names, "crm-20261130-0135.dump.age"], 1, NOW) == [
        "crm-20260101-0235.dump.age"
    ]


def test_invalid_dates_are_ignored() -> None:
    assert prune.parse("crm-20261340-0235.dump.age") is None
    assert prune.parse("crm-20261130-0235.dump.age") == datetime(2026, 11, 30, 2, 35)


def test_a_retention_below_one_day_is_refused() -> None:
    with pytest.raises(ValueError, match="at least 1"):
        prune.select_delete(twice_daily(3), 0, NOW)
    with pytest.raises(SystemExit):
        prune.main(["--max-age-days", "0"])


def test_cli_prints_the_names_to_delete(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    names = twice_daily(20)
    monkeypatch.setattr(sys, "stdin", io.StringIO(chr(10).join(names) + chr(10)))

    assert prune.main(["--max-age-days", "14", "--now", "202611301440"]) == 0

    assert capsys.readouterr().out.split() == sorted(names[28:])


def test_cli_defaults_to_30_days_from_the_current_time(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    assert prune.DEFAULT_MAX_AGE_DAYS == 30
    names = ["crm-20200101-0135.dump.age", "crm-20200102-0135.dump.age"]
    monkeypatch.setattr(sys, "stdin", io.StringIO(chr(10).join(names) + chr(10)))

    assert prune.main([]) == 0

    assert capsys.readouterr().out.split() == ["crm-20200101-0135.dump.age"]
