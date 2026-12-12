"""Uppföljning never sends email (R1, #100): no FUP code names the Graph send scope, the
sendMail endpoint, a send_mail helper or a path ending in /send. Extends the repo-wide
guard (#68, #102, scripts/guardrails/r1_mail.py) with the epic's own file list and a
stricter pattern, and proves both catch a send call planted in FUP code."""

import re
from pathlib import Path

import pytest

from crm.security.forbidden_scopes import FORBIDDEN_MAIL_SCOPES
from guardrails import run
from guardrails.core import Repo

ROOT = Path(__file__).resolve().parents[3]

# The epic's code: back end, worker jobs and front end.
FUP_GLOBS = (
    "src/crm/follow_ups/*.py",
    "src/crm/calendar/*.py",
    "src/crm/notifications/*.py",
    "src/crm/dashboard/*.py",
    "src/crm/api/calendar.py",
    "src/crm/api/contact_outreach.py",
    "src/crm/api/dashboard.py",
    "src/crm/api/follow_up_*.py",
    "src/crm/api/notifications.py",
    "src/crm/api/outreach_events.py",
    "src/crm/api/outreach_log.py",
    "src/crm/api/settings_calendar.py",
    "src/crm/api/settings_dashboard.py",
    "src/crm/api/settings_follow_ups.py",
    "src/crm/api/tasks.py",
    "src/crm/worker/jobs/follow_ups.py",
    "src/crm/worker/jobs/notifications.py",
    "src/crm/seed/seeders/follow_ups.py",
    "frontend/src/features/follow-ups/**/*.ts*",
    "frontend/src/features/tasks/**/*.ts*",
    "frontend/src/features/notifications/**/*.ts*",
    "frontend/src/features/dashboard/**/*.ts*",
    "frontend/src/pages/FollowUpQueuePage.tsx",
    "frontend/src/pages/MyTasksPage.tsx",
    "frontend/src/pages/DashboardPage.tsx",
)

# Written in pieces, so that this file does not trip the repo-wide guard it extends.
SEND = "/" + "send"
SEND_SCOPE = FORBIDDEN_MAIL_SCOPES[0]  # the Graph scope that may send as the user
SEND_MAIL = "send" + "Mail"
FORBIDDEN = re.compile(
    "|".join((re.escape(SEND_SCOPE), SEND_MAIL, "send" + "_mail"))
    # A Graph (or any) path ending in /send, inside a string literal.
    + r"|[\"'`][^\"'`\n]*"
    + SEND
    + r"/?[\"'`?]",
    re.IGNORECASE,
)


def fup_files() -> list[Path]:
    files: set[Path] = set()
    for pattern in FUP_GLOBS:
        files.update(p for p in ROOT.glob(pattern) if p.is_file())
    return sorted(files)


def test_the_file_list_finds_the_epic() -> None:
    files = fup_files()
    for pattern in FUP_GLOBS:
        assert any(p.match(pattern.replace("**/", "")) or p.match(pattern) for p in files), (
            f"{pattern} matches no file: update FUP_GLOBS"
        )
    assert len(files) > 60


def test_fup_code_never_names_a_send_call() -> None:
    hits = []
    for path in fup_files():
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if FORBIDDEN.search(line):
                hits.append(f"{path.relative_to(ROOT)}:{number}: {line.strip()}")
    assert hits == []


def test_the_repo_guard_passes_fup_code() -> None:
    mapping = {
        path.relative_to(ROOT).as_posix(): path.read_text(encoding="utf-8") for path in fup_files()
    }
    findings = run(Repo.from_mapping(mapping))
    assert findings == [], "\n".join(f.render() for f in findings)


PLANTED = (
    f'SCOPES = ["https://graph.microsoft.com/{SEND_SCOPE}"]',
    'await client.post(f"/me/messages/{draft_id}' + SEND + '")',
    f'await client.post("/me/{SEND_MAIL}", json=payload)',
    "await send" + "_mail(to, subject, body)",
)


@pytest.mark.parametrize("planted", PLANTED)
@pytest.mark.parametrize(
    "path", ["src/crm/follow_ups/drafts.py", "frontend/src/features/follow-ups/drafts.ts"]
)
def test_a_send_call_planted_in_fup_code_is_caught(path: str, planted: str) -> None:
    original = (ROOT / path).read_text(encoding="utf-8") if (ROOT / path).exists() else ""
    text = original + "\n" + planted + "\n"
    assert FORBIDDEN.search(text)
    if planted.startswith("await send" + "_mail"):
        return  # a plain helper name: the repo guard looks for endpoints, scopes and libraries
    findings = run(Repo.from_mapping({path: text}))
    assert {f.rule for f in findings} & {"r1-scope-name", "r1-send-endpoint"}, planted
