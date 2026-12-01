import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from crm import cli
from crm.core import clock
from crm.ops.status import collect, render

NOW = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)


@pytest.fixture
def state(tmp_path: Path) -> tuple[Path, Path]:
    deploy = tmp_path / "deployed.json"
    backup = tmp_path / "status.json"
    deploy.write_text(
        json.dumps(
            {
                "commit": "fc96406a1b2c3d4e5f",
                "previous": "915fecd",
                "deployed_at": "2026-11-30T22:10:00Z",
                "rollback": False,
            }
        ),
        encoding="utf-8",
    )
    return deploy, backup


def _backup_at(path: Path, when: datetime) -> None:
    path.write_text(
        json.dumps(
            {
                "last_success_at": when.strftime("%Y-%m-%dT%H:%M:%SZ"),
                "file": f"crm-{when:%Y%m%d-%H%M}.dump.age",
                "size_bytes": 12_345_678,
                "duration_s": 41,
            }
        ),
        encoding="utf-8",
    )


def test_recent_backup_is_ok(state: tuple[Path, Path]) -> None:
    deploy, backup = state
    _backup_at(backup, NOW - timedelta(hours=7))

    with clock.freeze(NOW):
        status = collect(deploy, backup)

    assert status.ok
    text = render(status)
    assert "Last deploy:  fc96406a1b2c at 2026-11-30 22:10 UTC (10 h 50 min ago)" in text
    assert "crm-20261201-0200.dump.age (12.3 MB)" in text
    assert "(7 h 0 min ago)" in text
    assert "WARNING" not in text


def test_backup_older_than_14_hours_warns(state: tuple[Path, Path]) -> None:
    deploy, backup = state
    _backup_at(backup, NOW - timedelta(hours=14, minutes=1))

    with clock.freeze(NOW):
        status = collect(deploy, backup)

    assert not status.ok
    assert "WARNING: the last successful backup is 14 h 1 min old" in render(status)


def test_exactly_14_hours_is_still_ok(state: tuple[Path, Path]) -> None:
    deploy, backup = state
    _backup_at(backup, NOW - timedelta(hours=14))

    with clock.freeze(NOW):
        assert collect(deploy, backup).ok


def test_missing_files_are_reported(tmp_path: Path) -> None:
    with clock.freeze(NOW):
        status = collect(tmp_path / "none.json", tmp_path / "also-none.json")

    text = render(status)
    assert "Last deploy:  unknown" in text
    assert "Last backup:  none recorded" in text
    assert "WARNING: no successful backup recorded" in text


def test_garbage_is_treated_as_missing(state: tuple[Path, Path]) -> None:
    deploy, backup = state
    backup.write_text("{not json", encoding="utf-8")
    deploy.write_text('["a list"]', encoding="utf-8")

    with clock.freeze(NOW):
        status = collect(deploy, backup)

    assert not status.ok
    assert "Last deploy:  unknown" in render(status)


def test_cli_exit_codes(state: tuple[Path, Path], capsys: pytest.CaptureFixture[str]) -> None:
    deploy, backup = state
    args = ["ops-status", "--deploy-state", str(deploy), "--backup-state", str(backup)]

    _backup_at(backup, NOW - timedelta(hours=2))
    with clock.freeze(NOW):
        assert cli.main(args) == 0
    _backup_at(backup, NOW - timedelta(days=3))
    with clock.freeze(NOW):
        assert cli.main(args) == 1
    assert "WARNING" in capsys.readouterr().out
