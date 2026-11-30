"""Every setting is documented (#102): each field of `Settings` (src/crm/core/config.py)
must appear as its environment variable name in backticks in docs/secrets.md, either in
the secrets inventory or in "Non-secret settings". Complements check_env_example.py.

    uv run python scripts/check_env_documented.py
"""

import re
import sys
from collections.abc import Iterable
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DOC = ROOT / "docs" / "secrets.md"


def missing_settings(fields: Iterable[str], doc: str) -> list[str]:
    documented = set(re.findall(r"`([A-Z][A-Z0-9_]*)`", doc))
    return sorted(name.upper() for name in fields if name.upper() not in documented)


def main() -> int:
    sys.path.insert(0, str(ROOT / "src"))
    from crm.core.config import Settings

    missing = missing_settings(Settings.model_fields, DOC.read_text(encoding="utf-8"))
    for name in missing:
        print(
            f"check_env_documented: {name} is not documented in docs/secrets.md "
            "(secrets inventory or 'Non-secret settings')",
            file=sys.stderr,
        )
    if missing:
        return 1
    print(f"check_env_documented: all {len(Settings.model_fields)} settings documented")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
