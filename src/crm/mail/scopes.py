"""The Microsoft mail scopes the CRM requests: the single source of truth (#68).

Mail.ReadWrite is enough to read mail and create drafts (POST /me/messages); a person
opens the draft in Outlook and presses Send. Adding or removing a scope fails
tests/unit/test_mail_scopes.py on purpose: every change needs a deliberate review
(docs/email/never-send.md).
"""

from collections.abc import Iterable
from typing import Final

from crm.mail.errors import ForbiddenMailScopeError
from crm.security.forbidden_scopes import is_forbidden_scope

MICROSOFT_MAIL_SCOPES: Final[tuple[str, ...]] = (
    "openid",
    "email",
    "offline_access",
    "https://graph.microsoft.com/User.Read",
    "https://graph.microsoft.com/Mail.ReadWrite",
)

# "Anslut kalender" (#127): incremental consent for the calendar, read-only. ReadBasic has
# no bodies, attachments or extensions, and calendarView delta accepts it. Writing to a
# calendar sends invitations as the user, so no write scope is ever requested (R1).
CALENDAR_SCOPE: Final[str] = "https://graph.microsoft.com/Calendars.ReadBasic"
MICROSOFT_CALENDAR_SCOPES: Final[tuple[str, ...]] = (*MICROSOFT_MAIL_SCOPES, CALENDAR_SCOPE)


def has_calendar_scope(granted: Iterable[str]) -> bool:
    """Whether Microsoft granted a calendar read scope (the token's `scope` field): the
    one asked for, or Calendars.Read where an admin granted that for the tenant."""
    return any(
        scope.strip().lower().rsplit("/", 1)[-1] in ("calendars.readbasic", "calendars.read")
        for scope in granted
    )


def build_scope_param(scopes: Iterable[str] = MICROSOFT_MAIL_SCOPES) -> str:
    """The space-separated `scope` parameter of an authorization request. Raises
    ForbiddenMailScopeError for a catch-all scope or any scope that can send."""
    checked = []
    for scope in scopes:
        lowered = scope.strip().lower()
        # is_forbidden_scope also covers the catch-all scope of every resource.
        if "send" in lowered or is_forbidden_scope(scope):
            raise ForbiddenMailScopeError(f"scope {scope!r} could send email (R1)")
        checked.append(scope.strip())
    return " ".join(checked)
