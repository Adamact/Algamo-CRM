"""`crm ops-status`: the last deploy (#12) and the last successful backup (#13).

Reads the two status files the scripts write; needs no settings, database or network,
so it works on the server even when the app is misconfigured:

    /var/lib/crm/deployed.json        deploy/deploy.sh
    /var/lib/crm-backup/status.json   deploy/backup/crm-backup.sh

Backups run twice a day (#110), so a backup older than 14 hours (or none at all) is a
warning, and the exit code is 1 so a monitoring check can use it. The CRM sends no email
about it (R1).

With the database reachable it also lists every scheduled job from `job_heartbeats`
(#105): "Senast lyckad", and OK / Försenad (no success for more than twice the job's
interval) / Fel (the last run failed). Both of the latter are warnings.
"""

import json
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from crm.core import clock

DEPLOY_STATE = Path("/var/lib/crm/deployed.json")
BACKUP_STATE = Path("/var/lib/crm-backup/status.json")
BACKUP_MAX_AGE = timedelta(hours=14)


@dataclass(frozen=True)
class OpsStatus:
    lines: list[str]
    warnings: list[str]

    @property
    def ok(self) -> bool:
        return not self.warnings


def _read(path: Path) -> dict[str, Any] | None:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return value if isinstance(value, dict) else None


def _parse_time(value: object) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def _age(delta: timedelta) -> str:
    minutes = max(int(delta.total_seconds() // 60), 0)
    hours, minutes = divmod(minutes, 60)
    days, hours = divmod(hours, 24)
    if days:
        return f"{days} d {hours} h"
    if hours:
        return f"{hours} h {minutes} min"
    return f"{minutes} min"


def job_lines(jobs: list[dict[str, Any]], now: datetime) -> tuple[list[str], list[str]]:
    """One line per job row of `job_heartbeats`, plus warnings for late and failed jobs."""
    lines: list[str] = []
    warnings: list[str] = []
    for job in sorted(jobs, key=lambda row: row["job_name"]):
        name = job["job_name"]
        succeeded = job.get("last_succeeded_at")
        failed = job.get("last_failed_at")
        interval = timedelta(minutes=int(job["expected_interval_minutes"]))
        if failed and (not succeeded or failed > succeeded):
            state = "Fel"
            warnings.append(
                f"job {name} failed at {failed:%Y-%m-%d %H:%M} UTC"
                f" ({job.get('last_error_code') or 'unknown error'})"
            )
        elif not succeeded or now - succeeded > 2 * interval:
            state = "Försenad"
            warnings.append(f"job {name} has not succeeded within twice its interval")
        else:
            state = "OK"
        when = (
            f"{succeeded:%Y-%m-%d %H:%M} UTC ({_age(now - succeeded)} ago)"
            if succeeded
            else "aldrig"
        )
        lines.append(f"Job {name}: Senast lyckad {when}, {state}")
    return lines, warnings


def collect(
    deploy_state: Path = DEPLOY_STATE,
    backup_state: Path = BACKUP_STATE,
    jobs: list[dict[str, Any]] | None = None,
) -> OpsStatus:
    now = clock.now()
    lines: list[str] = []
    warnings: list[str] = []

    deploy = _read(deploy_state)
    deployed_at = _parse_time(deploy.get("deployed_at")) if deploy else None
    if deploy and deployed_at:
        commit = str(deploy.get("commit", ""))[:12]
        kind = " (rollback)" if deploy.get("rollback") else ""
        lines.append(
            f"Last deploy:  {commit}{kind} at {deployed_at:%Y-%m-%d %H:%M} UTC"
            f" ({_age(now - deployed_at)} ago)"
        )
    else:
        lines.append(f"Last deploy:  unknown (no {deploy_state})")

    backup = _read(backup_state)
    backed_up_at = _parse_time(backup.get("last_success_at")) if backup else None
    if backup and backed_up_at:
        size = int(backup.get("size_bytes") or 0)
        age = now - backed_up_at
        lines.append(
            f"Last backup:  {backup.get('file', '?')} ({size / 1_000_000:.1f} MB) at"
            f" {backed_up_at:%Y-%m-%d %H:%M} UTC ({_age(age)} ago)"
        )
        if age > BACKUP_MAX_AGE:
            warnings.append(
                f"the last successful backup is {_age(age)} old (more than 14 h):"
                " check `systemctl status crm-backup` and"
                " `journalctl --namespace=crm -u crm-backup`"
            )
    else:
        lines.append(f"Last backup:  none recorded (no {backup_state})")
        warnings.append("no successful backup recorded")

    if jobs is None:
        lines.append("Jobs:         unknown (database not reachable)")
    else:
        more_lines, more_warnings = job_lines(jobs, now)
        lines += more_lines or ["Jobs:         none recorded yet"]
        warnings += more_warnings
    return OpsStatus(lines=lines, warnings=warnings)


def render(status: OpsStatus) -> str:
    out = list(status.lines)
    out += [f"WARNING: {warning}" for warning in status.warnings]
    return "\n".join(out)
