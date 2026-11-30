#!/usr/bin/env python3
"""Backup retention for the Storage Box: which `crm-YYYYMMDD-HHMM.dump.age` files to keep.

Standard library only (runs with the server's python3, outside the app's virtualenv).

    printf '%s\\n' crm-*.dump.age | python3 prune.py --daily 14 --weekly 8 --monthly 6

prints the backups to DELETE, one per line (the `.sha256` next to each goes too).

Grandfather-father-son, like restic's `forget --keep-daily/weekly/monthly`: for each
bucket the newest backup of each of the N most recent days / ISO weeks / months is kept.
A backup may count for several buckets. Names that do not look like backups are never
deleted. The newest backup is always kept.
"""

import argparse
import re
import sys
from collections.abc import Callable, Iterable
from datetime import datetime

NAME_RE = re.compile(r"^crm-(\d{8})-(\d{4})\.dump\.age$")


def parse(name: str) -> datetime | None:
    match = NAME_RE.match(name)
    if not match:
        return None
    try:
        return datetime.strptime(match.group(1) + match.group(2), "%Y%m%d%H%M")
    except ValueError:
        return None


def _newest_per_period(
    backups: list[tuple[datetime, str]], period: Callable[[datetime], object], count: int
) -> set[str]:
    kept: set[str] = set()
    seen: list[object] = []
    for stamp, name in backups:  # newest first
        key = period(stamp)
        if key in seen:
            continue
        if len(seen) == count:
            break
        seen.append(key)
        kept.add(name)
    return kept


def select_keep(names: Iterable[str], daily: int, weekly: int, monthly: int) -> dict[str, set[str]]:
    """`{"daily": …, "weekly": …, "monthly": …}`: the names each bucket keeps."""
    backups = sorted(
        ((stamp, name) for name in names if (stamp := parse(name)) is not None), reverse=True
    )
    return {
        "daily": _newest_per_period(backups, lambda d: d.date(), daily),
        "weekly": _newest_per_period(backups, lambda d: d.isocalendar()[:2], weekly),
        "monthly": _newest_per_period(backups, lambda d: (d.year, d.month), monthly),
    }


def select_delete(names: Iterable[str], daily: int, weekly: int, monthly: int) -> list[str]:
    names = list(names)
    buckets = select_keep(names, daily, weekly, monthly)
    keep = set().union(*buckets.values())
    backups = sorted((n for n in names if parse(n) is not None), key=parse)
    if backups:
        keep.add(backups[-1])  # never delete the newest backup
    return sorted(n for n in backups if n not in keep)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--daily", type=int, default=14)
    parser.add_argument("--weekly", type=int, default=8)
    parser.add_argument("--monthly", type=int, default=6)
    args = parser.parse_args(argv)
    names = [line.strip() for line in sys.stdin if line.strip()]
    for name in select_delete(names, args.daily, args.weekly, args.monthly):
        print(name)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
