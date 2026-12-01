"""R1: the forbidden mail scope list. Allowlisted in guardrails.allowlist (it must name them)."""

import pytest

from crm.security.forbidden_scopes import (
    FORBIDDEN_MAIL_SCOPES,
    forbidden_scopes_in,
    is_forbidden_endpoint,
    is_forbidden_scope,
)


def test_mail_send_is_forbidden() -> None:
    assert "Mail.Send" in FORBIDDEN_MAIL_SCOPES
    assert "Mail.Send.Shared" in FORBIDDEN_MAIL_SCOPES
    assert "https://graph.microsoft.com/.default" in FORBIDDEN_MAIL_SCOPES


@pytest.mark.parametrize(
    "scope",
    [
        "Mail.Send",
        "mail.send",
        "https://graph.microsoft.com/Mail.Send",
        "Mail.Send.Shared",
        "https://graph.microsoft.com/.default",
        "https://www.googleapis.com/auth/gmail.send",
        "https://www.googleapis.com/auth/gmail.compose",
        "https://mail.google.com/",
    ],
)
def test_send_capable_scopes_are_forbidden(scope: str) -> None:
    assert is_forbidden_scope(scope)


@pytest.mark.parametrize(
    "scope",
    [
        "Mail.ReadWrite",
        "Mail.Read",
        "https://graph.microsoft.com/Mail.ReadWrite",
        "offline_access",
        "openid",
        "User.Read",
        "https://www.googleapis.com/auth/gmail.readonly",
    ],
)
def test_draft_and_read_scopes_are_allowed(scope: str) -> None:
    assert not is_forbidden_scope(scope)


def test_forbidden_scopes_in_scope_string() -> None:
    assert forbidden_scopes_in("openid offline_access Mail.ReadWrite") == []
    assert forbidden_scopes_in("openid Mail.Send") == ["Mail.Send"]


@pytest.mark.parametrize(
    ("url", "forbidden"),
    [
        ("https://graph.microsoft.com/v1.0/me/sendMail", True),
        ("/users/abc/sendMail", True),
        ("/me/messages/AAMkAG=/send", True),
        ("service.users.messages.send(userId='me')", True),
        ("service.users.drafts.send(userId='me')", True),
        ("/me/messages/AAMkAG=/reply", True),
        ("/users/abc/messages/AAMkAG=/replyAll", True),
        ("https://graph.microsoft.com/v1.0/me/messages/AAMkAG=/forward", True),
        ("/me/messages/AAMkAG=/createReply", False),
        ("/me/messages/AAMkAG=/createReplyAll", False),
        ("/me/messages/AAMkAG=/createForward", False),
        ("/me/messages", False),
        ("/me/messages/AAMkAG=", False),
        ("service.users.drafts.create(userId='me')", False),
    ],
)
def test_forbidden_endpoints(url: str, forbidden: bool) -> None:
    assert is_forbidden_endpoint(url) is forbidden
