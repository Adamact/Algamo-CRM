"""Synced email reaches users only through the viewer-scoped layer (#80).

Every module that names `email_messages`, `email_participants` or
`email_message_sources` must live in `src/crm/mail/repo/` or be listed in ALLOWED with the
reason it may read the tables directly (a system job that returns nothing to a member, or a
legal duty). Anything new that shows email to a member goes through
`crm.mail.repo.email_viewer`, which applies each mailbox owner's share level.
"""

import re
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[2] / "src"
REPO_PACKAGE = "crm/mail/repo/"
TABLES = re.compile(r"\b(email_messages|email_participants|email_message_sources)\b")

ALLOWED: dict[str, str] = {
    "crm/gdpr/erasure.py": "permanent erasure of a data subject (#116); returns only counts",
    "crm/gdpr/export.py": "the data subject's register extract (#115), a legal duty: an admin "
    "exports everything stored about that person",
    "crm/gdpr/registry.py": "names the tables in the personal-data register; no query",
    "crm/mail/exclusions.py": "counts the messages an exclusion would hide (#78); no content",
    "crm/mail/rematch.py": "system job: re-links participants to contacts and companies (#77)",
    "crm/mail/reply_detection.py": "system job: flags auto-replies and bounces (#82)",
    "crm/seed/seeders/email_activity.py": "the fictional dev seed (#80); writes, never reads",
    "crm/merge/registry.py": "moves participant links when records are merged (#62); no query",
}


def offending_modules(root: Path) -> set[str]:
    """Modules under `root` that name an email table outside the repo package and ALLOWED."""
    found: set[str] = set()
    for path in root.rglob("*.py"):
        relative = path.relative_to(root).as_posix()
        if relative.startswith(REPO_PACKAGE) or relative in ALLOWED:
            continue
        if TABLES.search(path.read_text(encoding="utf-8")):
            found.add(relative)
    return found


def test_only_the_repo_package_and_listed_system_modules_read_the_email_tables() -> None:
    assert offending_modules(SRC) == set(), (
        "read synced email through crm.mail.repo.email_viewer (#80), or add the module to "
        "ALLOWED with the reason it returns nothing to a member"
    )


def test_every_allowance_is_still_needed_and_has_a_reason() -> None:
    for relative, reason in ALLOWED.items():
        assert reason.strip(), relative
        path = SRC / relative
        assert path.exists(), f"{relative} no longer exists: remove it from ALLOWED"
        assert TABLES.search(path.read_text(encoding="utf-8")), (
            f"{relative} no longer names an email table: remove it from ALLOWED"
        )


@pytest.mark.parametrize(
    ("relative", "flagged"),
    [
        ("crm/api/inbox.py", True),
        ("crm/mail/repo/email_viewer.py", False),
        ("crm/mail/reply_detection.py", False),
    ],
)
def test_the_guard_flags_a_module_that_queries_email_outside_the_repo(
    tmp_path: Path, relative: str, flagged: bool
) -> None:
    module = tmp_path / relative
    module.parent.mkdir(parents=True)
    module.write_text(
        'QUERY = "select subject, body_text from email_messages where organization_id = %s"\n',
        encoding="utf-8",
    )
    assert (relative in offending_modules(tmp_path)) is flagged
