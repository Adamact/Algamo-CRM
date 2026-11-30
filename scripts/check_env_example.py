"""Check that .env.example and crm.core.config.Settings list exactly the same settings.

Usage: uv run python scripts/check_env_example.py [path/to/.env.example]
Exits non-zero and names the differences (never values) when they drift apart.
"""

import re
import sys
from pathlib import Path

from pydantic_settings import BaseSettings

from crm.core.config import Settings

_LINE_RE = re.compile(r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=")
DEFAULT_PATH = Path(__file__).resolve().parent.parent / ".env.example"


def example_keys(path: Path) -> set[str]:
    keys = set()
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.lstrip().startswith("#"):
            continue
        match = _LINE_RE.match(line)
        if match:
            keys.add(match.group(1).upper())
    return keys


def settings_keys(settings_cls: type[BaseSettings]) -> set[str]:
    return {name.upper() for name in settings_cls.model_fields}


def check(settings_cls: type[BaseSettings], path: Path) -> list[str]:
    """Return a list of problems (empty when in sync)."""
    in_settings = settings_keys(settings_cls)
    in_example = example_keys(path)
    problems = [
        f"{key} is in Settings but missing from {path.name}"
        for key in sorted(in_settings - in_example)
    ]
    problems += [
        f"{key} is in {path.name} but not a field of Settings"
        for key in sorted(in_example - in_settings)
    ]
    return problems


def main(argv: list[str]) -> int:
    path = Path(argv[1]) if len(argv) > 1 else DEFAULT_PATH
    problems = check(Settings, path)
    for problem in problems:
        print(problem, file=sys.stderr)
    if problems:
        return 1
    print(f"{path.name} matches Settings ({len(settings_keys(Settings))} settings).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
