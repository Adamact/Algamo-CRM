"""What each viewer sees of a synced email (#80): the redaction matrix, pure."""

from typing import Any

import pytest

from crm.mail.redaction import effective_access, redact

MESSAGE: dict[str, Any] = {
    "id": "m1",
    "subject": "Sponsring 2027",
    "body_preview": "Hej Bertil, …",
    "body_text": "Hej Bertil, här kommer förslaget.",
    "from": {"address": "anna@example.com"},
    "to": [{"address": "bertil@exempel-grossisten.example"}],
    "web_link": "https://outlook.example/m1",
}


@pytest.mark.parametrize(
    ("access", "subject", "preview", "body", "web_link", "marker"),
    [
        ("owner", True, True, True, True, None),
        ("full", True, True, True, False, None),
        ("subject", True, False, False, False, "body"),
        ("metadata", False, False, False, False, "subject_and_body"),
    ],
)
def test_the_matrix(
    access: Any, subject: bool, preview: bool, body: bool, web_link: bool, marker: str | None
) -> None:
    seen = redact(MESSAGE, access)
    assert (seen["subject"] is not None) is subject
    assert (seen["body_preview"] is not None) is preview
    assert (seen["body_text"] is not None) is body
    assert (seen["web_link"] is not None) is web_link
    assert seen["redacted"] == marker
    # Sender, recipients and the id are always shown; the input is not changed.
    assert seen["from"] == MESSAGE["from"] and seen["to"] == MESSAGE["to"]
    assert MESSAGE["subject"] == "Sponsring 2027"


def test_an_owner_sees_everything_whatever_they_share() -> None:
    assert effective_access(True, ["metadata"]) == "owner"


@pytest.mark.parametrize(
    ("levels", "expected"),
    [
        (["metadata"], "metadata"),
        (["subject", "metadata"], "subject"),
        (["metadata", "full", "subject"], "full"),
        ([None], "metadata"),
        ([], "metadata"),
    ],
)
def test_the_most_permissive_source_wins(levels: list[str | None], expected: str) -> None:
    assert effective_access(False, levels) == expected


def test_an_unknown_access_is_refused() -> None:
    with pytest.raises(ValueError):
        redact(MESSAGE, "everything")  # type: ignore[arg-type]
