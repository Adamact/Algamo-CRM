"""Mail scopes and endpoints the CRM must never use (hard rule R1: never send email).

This is the single source of truth. The OAuth scope builder and the mail provider check
requested and granted scopes against it at runtime, and the `guardrails` CI job
(scripts/check_guardrails.py) imports the same lists to fail any change that mentions them
elsewhere in code. This file is the only place in code where these strings may appear.
"""

import re

# Canonical forms. Graph scopes may also be written with the resource prefix
# ("https://graph.microsoft.com/Mail.Send") and Gmail scopes always carry the
# "https://www.googleapis.com/auth/" prefix; is_forbidden_scope() normalizes both.
FORBIDDEN_MAIL_SCOPES: tuple[str, ...] = (
    # Microsoft Graph: sending as the user or as a shared/delegated mailbox.
    "Mail.Send",
    "Mail.Send.Shared",
    # Graph ".default" grants every permission the app was ever consented to,
    # so it could silently include a send permission.
    "https://graph.microsoft.com/.default",
    # Graph calendars (#127): writing an event sends invitations as the user, so the
    # calendar is read-only (Calendars.ReadBasic) and these are never requested.
    "Calendars.ReadWrite",
    "Calendars.ReadWrite.Shared",
    # Gmail: send-capable scopes. compose and modify can create drafts, but every scope
    # that can create a draft can also send it (drafts.send), so none of them is used.
    "gmail.send",
    "gmail.compose",
    "gmail.modify",
    # The full Gmail scope (exactly this string; Gmail web links start the same way).
    "https://mail.google.com/",
)

# API calls that send mail. Regular expressions, matched case-insensitively.
FORBIDDEN_MAIL_ENDPOINTS: tuple[str, ...] = (
    # Graph: POST /me/sendMail, /users/{id}/sendMail
    r"/sendMail\b",
    # Graph: POST /me/messages/{id}/send (sends an existing draft)
    r"/messages/[^/\s\"'`]+/send\b",
    # Graph: POST /me/messages/{id}/reply, /replyAll and /forward send at once. The draft
    # variants (createReply, createReplyAll, createForward) are different path segments.
    r"/messages/[^/\s\"'`]+/(?:reply|replyAll|forward)\b",
    # Gmail: POST .../messages/send, .../drafts/send (and a draft id before /send)
    r"/messages/send\b",
    r"/drafts/send\b",
    r"/drafts/[^/\s\"'`]+/send\b",
    # Gmail API client methods: users.messages.send, and the Python client's
    # users().drafts().send(...)
    r"\bmessages(?:\(\))?\.send\b",
    r"\bdrafts(?:\(\))?\.send\b",
)

_SCOPE_PREFIXES = ("https://graph.microsoft.com/", "https://www.googleapis.com/auth/")
_FORBIDDEN_CANONICAL = frozenset(scope.lower() for scope in FORBIDDEN_MAIL_SCOPES)
_ENDPOINT_RE = re.compile("|".join(FORBIDDEN_MAIL_ENDPOINTS), re.IGNORECASE)


def _canonical(scope: str) -> str:
    scope = scope.strip().lower()
    for prefix in _SCOPE_PREFIXES:
        if scope.startswith(prefix) and scope != "https://graph.microsoft.com/.default":
            return scope.removeprefix(prefix)
    return scope


def is_forbidden_scope(scope: str) -> bool:
    """True if requesting `scope` could let the app send email."""
    canonical = _canonical(scope)
    return (
        canonical in _FORBIDDEN_CANONICAL
        or canonical.startswith("mail.send")
        or canonical.startswith("calendars.readwrite")
        # ".default" of any resource grants whatever was ever consented to.
        or canonical.endswith("/.default")
        or canonical == ".default"
    )


def forbidden_scopes_in(scopes: str | list[str] | tuple[str, ...]) -> list[str]:
    """Return the forbidden entries of a scope list (or a space-separated scope string)."""
    items = scopes.split() if isinstance(scopes, str) else list(scopes)
    return [scope for scope in items if is_forbidden_scope(scope)]


def is_forbidden_endpoint(url: str) -> bool:
    """True if `url` (or a path) is a mail-sending API call."""
    return _ENDPOINT_RE.search(url) is not None
