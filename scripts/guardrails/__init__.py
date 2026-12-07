"""Hard-rule guardrails run by scripts/check_guardrails.py and the `guardrails` CI job.

Each rule lives in its own module and exposes `check(repo) -> list[Finding]`. Add a rule by
adding a module and listing it in RULES.
"""

from __future__ import annotations

from collections.abc import Callable

from . import allowlist, docs, licenses, r1_mail, r2_data, spreadsheet_fixtures
from .core import Finding, Repo

RULES: tuple[Callable[[Repo], list[Finding]], ...] = (
    r1_mail.check,
    r2_data.check,
    spreadsheet_fixtures.check,
    licenses.check,
    docs.check,
)


def run(repo: Repo) -> list[Finding]:
    """All findings that are not allowlisted, plus problems with the allowlist itself."""
    allow_file = repo.get(allowlist.ALLOWLIST_PATH)
    entries, problems = allowlist.parse(allow_file.text if allow_file else None)
    findings = [finding for rule in RULES for finding in rule(repo)]
    return problems + allowlist.apply(entries, findings)
