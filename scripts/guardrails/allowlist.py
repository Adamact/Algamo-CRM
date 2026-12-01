"""The guardrails.allowlist file: reviewed exceptions, each with a reason.

Format (TOML):

    [[allow]]
    rule = "r1-scope-name"              # rule id from the finding
    path = "tests/unit/test_x.py"       # glob, matched against the repo-relative path
    pattern = "Mail\\.Send"             # regex, searched in the raw matched value
    reason = "why this is not a violation"
"""

from __future__ import annotations

import re
import tomllib
from dataclasses import dataclass

from .core import Finding, path_matches

ALLOWLIST_PATH = "guardrails.allowlist"
REQUIRED_KEYS = ("rule", "path", "pattern", "reason")


@dataclass(frozen=True)
class Entry:
    rule: str
    path: str
    pattern: re.Pattern[str]

    def allows(self, finding: Finding) -> bool:
        return (
            finding.rule == self.rule
            and path_matches(finding.path, [self.path])
            and self.pattern.search(finding.value) is not None
        )


def parse(text: str | None) -> tuple[list[Entry], list[Finding]]:
    """Parse the allowlist. Invalid entries are reported as findings, never applied."""
    if text is None:
        return [], []
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        return [], [Finding("allowlist", ALLOWLIST_PATH, 0, f"invalid TOML: {exc}")]
    entries: list[Entry] = []
    problems: list[Finding] = []
    for index, raw in enumerate(data.get("allow", []), start=1):
        where = f"entry {index}"
        missing = [k for k in REQUIRED_KEYS if not str(raw.get(k, "")).strip()]
        if missing:
            problems.append(
                Finding("allowlist", ALLOWLIST_PATH, 0, f"{where}: missing {', '.join(missing)}")
            )
            continue
        try:
            pattern = re.compile(raw["pattern"])
        except re.error as exc:
            problems.append(Finding("allowlist", ALLOWLIST_PATH, 0, f"{where}: bad regex: {exc}"))
            continue
        entries.append(Entry(raw["rule"], raw["path"], pattern))
    unknown = set(data) - {"allow"}
    if unknown:
        problems.append(
            Finding("allowlist", ALLOWLIST_PATH, 0, f"unknown keys: {', '.join(sorted(unknown))}")
        )
    return entries, problems


def apply(entries: list[Entry], findings: list[Finding]) -> list[Finding]:
    return [f for f in findings if not any(e.allows(f) for e in entries)]
