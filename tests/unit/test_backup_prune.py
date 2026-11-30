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


def nightly(days: int, last: datetime = datetime(2026, 11, 30, 2, 35)) -> list[str]:
    """One backup per night, the newest at `last`."""
    return [f"crm-{(last - timedelta(days=i)):%Y%m%d-%H%M}.dump.age" for i in range(days)]


def test_sixty_nightly_backups_keep_14_daily_and_8_weekly() -> None:
    names = nightly(60)
    buckets = prune.select_keep(names, daily=14, weekly=8, monthly=6)

    assert len(buckets["daily"]) == 14
    assert buckets["daily"] == set(names[:14])
    assert len(buckets["weekly"]) == 8
    # 60 nights back from 30 November reach 2 October: two calendar months, so the
    # monthly bucket can only hold two (the issue's "6 monthly" needs a longer history,
    # see the next test).
    assert buckets["monthly"] == {"crm-20261130-0235.dump.age", "crm-20261031-0235.dump.age"}


def test_a_long_history_keeps_exactly_14_daily_8_weekly_6_monthly() -> None:
    names = nightly(400)
    buckets = prune.select_keep(names, daily=14, weekly=8, monthly=6)

    assert {k: len(v) for k, v in buckets.items()} == {"daily": 14, "weekly": 8, "monthly": 6}
    kept = set().union(*buckets.values())
    deleted = prune.select_delete(names, 14, 8, 6)
    assert set(deleted) == set(names) - kept
    # The monthly ones are the newest backup of each of the last six months.
    assert sorted(buckets["monthly"])[0].startswith("crm-20260630")


def test_the_newest_backup_of_a_period_is_kept() -> None:
    names = [
        "crm-20261130-0235.dump.age",
        "crm-20261130-1412.dump.age",  # a manual second run the same day
        "crm-20261129-0231.dump.age",
    ]
    keep = prune.select_keep(names, daily=1, weekly=0, monthly=0)["daily"]
    assert keep == {"crm-20261130-1412.dump.age"}


def test_foreign_files_are_never_deleted_and_the_newest_always_stays() -> None:
    names = ["crm-20261130-0235.dump.age", "notes.txt", "crm-latest.dump.age", "crm-2026.age"]
    assert prune.select_delete(names, daily=0, weekly=0, monthly=0) == []


def test_invalid_dates_are_ignored() -> None:
    assert prune.parse("crm-20261340-0235.dump.age") is None
    assert prune.parse("crm-20261130-0235.dump.age") == datetime(2026, 11, 30, 2, 35)


def test_cli_prints_the_names_to_delete(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    names = nightly(20)
    monkeypatch.setattr(sys, "stdin", io.StringIO("\n".join(names) + "\n"))

    assert prune.main(["--daily", "14", "--weekly", "0", "--monthly", "0"]) == 0

    assert capsys.readouterr().out.split() == sorted(names[14:])
