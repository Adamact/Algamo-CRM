"""docs/ops/monitoring.md lists every job heartbeat (#261): each `@job_heartbeat` name is
either a cron monitor to create in Oh Dear or explicitly left to `crm ops-status`, and the
monitors fit the plan."""

import re
from pathlib import Path

from crm.worker.jobs import FUNCTIONS

DOC = Path(__file__).resolve().parents[2] / "docs" / "ops" / "monitoring.md"
PLAN_CRON_MONITORS = 20  # Oh Dear Solo
NOT_JOBS = {"host check", "backups"}  # pinged by systemd units, not by the worker


def _heartbeat_names() -> set[str]:
    names = set()
    for function in FUNCTIONS:
        current = function
        while current is not None:
            heartbeat = getattr(current, "crm_heartbeat", None)
            if heartbeat:
                names.add(heartbeat[0])
                break
            current = getattr(current, "__wrapped__", None)
    return names


def _first_column(marker: str) -> list[str]:
    """The first column of the table that follows `<!-- marker`."""
    text = DOC.read_text(encoding="utf-8")
    start = text.index(f"<!-- {marker}")
    rows = []
    for line in text[start:].splitlines()[1:]:
        if not line.startswith("|"):
            if rows:
                break
            continue
        cell = line.split("|")[1].strip()
        if cell.startswith(":--") or cell == "Name":
            continue
        rows.append(re.sub(r"`", "", cell))
    return rows


def test_every_job_heartbeat_is_monitored_or_left_out_on_purpose() -> None:
    monitored = _first_column("heartbeat-monitors")
    left_out = _first_column("heartbeat-without-monitor")
    jobs = [name for name in monitored if name not in NOT_JOBS]

    assert len(monitored) == len(set(monitored)) and not set(jobs) & set(left_out)
    assert set(jobs) | set(left_out) == _heartbeat_names()
    assert set(monitored) >= NOT_JOBS
    assert len(monitored) <= PLAN_CRON_MONITORS
