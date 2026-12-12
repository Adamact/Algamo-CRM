"""A contact's new address starts a mailbox history search (every member's mailbox), but
never when the platform admin added it in a support session (security review 2026-12-12)."""

import uuid
from types import SimpleNamespace
from typing import Any

import pytest

from crm.kunder.events import ContactEmailsChanged
from crm.mail import events


@pytest.mark.parametrize(
    ("support", "jobs"),
    [
        (None, {"mail_rematch_contact", "mail_backfill_contact"}),
        (object(), {"mail_rematch_contact"}),
    ],
)
async def test_a_support_session_never_starts_a_mailbox_search(
    monkeypatch: pytest.MonkeyPatch, support: object | None, jobs: set[str]
) -> None:
    started: list[str] = []

    async def enqueue(job: str, *args: Any, **kwargs: Any) -> None:
        started.append(job)

    monkeypatch.setattr(events, "_enqueue", enqueue)
    event = ContactEmailsChanged(uuid.uuid4(), uuid.uuid4(), added=("ny@exempel.example",))

    await events.contact_emails_changed(None, SimpleNamespace(support=support), event)  # type: ignore[arg-type]

    assert set(started) == jobs
