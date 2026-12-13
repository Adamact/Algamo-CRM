"""The Google scope policy in code (#124, docs/adr/0004-gmail-scopes.md).

Gmail has no draft-only scope: every scope that can create a draft through the API can
also send it (the drafts API has a send method), so the CRM never asks for one. Google
sign-in asks for `openid email profile` only; #125 may add `gmail.metadata` (headers and
labels, no bodies) once a verification path is in place. Drafts open as a prefilled Gmail
compose window and need no scope at all (crm.mail.google.compose).

- `ALLOWED_GOOGLE_SCOPES`: every scope the CRM may request or be granted, with the long
  forms Google's token endpoint reports for `email` and `profile`.
- `FORBIDDEN_GOOGLE_SCOPES`: the send-capable Gmail scopes (taken from
  crm.security.forbidden_scopes, the single list R1 checks against, so this file never
  names them) and the restricted scopes no ADR has approved.
- `assert_granted_google_scopes(scope_string)`: run on every Google token response; raises
  on a forbidden scope, and on any scope the policy does not allow.

Adding a scope here fails tests/unit/test_google_scopes.py on purpose: it needs a new ADR.
"""

from collections.abc import Iterable
from typing import Final

from crm.mail.errors import ForbiddenMailScopeError
from crm.security.forbidden_scopes import FORBIDDEN_MAIL_SCOPES, is_forbidden_scope

GOOGLE_SCOPE_PREFIX: Final = "https://www.googleapis.com/auth/"

SIGN_IN_SCOPES: Final[tuple[str, ...]] = ("openid", "email", "profile")
# #125, read-only: message headers and labels, never a body or an attachment. Restricted:
# it may only be requested once a verification path of the ADR is in place.
GMAIL_METADATA_SCOPE: Final = GOOGLE_SCOPE_PREFIX + "gmail.metadata"

ALLOWED_GOOGLE_SCOPES: Final[frozenset[str]] = frozenset(
    {
        *SIGN_IN_SCOPES,
        # What Google's token response says for `email` and `profile`.
        GOOGLE_SCOPE_PREFIX + "userinfo.email",
        GOOGLE_SCOPE_PREFIX + "userinfo.profile",
        GMAIL_METADATA_SCOPE,
    }
)


def _send_capable_gmail_scopes() -> tuple[str, ...]:
    """R1's Gmail entries in their full form: the full mailbox scope as it is, the others
    with Google's prefix."""
    found = []
    for scope in FORBIDDEN_MAIL_SCOPES:
        if scope.startswith("gmail."):
            found.append(GOOGLE_SCOPE_PREFIX + scope)
        elif scope.rstrip("/") == "https://mail.google.com":
            found.append(scope)
    return tuple(found)


# Not send-capable, but restricted (Google verification plus a yearly CASA assessment)
# and not approved by any ADR: `readonly` reads every body, `insert` writes into the
# mailbox. The settings scopes can create forwarding rules, which pass mail on as the user.
RESTRICTED_UNAPPROVED: Final[tuple[str, ...]] = tuple(
    GOOGLE_SCOPE_PREFIX + name
    for name in ("gmail.readonly", "gmail.insert", "gmail.settings.basic", "gmail.settings.sharing")
)

FORBIDDEN_GOOGLE_SCOPES: Final[frozenset[str]] = frozenset(
    {*_send_capable_gmail_scopes(), *RESTRICTED_UNAPPROVED}
)


class GoogleScopeError(ForbiddenMailScopeError):
    """Google granted (or the CRM was about to request) a scope outside the policy."""


def canonical_google_scope(scope: str) -> str:
    """The full form of a Gmail scope (`gmail.x` and the prefixed form are the same)."""
    scope = scope.strip()
    if scope.lower().startswith("gmail."):
        return GOOGLE_SCOPE_PREFIX + scope.lower()
    return scope.lower() if scope.lower().startswith(GOOGLE_SCOPE_PREFIX) else scope


def is_forbidden_google_scope(scope: str) -> bool:
    canonical = canonical_google_scope(scope)
    return (
        canonical in FORBIDDEN_GOOGLE_SCOPES
        or is_forbidden_scope(canonical)
        # Any scope naming send, whatever Google calls it later.
        or "send" in canonical.lower()
    )


def _scopes(scopes: str | Iterable[str]) -> list[str]:
    return scopes.split() if isinstance(scopes, str) else [s for s in scopes if s.strip()]


def assert_requested_google_scopes(scopes: str | Iterable[str]) -> str:
    """The space-separated `scope` parameter of an authorization request. Raises
    GoogleScopeError for anything outside the policy."""
    items = _scopes(scopes)
    for scope in items:
        if is_forbidden_google_scope(scope):
            raise GoogleScopeError(f"Google scope {scope!r} is forbidden (R1, ADR 0004)")
        if canonical_google_scope(scope) not in ALLOWED_GOOGLE_SCOPES:
            raise GoogleScopeError(f"Google scope {scope!r} is not allowed (ADR 0004)")
    return " ".join(dict.fromkeys(s.strip() for s in items))


def assert_granted_google_scopes(scope_string: str | None) -> tuple[str, ...]:
    """Check the `scope` field of a Google token response. Raises GoogleScopeError on a
    forbidden scope (and on any scope the policy does not allow); returns the scopes."""
    granted = _scopes(scope_string or "")
    forbidden = [scope for scope in granted if is_forbidden_google_scope(scope)]
    if forbidden:
        raise GoogleScopeError(f"Google granted forbidden scopes: {forbidden} (R1, ADR 0004)")
    unexpected = [s for s in granted if canonical_google_scope(s) not in ALLOWED_GOOGLE_SCOPES]
    if unexpected:
        raise GoogleScopeError(f"Google granted scopes outside the policy: {unexpected}")
    return tuple(granted)
