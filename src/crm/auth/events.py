"""Authentication events.

Until the audit log exists (#18/#19) events go to the structured log, with opaque ids
only: never an email address, name or token. The audit log will subscribe here.
"""

import logging
from typing import Literal

logger = logging.getLogger("crm.auth")

AuthEvent = Literal[
    "auth.sign_in",
    "auth.sign_in_denied",
    "auth.sign_out",
    "auth.user_created",
    "auth.user_deactivated",
    "auth.user_reactivated",
    "auth.password_changed",
    "auth.sessions_revoked",
    "auth.identity_linked",
]

# Actor for changes made from the command line ("System (CLI)" in the UI later).
ACTOR_CLI = "system:cli"


def _log_safe(value: str) -> str:
    """One log field: a reason or method can come from a request (an identity provider's
    error code), so line breaks are removed and the length is capped."""
    return value.replace("\r", "").replace("\n", "")[:100]


def emit_auth_event(
    event: AuthEvent,
    user_id: object | None = None,
    reason: str | None = None,
    *,
    actor: str | None = None,
    method: str | None = None,
) -> None:
    """Record an auth event. `reason` is a short machine code (e.g. `wrong_password`)."""
    extra: dict[str, object] = {"event": event}
    if user_id is not None:
        extra["subject_user_id"] = _log_safe(str(user_id))
    if reason is not None:
        extra["reason"] = _log_safe(reason)
    if actor is not None:
        extra["actor"] = _log_safe(actor)
    if method is not None:
        extra["auth_method"] = _log_safe(method)
    logger.info(event, extra=extra)
