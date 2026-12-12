#!/usr/bin/env python3
"""Backup retention for the Storage Box: which `crm-YYYYMMDD-HHMM.dump.age` and
`crm-YYYYMMDD-HHMM.files.tar.age` (the uploaded files, #122) to delete.

Standard library only (runs with the server's python3, outside the app's virtualenv).

    printf '%s\n' crm-*.dump.age | python3 prune.py --max-age-days 30

prints the backups to DELETE, one per line (the `.sha256` next to each goes too).

Every dump younger than `--max-age-days` is kept and everything older is deleted (#110):
erased personal data must leave the backups within the time the DPA promises (30 days of
dumps plus 7 days of Storage Box snapshots is under its 40 days), so there are no weekly
or monthly copies. The time is the UTC time in the file name. Names that do not look like
backups are never deleted. The newest backup of each kind (dump, files) is always kept,
even when it is too old: a stopped backup job must not empty the box.
"""

import argparse
import re
import sys
from collections.abc import Iterable
from datetime import UTC, datetime, timedelta

NAME_RE = re.compile(r"^crm-(\d{8})-(\d{4})\.(dump|files\.tar)\.age$")
DEFAULT_MAX_AGE_DAYS = 30


def parse(name: str) -> datetime | None:
    """The UTC time in a backup's name (naive), or None for any other name."""
    match = NAME_RE.match(name)
    if not match:
        return None
    try:
        return datetime.strptime(match.group(1) + match.group(2), "%Y%m%d%H%M")
    except ValueError:
        return None


def select_delete(names: Iterable[str], max_age_days: int, now: datetime) -> list[str]:
    """The backups that are `max_age_days` old or older at `now` (naive UTC), sorted."""
    if max_age_days < 1:
        raise ValueError("max_age_days must be at least 1")
    backups = sorted((stamp, name) for name in names if (stamp := parse(name)) is not None)
    if not backups:
        return []
    cutoff = now - timedelta(days=max_age_days)
    newest: dict[str, str] = {}
    for _stamp, name in backups:
        match = NAME_RE.match(name)
        assert match is not None  # noqa: S101 - parse() matched it
        newest[match.group(3)] = name
    keep = set(newest.values())
    return sorted(name for stamp, name in backups if stamp <= cutoff and name not in keep)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--max-age-days", type=int, default=DEFAULT_MAX_AGE_DAYS)
    # For tests and dry runs: the current UTC time as YYYYMMDDHHMM.
    parser.add_argument("--now", help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    if args.max_age_days < 1:
        parser.error("--max-age-days must be at least 1")
    now = (
        datetime.strptime(args.now, "%Y%m%d%H%M")
        if args.now
        else datetime.now(UTC).replace(tzinfo=None)
    )
    names = [line.strip() for line in sys.stdin if line.strip()]
    for name in select_delete(names, args.max_age_days, now):
        print(name)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
