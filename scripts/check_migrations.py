"""Static migration checks for CI (the `migrations` job). Applying them is `crm db-migrate`.

Usage: uv run python scripts/check_migrations.py [--base <git-ref>]

- Every tracked file in migrations/*.sql is named NNNN_snake_case.sql.
- Numbers start at 0001, are contiguous and unique.
- With --base: compared with the base (merge base for a PR, the previous commit on a push to
  main), the change only adds migration files. Editing, renaming or deleting a migration
  that is already on main fails: applied migrations are never edited (R4, docs/database.md).
"""

import argparse
import re
import subprocess
import sys
from pathlib import Path, PurePosixPath

ROOT = Path(__file__).resolve().parent.parent
NAME_RE = re.compile(r"^(\d{4})_[a-z0-9_]+\.sql$")


def check_names(paths: list[str]) -> list[str]:
    """Problems with the names and numbering of the given migrations/*.sql paths."""
    problems = []
    numbers: dict[int, str] = {}
    for path in sorted(paths):
        name = PurePosixPath(path).name
        match = NAME_RE.match(name)
        if not match:
            problems.append(f"{path}: name must match NNNN_snake_case.sql")
            continue
        number = int(match.group(1))
        if number in numbers:
            problems.append(f"{path}: number {number:04d} is also used by {numbers[number]}")
            continue
        numbers[number] = path
    for expected, number in enumerate(sorted(numbers), start=1):
        if number != expected:
            problems.append(
                f"{numbers[number]}: expected number {expected:04d} next (numbers are contiguous; "
                "renumber your unlanded migration)"
            )
            break
    return problems


def check_diff(name_status: str) -> list[str]:
    """Problems in `git diff --name-status` output limited to migrations/: only adds allowed."""
    problems = []
    for line in name_status.splitlines():
        if not line.strip():
            continue
        status, *paths = line.split("\t")
        if not any(p.endswith(".sql") for p in paths):
            continue
        if status != "A":
            kind = {"M": "modified", "D": "deleted", "R": "renamed", "C": "copied"}.get(
                status[:1], f"changed ({status})"
            )
            problems.append(
                f"{' -> '.join(paths)}: migration on the base branch was {kind}; "
                "add a new migration instead"
            )
    return problems


def _git(*args: str) -> str:
    return subprocess.run(  # noqa: S603 - arguments come from this script, not input
        ["git", *args],  # noqa: S607 - git from PATH, fixed arguments
        cwd=ROOT,
        check=True,
        capture_output=True,
        text=True,
    ).stdout


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--base", help="git ref to compare with (only additions allowed)")
    args = parser.parse_args(argv)

    tracked = [p for p in _git("ls-files", "--", "migrations/").splitlines() if p.endswith(".sql")]
    problems = check_names(tracked)
    if args.base:
        diff = _git(
            "diff", "--name-status", "--find-renames", f"{args.base}...HEAD", "--", "migrations/"
        )
        problems += check_diff(diff)

    for problem in problems:
        print(problem, file=sys.stderr)
    if problems:
        return 1
    print(f"{len(tracked)} migration(s) named and numbered correctly.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
