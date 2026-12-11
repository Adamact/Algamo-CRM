"""The offert status workflow's one definition (#121): which actions each status allows."""

import pytest

from crm.kunder.quote_status import (
    ACTIONS,
    NEW_VERSION,
    TRANSITIONS,
    allowed_actions,
    can_create_new_version,
    target_status,
)
from crm.kunder.quotes import STATUSES


def test_every_status_has_its_transitions() -> None:
    assert set(TRANSITIONS) == set(STATUSES)
    for moves in TRANSITIONS.values():
        assert set(moves) <= set(ACTIONS)
        assert set(moves.values()) <= set(STATUSES)


@pytest.mark.parametrize(
    ("status", "action", "target"),
    [
        ("draft", "send", "sent"),
        ("draft", "withdraw", "withdrawn"),
        ("sent", "accept", "accepted"),
        ("sent", "reject", "rejected"),
        ("sent", "withdraw", "withdrawn"),
        ("sent", "expire", "expired"),
        ("expired", "send", "sent"),
    ],
)
def test_the_allowed_transitions(status: str, action: str, target: str) -> None:
    assert target_status(status, action) == target


@pytest.mark.parametrize(
    ("status", "action"),
    [
        ("draft", "accept"),
        ("draft", "reject"),
        ("draft", "expire"),
        ("sent", "send"),
        ("expired", "accept"),
        ("expired", "withdraw"),
        ("accepted", "send"),
        ("accepted", "reject"),
        ("rejected", "accept"),
        ("withdrawn", "send"),
        ("unknown", "send"),
        ("sent", "archive"),
    ],
)
def test_everything_else_is_refused(status: str, action: str) -> None:
    assert target_status(status, action) is None


def test_allowed_actions_drive_the_buttons() -> None:
    assert allowed_actions("draft") == ["send", "withdraw"]
    assert allowed_actions("sent") == ["accept", "reject", "withdraw", NEW_VERSION]
    # `expire` is the daily job's, never a button.
    assert "expire" not in allowed_actions("sent")
    assert allowed_actions("expired") == ["send", NEW_VERSION]
    for terminal in ("accepted", "rejected", "withdrawn"):
        assert allowed_actions(terminal) == [NEW_VERSION]


def test_new_version_once_per_quote_and_never_of_a_draft() -> None:
    assert not can_create_new_version("draft", superseded=False)
    assert can_create_new_version("accepted", superseded=False)
    assert not can_create_new_version("accepted", superseded=True)
    assert allowed_actions("rejected", superseded=True) == []
    assert allowed_actions("sent", superseded=True) == ["accept", "reject", "withdraw"]
